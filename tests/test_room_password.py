import asyncio
from pathlib import Path

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.websockets import WebSocketDisconnect

import app.database as db_module
from app.api.deps import room_unlock_attempt_tracker
from app.config import settings
from app.database import Base, get_db
from app.game.room_manager import room_manager
from app.models.room import Room
from app.security import (
    ALGORITHM,
    ROOM_ACCESS_TOKEN_TYPE,
    create_room_access_token,
    decode_access_token,
    decode_room_access_token,
)
from main import app


def _build_isolated_sqlite_engine(db_path: Path):
    return create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )


@pytest.fixture
def isolated_client(tmp_path: Path):
    """Sync TestClient wired to an isolated tmp SQLite database (never touches live MySQL)."""
    eng = _build_isolated_sqlite_engine(tmp_path / "room_pw.db")
    factory = async_sessionmaker(bind=eng, expire_on_commit=False)

    async def _override_get_db():
        async with factory() as session:
            yield session

    orig_engine = db_module.engine
    orig_session_local = db_module.AsyncSessionLocal
    orig_factory = room_manager.session_factory

    db_module.engine = eng
    db_module.AsyncSessionLocal = factory
    room_manager.shutdown_all()
    room_manager.session_factory = factory
    app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(app) as client:
            yield client, factory
    finally:
        room_manager.shutdown_all()
        room_manager.session_factory = orig_factory
        db_module.engine = orig_engine
        db_module.AsyncSessionLocal = orig_session_local
        app.dependency_overrides.clear()
        asyncio.run(eng.dispose())


