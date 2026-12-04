import json
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.api.deps import SlidingWindowRateLimiter
from app.config import settings
from app.game.room_manager import room_manager
from app.models.user import User
from app.security import decode_access_token, decode_room_access_token
from app.services.auth_service import is_guest_username
from app.services.bot_service import is_bot_username
from app.services.lobby_service import get_room_by_id, is_guest_owned_room

router = APIRouter()

_MAX_RATE_LIMIT_STRIKES = 5


def _normalize_origin(raw: str) -> str | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned == "*":
        return "*"
    if cleaned.lower() == "null":
        return None
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return None
    scheme = parsed.scheme.lower()
    host = parsed.hostname.lower()
    try:
        port = parsed.port
    except ValueError:
        return None
    # Strip default port for canonical comparison
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{scheme}://{host}:{port}" if port is not None else f"{scheme}://{host}"


def is_ws_origin_allowed(origin_header: str | None) -> bool:
    """Validate browser Origin header against CORS_ORIGINS to prevent CSWSH."""
    if origin_header is None:
        return True
    normalized = _normalize_origin(origin_header)
    if normalized is None:
        return False
    allowed = {
        norm
        for item in settings.cors_origins_list
        if (norm := _normalize_origin(item)) is not None
    }
    if "*" in allowed:
        return True
    return normalized in allowed


def _parse_strict_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped and (stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit())):
            return int(stripped)
    return default


def _extract_ws_tokens(
    websocket: WebSocket,
    query_token: str,
) -> tuple[str, str | None, str | None]:
    """
    Extract user JWT and optional room access token from Sec-WebSocket-Protocol
    (keeps tokens out of URL/Nginx logs), with query_token fallback for user JWT only.
    Room tokens are strictly read from Sec-WebSocket-Protocol (`room.<token>`).
    Returns (user_token, room_token, accepted_subprotocol).
    """
    proto_header = websocket.headers.get("sec-websocket-protocol", "")
    bearer_token: str | None = None
    room_token: str | None = None
    accepted: str | None = None
    if proto_header:
        protocols = [p.strip() for p in proto_header.split(",") if p.strip()]
        if "caribbean-poker" in protocols:
            accepted = "caribbean-poker"
        for proto in protocols:
            if bearer_token is None and proto.startswith("bearer.") and len(proto) > 7:
                bearer_token = proto[7:]
            elif room_token is None and proto.startswith("room.") and len(proto) > 5:
                room_token = proto[5:]
    return (bearer_token if bearer_token is not None else query_token), room_token, accepted


async def _send_ws_error(websocket: WebSocket, code: str, message: str) -> None:
    await websocket.send_json(
        {
            "type": "error",
            "payload": {"code": code, "message": message},
        }
    )