def _register_user(client: TestClient, username: str, nickname: str) -> tuple[int, str]:
    res = client.post(
        "/api/auth/register",
        json={"username": username, "nickname": nickname, "password": "Password123"},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return body["user"]["id"], body["access_token"]


def _recv_until(ws, predicate, max_frames: int = 20):
    for _ in range(max_frames):
        msg = ws.receive_json()
        if msg.get("type") == "room_state" and predicate(msg["payload"]):
            return msg["payload"]
    raise AssertionError("Did not receive matching room_state")


def test_create_public_and_private_rooms_and_validation(isolated_client) -> None:
    client, factory = isolated_client
    owner_id, owner_token = _register_user(client, "pw_owner1", "房主一号")
    headers = {"Authorization": f"Bearer {owner_token}"}

    # 1. Public rooms: omitted, None, empty string, and whitespace-only string
    for idx, pw_payload in enumerate(
        [
            {},
            {"password": None},
            {"password": ""},
            {"password": "   \t "},
        ]
    ):
        res = client.post(
            "/api/rooms",
            json={
                "name": f"公开测试房{idx}",
                "min_ante": 10,
                "max_ante": 200,
                "dealer_min_chips": 2000,
                **pw_payload,
            },
            headers=headers,
        )
        assert res.status_code == 201, res.text
        data = res.json()
        assert data["is_private"] is False
        assert data["created_by"] == owner_id
        assert data["has_access"] is True
        assert "password_hash" not in data
        assert "password" not in data

    # 2. Invalid private passwords must fail validation (422)
    invalid_passwords = [
        "123",  # < 4 chars
        "a" * 33,  # > 32 chars
        "密" * 25,  # 25 chars but 75 UTF-8 bytes > 72 bytes
        "ab cd",  # inner space
        " 1234",  # leading space
        "1234\t",  # tab whitespace
        "abcd\x00",  # control character (Cc)
        "abcd\u200b",  # invisible format char (Cf)
    ]
    for bad_pw in invalid_passwords:
        res = client.post(
            "/api/rooms",
            json={
                "name": "非法密码房",
                "min_ante": 10,
                "max_ante": 200,
                "dealer_min_chips": 2000,
                "password": bad_pw,
            },
            headers=headers,
        )
        assert res.status_code == 422, f"Expected 422 for password {bad_pw!r}, got {res.status_code}"

    # 3. Valid private room creation stores bcrypt hash (never plaintext) and password_version=1
    res_priv = client.post(
        "/api/rooms",
        json={
            "name": "VIP私密包厢",
            "min_ante": 20,
            "max_ante": 500,
            "dealer_min_chips": 2000,
            "password": "秘密2026",
        },
        headers=headers,
    )
    assert res_priv.status_code == 201, res_priv.text
    priv_data = res_priv.json()
    assert priv_data["is_private"] is True
    assert priv_data["created_by"] == owner_id
    assert priv_data["has_access"] is True
    assert "password_hash" not in priv_data
    assert "秘密2026" not in res_priv.text

    async def _fetch_room_db(rid: int) -> Room | None:
        async with factory() as db:
            return await db.get(Room, rid)

    room_row = asyncio.run(_fetch_room_db(priv_data["id"]))
    assert room_row is not None
    assert room_row.password_hash is not None
    assert room_row.password_hash != "秘密2026"
    assert room_row.password_hash.startswith("$2")
    assert room_row.password_version == 1


def test_lobby_visibility_no_hash_leak_and_room_detail_access(isolated_client) -> None:
    client, _factory = isolated_client
    owner_id, owner_token = _register_user(client, "lobby_owner", "房主甲")
    _guest_id, guest_token = _register_user(client, "lobby_guest", "访客乙")

    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    guest_headers = {"Authorization": f"Bearer {guest_token}"}

    pub = client.post(
        "/api/rooms",
        json={"name": "大厅公开桌", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
        headers=owner_headers,
    ).json()
    priv = client.post(
        "/api/rooms",
        json={
            "name": "大厅私密桌",
            "min_ante": 10,
            "max_ante": 100,
            "dealer_min_chips": 2000,
            "password": "Pass8888",
        },
        headers=owner_headers,
    ).json()

    # Lobby lists both public and private rooms by default, never leaking password_hash
    owner_list_res = client.get("/api/rooms", headers=owner_headers)
    assert owner_list_res.status_code == 200
    assert "password_hash" not in owner_list_res.text
    assert "Pass8888" not in owner_list_res.text
    owner_by_id = {r["id"]: r for r in owner_list_res.json()}
    assert owner_by_id[pub["id"]]["is_private"] is False
    assert owner_by_id[pub["id"]]["has_access"] is True
    assert owner_by_id[priv["id"]]["is_private"] is True
    assert owner_by_id[priv["id"]]["created_by"] == owner_id
    assert owner_by_id[priv["id"]]["has_access"] is True

    guest_list_res = client.get("/api/rooms", headers=guest_headers)
    assert guest_list_res.status_code == 200
    assert "password_hash" not in guest_list_res.text
    guest_by_id = {r["id"]: r for r in guest_list_res.json()}
    assert guest_by_id[pub["id"]]["is_private"] is False
    assert guest_by_id[pub["id"]]["has_access"] is True
    assert guest_by_id[priv["id"]]["is_private"] is True
    assert guest_by_id[priv["id"]]["created_by"] == owner_id
    assert guest_by_id[priv["id"]]["has_access"] is False

    # GET /api/rooms/{room_id} with/without X-Room-Token
    assert client.get(f"/api/rooms/{pub['id']}", headers=guest_headers).json()["has_access"] is True
    assert client.get(f"/api/rooms/{priv['id']}", headers=owner_headers).json()["has_access"] is True
    assert client.get(f"/api/rooms/{priv['id']}", headers=guest_headers).json()["has_access"] is False

    # Login JWT cannot pass as X-Room-Token
    bad_hdr_res = client.get(
        f"/api/rooms/{priv['id']}",
        headers={**guest_headers, "X-Room-Token": guest_token},
    )
    assert bad_hdr_res.status_code == 200
    assert bad_hdr_res.json()["has_access"] is False

    # Unlock private room and verify GET /api/rooms/{id} with X-Room-Token -> has_access=True
    unlock_res = client.post(
        f"/api/rooms/{priv['id']}/unlock",
        json={"password": "Pass8888"},
        headers=guest_headers,
    )
    assert unlock_res.status_code == 200
    unlock_body = unlock_res.json()
    assert unlock_body["room_id"] == priv["id"]
    assert unlock_body["expires_in"] == settings.ROOM_ACCESS_TOKEN_EXPIRE_MINUTES * 60
    room_token = unlock_body["room_token"]

    detail_with_token = client.get(
        f"/api/rooms/{priv['id']}",
        headers={**guest_headers, "X-Room-Token": room_token},
    )
    assert detail_with_token.status_code == 200
    assert detail_with_token.json()["has_access"] is True
    assert "password_hash" not in detail_with_token.text

    # CORS preflight allows X-Room-Token header
    allowed_origin = settings.cors_origins_list[0] if settings.cors_origins_list else "http://localhost:5173"
    preflight = client.options(
        f"/api/rooms/{priv['id']}",
        headers={
            "Origin": allowed_origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization, X-Room-Token",
        },
    )
    assert preflight.status_code == 200
    assert "x-room-token" in preflight.headers.get("access-control-allow-headers", "").lower()


def test_unlock_brute_force_lockout_and_isolation(isolated_client) -> None:
    client, _factory = isolated_client
    _owner_id, owner_token = _register_user(client, "bf_owner", "房主")
    _guest1_id, guest1_token = _register_user(client, "bf_guest1", "游客1")
    _guest2_id, guest2_token = _register_user(client, "bf_guest2", "游客2")

    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    guest1_headers = {"Authorization": f"Bearer {guest1_token}"}
    guest2_headers = {"Authorization": f"Bearer {guest2_token}"}

    room1 = client.post(
        "/api/rooms",
        json={
            "name": "防爆破私密房1",
            "min_ante": 10,
            "max_ante": 200,
            "dealer_min_chips": 2000,
            "password": "Right123",
        },
        headers=owner_headers,
    ).json()
    room2 = client.post(
        "/api/rooms",
        json={
            "name": "防爆破私密房2",
            "min_ante": 10,
            "max_ante": 200,
            "dealer_min_chips": 2000,
            "password": "Other456",
        },
        headers=owner_headers,
    ).json()
    pub_room = client.post(
        "/api/rooms",
        json={
            "name": "公开房直通",
            "min_ante": 10,
            "max_ante": 200,
            "dealer_min_chips": 2000,
        },
        headers=owner_headers,
    ).json()

    # Non-existent room -> 404
    assert (
        client.post(
            "/api/rooms/999999/unlock",
            json={"password": "any"},
            headers=guest1_headers,
        ).status_code
        == 404
    )

    # Public room and owner unlock directly without needing password
    pub_unlock = client.post(
        f"/api/rooms/{pub_room['id']}/unlock",
        json={"password": ""},
        headers=guest1_headers,
    )
    assert pub_unlock.status_code == 200
    assert pub_unlock.json()["room_id"] == pub_room["id"]

    owner_unlock = client.post(
        f"/api/rooms/{room1['id']}/unlock",
        json={"password": "wrong_for_others"},
        headers=owner_headers,
    )
    assert owner_unlock.status_code == 200
    assert owner_unlock.json()["room_id"] == room1["id"]

    # 3 wrong attempts -> 403, then 1 right attempt clears counter
    for _ in range(3):
        r = client.post(
            f"/api/rooms/{room1['id']}/unlock",
            json={"password": "WrongPass"},
            headers=guest1_headers,
        )
        assert r.status_code == 403
        assert r.json()["detail"] == "房间密码错误"

    ok = client.post(
        f"/api/rooms/{room1['id']}/unlock",
        json={"password": "Right123"},
        headers=guest1_headers,
    )
    assert ok.status_code == 200

    # Now 4 wrong attempts -> 403, 5th consecutive wrong attempt -> 429 + Retry-After
    for _ in range(4):
        r = client.post(
            f"/api/rooms/{room1['id']}/unlock",
            json={"password": "WrongPass"},
            headers=guest1_headers,
        )
        assert r.status_code == 403
        assert r.json()["detail"] == "房间密码错误"

    r5 = client.post(
        f"/api/rooms/{room1['id']}/unlock",
        json={"password": "WrongPass"},
        headers=guest1_headers,
    )
    assert r5.status_code == 429
    assert "Retry-After" in r5.headers
    assert int(r5.headers["Retry-After"]) >= 1

    # While locked, even the correct password returns 429 + Retry-After
    r_locked = client.post(
        f"/api/rooms/{room1['id']}/unlock",
        json={"password": "Right123"},
        headers=guest1_headers,
    )
    assert r_locked.status_code == 429
    assert "Retry-After" in r_locked.headers

    # Isolation check 1: another user (guest2) on same room1 is NOT affected
    g2_ok = client.post(
        f"/api/rooms/{room1['id']}/unlock",
        json={"password": "Right123"},
        headers=guest2_headers,
    )
    assert g2_ok.status_code == 200

    # Isolation check 2: locked guest1 on a DIFFERENT room2 is NOT affected
    g1_room2 = client.post(
        f"/api/rooms/{room2['id']}/unlock",
        json={"password": "Other456"},
        headers=guest1_headers,
    )
    assert g1_room2.status_code == 200

    # After lockout resets, guest1 can unlock room1 again
    room_unlock_attempt_tracker.reset()
    g1_recovered = client.post(
        f"/api/rooms/{room1['id']}/unlock",
        json={"password": "Right123"},
        headers=guest1_headers,
    )
    assert g1_recovered.status_code == 200


def test_room_token_security_claims_and_anti_replay(isolated_client) -> None:
    client, factory = isolated_client
    owner_id, owner_token = _register_user(client, "tok_owner", "房主")
    guest1_id, guest1_token = _register_user(client, "tok_guest1", "闲家1")
    guest2_id, guest2_token = _register_user(client, "tok_guest2", "闲家2")

    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    guest1_headers = {"Authorization": f"Bearer {guest1_token}"}
    guest2_headers = {"Authorization": f"Bearer {guest2_token}"}

    room_a = client.post(
        "/api/rooms",
        json={
            "name": "私密房A",
            "min_ante": 10,
            "max_ante": 200,
            "dealer_min_chips": 2000,
            "password": "RoomAPass",
        },
        headers=owner_headers,
    ).json()
    room_b = client.post(
        "/api/rooms",
        json={
            "name": "私密房B",
            "min_ante": 10,
            "max_ante": 200,
            "dealer_min_chips": 2000,
            "password": "RoomBPass",
        },
        headers=owner_headers,
    ).json()

    # Guest1 unlocks Room A
    unlock_a = client.post(
        f"/api/rooms/{room_a['id']}/unlock",
        json={"password": "RoomAPass"},
        headers=guest1_headers,
    ).json()
    room_token_a_g1 = unlock_a["room_token"]

    # Inspect JWT claims
    raw_claims = jwt.decode(
        room_token_a_g1,
        settings.SECRET_KEY,
        algorithms=[ALGORITHM],
        issuer=settings.JWT_ISSUER,
    )
    assert raw_claims["type"] == ROOM_ACCESS_TOKEN_TYPE
    assert raw_claims["sub"] == str(guest1_id)
    assert raw_claims["room_id"] == room_a["id"]
    assert raw_claims["pw_ver"] == 1
    assert raw_claims["iss"] == settings.JWT_ISSUER
    assert isinstance(raw_claims["jti"], str) and len(raw_claims["jti"]) >= 16
    assert "iat" in raw_claims and "nbf" in raw_claims and "exp" in raw_claims

    # Strict token type isolation:
    # 1) room_token cannot be used as user access_token
    assert decode_access_token(room_token_a_g1) is None
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {room_token_a_g1}"}).status_code
        == 401
    )
    # 2) user access_token cannot be decoded as room_access_token
    assert decode_room_access_token(guest1_token, guest1_id, room_a["id"], 1) is None

    # 3) Cross-user theft check (guest2 replays guest1's room_token on Room A)
    assert decode_room_access_token(room_token_a_g1, guest2_id, room_a["id"], 1) is None
    assert (
        client.get(
            f"/api/rooms/{room_a['id']}",
            headers={**guest2_headers, "X-Room-Token": room_token_a_g1},
        ).json()["has_access"]
        is False
    )
    with pytest.raises(WebSocketDisconnect) as exc_cross_user:
        with client.websocket_connect(
            f"/ws/rooms/{room_a['id']}",
            subprotocols=["caribbean-poker", f"bearer.{guest2_token}", f"room.{room_token_a_g1}"],
        ):
            pass
    assert exc_cross_user.value.code == 4005

    # 4) Cross-room replay check (guest1 replays Room A's token on Room B)
    assert decode_room_access_token(room_token_a_g1, guest1_id, room_b["id"], 1) is None
    assert (
        client.get(
            f"/api/rooms/{room_b['id']}",
            headers={**guest1_headers, "X-Room-Token": room_token_a_g1},
        ).json()["has_access"]
        is False
    )
    with pytest.raises(WebSocketDisconnect) as exc_cross_room:
        with client.websocket_connect(
            f"/ws/rooms/{room_b['id']}",
            subprotocols=["caribbean-poker", f"bearer.{guest1_token}", f"room.{room_token_a_g1}"],
        ):
            pass
    assert exc_cross_room.value.code == 4005

    # 5) Stale password_version check: bump Room A's password_version to 2 in DB
    async def _bump_pw_ver(rid: int) -> None:
        async with factory() as db:
            await db.execute(
                update(Room).where(Room.id == rid).values(password_version=2)
            )
            await db.commit()

    asyncio.run(_bump_pw_ver(room_a["id"]))

    assert decode_room_access_token(room_token_a_g1, guest1_id, room_a["id"], 2) is None
    assert (
        client.get(
            f"/api/rooms/{room_a['id']}",
            headers={**guest1_headers, "X-Room-Token": room_token_a_g1},
        ).json()["has_access"]
        is False
    )
    with pytest.raises(WebSocketDisconnect) as exc_old_ver:
        with client.websocket_connect(
            f"/ws/rooms/{room_a['id']}",
            subprotocols=["caribbean-poker", f"bearer.{guest1_token}", f"room.{room_token_a_g1}"],
        ):
            pass
    assert exc_old_ver.value.code == 4005

    # Newly minted token with password_version=2 works
    fresh_token = create_room_access_token(guest1_id, room_a["id"], 2)
    assert decode_room_access_token(fresh_token, guest1_id, room_a["id"], 2) is not None
    assert (
        client.get(
            f"/api/rooms/{room_a['id']}",
            headers={**guest1_headers, "X-Room-Token": fresh_token},
        ).json()["has_access"]
        is True
    )
    # Owner still enters without room token even after password_version bump
    assert owner_id != guest1_id
    with client.websocket_connect(
        f"/ws/rooms/{room_a['id']}",
        subprotocols=["caribbean-poker", f"bearer.{owner_token}"],
    ) as ws_owner:
        snap = ws_owner.receive_json()
        assert snap["type"] == "room_state"
        assert snap["payload"]["room_id"] == room_a["id"]


def test_ws_enforcement_owner_bypass_and_unlocked_spectate_and_sit(isolated_client) -> None:
    client, _factory = isolated_client
    owner_id, owner_token = _register_user(client, "ws_pw_owner", "私密房主")
    guest_id, guest_token = _register_user(client, "ws_pw_guest", "解锁玩家")

    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    guest_headers = {"Authorization": f"Bearer {guest_token}"}

    priv_room = client.post(
        "/api/rooms",
        json={
            "name": "WS私密测试房",
            "min_ante": 20,
            "max_ante": 200,
            "dealer_min_chips": 2000,
            "password": "Table777",
        },
        headers=owner_headers,
    ).json()
    room_id = priv_room["id"]

    # 1. Un-unlocked guest connecting directly to WS is rejected BEFORE accept with code 4005
    with pytest.raises(WebSocketDisconnect) as exc_no_token:
        with client.websocket_connect(
            f"/ws/rooms/{room_id}",
            subprotocols=["caribbean-poker", f"bearer.{guest_token}"],
        ):
            pass
    assert exc_no_token.value.code == 4005

    # 2. Putting login JWT in room.<token> is also rejected with code 4005
    with pytest.raises(WebSocketDisconnect) as exc_wrong_type:
        with client.websocket_connect(
            f"/ws/rooms/{room_id}",
            subprotocols=["caribbean-poker", f"bearer.{guest_token}", f"room.{guest_token}"],
        ):
            pass
    assert exc_wrong_type.value.code == 4005

    # 3. Unlock guest to obtain valid room_token
    unlock_res = client.post(
        f"/api/rooms/{room_id}/unlock",
        json={"password": "Table777"},
        headers=guest_headers,
    )
    assert unlock_res.status_code == 200
    room_token = unlock_res.json()["room_token"]

    # 4. Passing room_token in URL query param (not Sec-WebSocket-Protocol) MUST be rejected
    with pytest.raises(WebSocketDisconnect) as exc_query_room_token:
        with client.websocket_connect(
            f"/ws/rooms/{room_id}?room_token={room_token}",
            subprotocols=["caribbean-poker", f"bearer.{guest_token}"],
        ):
            pass
    assert exc_query_room_token.value.code == 4005

    # 5. Owner connects without room token; guest connects with room.<room_token> via subprotocol,
    #    can spectate first, then sit down as player and owner sits as dealer!
    with (
        client.websocket_connect(
            f"/ws/rooms/{room_id}",
            subprotocols=["caribbean-poker", f"bearer.{owner_token}"],
        ) as ws_owner,
        client.websocket_connect(
            f"/ws/rooms/{room_id}",
            subprotocols=["caribbean-poker", f"bearer.{guest_token}", f"room.{room_token}"],
        ) as ws_guest,
    ):
        owner_snap = ws_owner.receive_json()
        guest_snap = ws_guest.receive_json()
        assert owner_snap["type"] == "room_state"
        assert guest_snap["type"] == "room_state"
        assert guest_snap["payload"]["room_id"] == room_id
        # Initially spectating (not seated)
        assert guest_snap["payload"]["dealer"] is None
        assert all(seat is None for seat in guest_snap["payload"]["players"])

        # Owner takes dealer seat, guest takes seat 1
        ws_owner.send_json({"type": "sit_dealer", "payload": {}})
        state_with_dealer = _recv_until(
            ws_guest,
            lambda s: s["dealer"] is not None and s["dealer"]["user_id"] == owner_id,
        )
        assert state_with_dealer["dealer"]["nickname"] == "私密房主"

        ws_guest.send_json({"type": "sit_player", "payload": {"seat_no": 1}})
        state_with_player = _recv_until(
            ws_guest,
            lambda s: s["players"][0] is not None and s["players"][0]["user_id"] == guest_id,
        )
        assert state_with_player["players"][0]["nickname"] == "解锁玩家"