@router.websocket("/ws/rooms/{room_id}")
async def room_websocket(
    websocket: WebSocket,
    room_id: int,
    token: str = Query(""),
) -> None:
    if not is_ws_origin_allowed(websocket.headers.get("origin")):
        await websocket.close(code=4003, reason="Origin not allowed")
        return

    if room_id < 1:
        await websocket.close(code=4004, reason="Invalid room")
        return

    resolved_token, room_token, accepted_subprotocol = _extract_ws_tokens(websocket, token)
    payload = decode_access_token(resolved_token)
    if payload is None or "sub" not in payload:
        await websocket.close(code=4001, reason="Unauthorized")
        return

    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        await websocket.close(code=4001, reason="Invalid token")
        return

    async with room_manager.session_factory() as db:
        user = await db.get(User, user_id)
        room = await get_room_by_id(db, room_id)
        room_is_guest_sandbox = (
            await is_guest_owned_room(db, room) if room is not None else False
        )

    if user is None or is_bot_username(user.username):
        await websocket.close(code=4001, reason="User not found")
        return
    if user.is_banned:
        await websocket.close(code=4003, reason="User banned")
        return
    token_tv = payload.get("tv", 1)
    if isinstance(token_tv, bool) or not isinstance(token_tv, int) or token_tv != user.token_version:
        await websocket.close(code=4003, reason="Token revoked")
        return
    if room is None:
        await websocket.close(code=4004, reason="Room not found")
        return

    # Bidirectional guest sandbox isolation: zero chip exchange between guests and formal players
    if is_guest_username(user.username) and room.created_by != user_id:
        await websocket.close(code=4003, reason="游客试玩账号仅限进入专属 AI 单人练习桌")
        return
    if room_is_guest_sandbox and room.created_by != user_id:
        await websocket.close(code=4003, reason="该房间为游客专属 AI 练习沙盒，禁止其他玩家加入")
        return

    if room.password_hash is not None and room.created_by != user_id:
        room_payload = (
            decode_room_access_token(
                room_token,
                expected_user_id=user_id,
                expected_room_id=room.id,
                expected_password_version=room.password_version,
            )
            if room_token
            else None
        )
        if room_payload is None:
            await websocket.close(code=4005, reason="Room password required")
            return

    table = await room_manager.get_or_create_table(room)
    if table.closed:
        await websocket.close(code=4004, reason="Room closed")
        return

    await websocket.accept(subprotocol=accepted_subprotocol)
    await room_manager.broadcaster.connect(room_id, user_id, websocket)

    # Send full personalized snapshot immediately on connect/reconnect
    await table.send_state_to_user(user_id)
    # Cancel disconnect grace timer & notify table if user was seated (online indicator update)
    await table.handle_user_connected(user_id)

    ws_limiter = SlidingWindowRateLimiter(
        max_requests=settings.WS_MAX_MESSAGES_PER_WINDOW,
        window_seconds=settings.WS_RATE_LIMIT_WINDOW_SECONDS,
        max_keys=1,
    )
    rate_limit_strikes = 0

    try:
        while True:
            frame = await websocket.receive()
            frame_type = frame.get("type")
            if frame_type == "websocket.disconnect":
                break
            if frame_type != "websocket.receive":
                continue

            allowed, _retry_after = ws_limiter.allow("conn")
            if not allowed:
                rate_limit_strikes += 1
                await _send_ws_error(
                    websocket,
                    "RATE_LIMITED",
                    "消息发送过于频繁，请稍后再试",
                )
                if rate_limit_strikes >= _MAX_RATE_LIMIT_STRIKES:
                    await websocket.close(code=4008, reason="Rate limit exceeded")
                    break
                continue
            rate_limit_strikes = 0

            raw_text = frame.get("text")
            if raw_text is None:
                await _send_ws_error(websocket, "INVALID_PAYLOAD", "仅支持 JSON 文本消息")
                continue

            if len(raw_text.encode("utf-8")) > settings.WS_MAX_MESSAGE_BYTES:
                await _send_ws_error(websocket, "PAYLOAD_TOO_LARGE", "消息体积超出限制")
                continue

            try:
                data = json.loads(raw_text)
            except (ValueError, TypeError):
                await _send_ws_error(websocket, "INVALID_JSON", "消息格式错误，必须为合法 JSON")
                continue

            if not isinstance(data, dict):
                await _send_ws_error(websocket, "INVALID_PAYLOAD", "消息必须为 JSON 对象")
                continue

            msg_type = data.get("type")
            if not isinstance(msg_type, str) or not (1 <= len(msg_type) <= 64):
                await _send_ws_error(websocket, "INVALID_PAYLOAD", "消息缺少合法的 type 字段")
                continue

            raw_payload = data.get("payload")
            if raw_payload is None:
                msg_payload: dict[str, Any] = {}
            elif isinstance(raw_payload, dict):
                msg_payload = raw_payload
            else:
                await _send_ws_error(websocket, "INVALID_PAYLOAD", "消息 payload 必须为对象")
                continue

            if msg_type == "ping":
                await websocket.send_json({"type": "pong", "payload": {}})
            elif msg_type == "sit_dealer":
                if msg_payload.get("force_leave_other") is True:
                    await room_manager.transfer_seat(
                        user_id,
                        table,
                        target_action="sit_dealer",
                    )
                else:
                    await table.handle_sit_dealer(user_id)
            elif msg_type == "sit_player":
                seat_no = _parse_strict_int(msg_payload.get("seat_no"), 0)
                if msg_payload.get("force_leave_other") is True:
                    await room_manager.transfer_seat(
                        user_id,
                        table,
                        target_action="sit_player",
                        target_seat_no=seat_no,
                    )
                else:
                    await table.handle_sit_player(user_id, seat_no)
            elif msg_type == "leave_seat":
                await table.handle_leave_seat(user_id)
            elif msg_type == "toggle_ready":
                await table.handle_toggle_ready(user_id)
            elif msg_type == "start_round":
                await table.handle_start_round(user_id)
            elif msg_type == "place_ante":
                amount = _parse_strict_int(msg_payload.get("amount"), 0)
                await table.handle_place_ante(user_id, amount)
            elif msg_type == "player_action":
                raw_action = msg_payload.get("action")
                action = raw_action.strip().lower() if isinstance(raw_action, str) else ""
                await table.handle_player_action(user_id, action)
            elif msg_type == "summon_bot_dealer":
                await table.handle_summon_bot_dealer(user_id)
            elif msg_type == "dismiss_bot_dealer":
                await table.handle_dismiss_bot_dealer(user_id)
            elif msg_type == "add_bot_player":
                seat_no = _parse_strict_int(msg_payload.get("seat_no"), 0)
                await table.handle_add_bot_player(user_id, seat_no)
            elif msg_type == "remove_bot_player":
                seat_no = _parse_strict_int(msg_payload.get("seat_no"), 0)
                await table.handle_remove_bot_player(user_id, seat_no)
            elif msg_type == "send_reaction":
                raw_rid = msg_payload.get("reaction_id")
                rid = raw_rid.strip().lower() if isinstance(raw_rid, str) else ""
                await table.handle_send_reaction(user_id, rid)
            else:
                await _send_ws_error(websocket, "UNKNOWN_EVENT", "不支持的事件类型")
    except WebSocketDisconnect:
        pass
    finally:
        await room_manager.broadcaster.disconnect(room_id, user_id, websocket)
        await table.handle_user_disconnected(user_id)
        await table.cleanup_bots_if_no_humans()
