import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.websockets import WebSocketDisconnect

import app.database as db_module
from app.config import Settings, settings
from app.database import Base, get_db
from app.game.broadcaster import InMemoryBroadcaster
from app.game.room_manager import AdminConflictError, AdminNotFoundError, RoomManager, room_manager
from app.models.admin import AdminAuditLog, AdminUser
from app.models.game import ChipLog, GameRound
from app.models.room import Room
from app.models.user import User
from app.schemas.admin import (
    AdminAdjustChipsRequest,
    AdminChangePasswordRequest,
    AdminRoomCreateRequest,
    AdminRoomUpdateRequest,
    PaginatedResponse,
)
from app.security import (
    ALGORITHM,
    ADMIN_ACCESS_TOKEN_TYPE,
    ADMIN_JWT_AUDIENCE,
    admin_token_revocation_store,
    create_access_token,
    create_admin_access_token,
    decode_access_token,
    decode_admin_access_token,
    hash_password,
    revoke_access_token,
    revoke_admin_access_token,
)
from app.services.ledger_service import (
    InsufficientChipsError,
    UserNotFoundError,
    admin_adjust_chips,
)
from main import app


class DummyWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.closed: bool = False
        self.close_code: int | None = None
        self.close_reason: str | None = None

    async def send_json(self, message: dict[str, Any]) -> None:
        if self.closed:
            raise RuntimeError("socket closed")
        self.sent.append(message)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = True
        self.close_code = code
        self.close_reason = reason


def _build_sqlite_engine(db_path: Path):
    return create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )


@pytest.fixture
async def isolated_db(tmp_path: Path):
    eng = _build_sqlite_engine(tmp_path / "admin_foundation.db")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=eng, expire_on_commit=False)

    orig_engine = db_module.engine
    orig_session_local = db_module.AsyncSessionLocal
    orig_factory = room_manager.session_factory

    db_module.engine = eng
    db_module.AsyncSessionLocal = factory
    room_manager.shutdown_all()
    room_manager.session_factory = factory

    async def _override_get_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield factory
    finally:
        room_manager.shutdown_all()
        room_manager.session_factory = orig_factory
        db_module.engine = orig_engine
        db_module.AsyncSessionLocal = orig_session_local
        app.dependency_overrides.clear()
        await eng.dispose()


def test_settings_admin_secret_validation() -> None:
    # DEBUG=False, ADMIN_ENABLED=True requires strong ADMIN_JWT_SECRET_KEY != SECRET_KEY
    with pytest.raises(ValidationError):
        Settings(DEBUG=False, ADMIN_ENABLED=True, SECRET_KEY="a" * 40, ADMIN_JWT_SECRET_KEY="")
    with pytest.raises(ValidationError):
        Settings(DEBUG=False, ADMIN_ENABLED=True, SECRET_KEY="a" * 40, ADMIN_JWT_SECRET_KEY="short")
    with pytest.raises(ValidationError):
        Settings(DEBUG=False, ADMIN_ENABLED=True, SECRET_KEY="a" * 40, ADMIN_JWT_SECRET_KEY="a" * 40)

    # Valid production dual keys
    cfg = Settings(DEBUG=False, ADMIN_ENABLED=True, SECRET_KEY="a" * 40, ADMIN_JWT_SECRET_KEY="b" * 40)
    assert cfg.ADMIN_JWT_SECRET_KEY == "b" * 40
    assert cfg.HOST == "127.0.0.1"
    assert cfg.PORT == 8001
    assert cfg.ADMIN_HOST == "127.0.0.1"
    assert cfg.ADMIN_PORT == 8002

    # Production with admin disabled does not require ADMIN_JWT_SECRET_KEY
    cfg_no_admin = Settings(DEBUG=False, ADMIN_ENABLED=False, SECRET_KEY="a" * 40, ADMIN_JWT_SECRET_KEY="")
    assert cfg_no_admin.ADMIN_ENABLED is False

    # DEBUG=True derives a distinct strong ADMIN_JWT_SECRET_KEY when omitted
    dev_cfg = Settings(DEBUG=True, ADMIN_ENABLED=True, SECRET_KEY="dev-secret", ADMIN_JWT_SECRET_KEY="")
    assert len(dev_cfg.ADMIN_JWT_SECRET_KEY) == 64
    assert dev_cfg.ADMIN_JWT_SECRET_KEY != dev_cfg.SECRET_KEY


def test_dual_jwt_isolation_and_token_version() -> None:
    player_token = create_access_token(101, "alice", token_version=3)
    admin_token = create_admin_access_token(1, "root_admin", role="superadmin", token_version=2)

    p_payload = decode_access_token(player_token)
    assert p_payload is not None
    assert p_payload["sub"] == "101"
    assert p_payload["tv"] == 3

    a_payload = decode_admin_access_token(admin_token)
    assert a_payload is not None
    assert a_payload["sub"] == "1"
    assert a_payload["type"] == ADMIN_ACCESS_TOKEN_TYPE
    assert a_payload["aud"] == ADMIN_JWT_AUDIENCE
    assert a_payload["tv"] == 2

    # Cross-token rejection
    assert decode_admin_access_token(player_token) is None
    assert decode_access_token(admin_token) is None

    # Backward compatibility: legacy player token without tv defaults to 1
    now_ts = int(datetime.now(timezone.utc).timestamp())
    legacy_token = jwt.encode(
        {
            "sub": "101",
            "username": "alice",
            "iss": settings.JWT_ISSUER,
            "jti": "legacy-jti-12345678",
            "type": "access",
            "iat": now_ts,
            "exp": now_ts + 3600,
        },
        settings.SECRET_KEY,
        algorithm=ALGORITHM,
    )
    legacy_payload = decode_access_token(legacy_token)
    assert legacy_payload is not None
    assert legacy_payload["tv"] == 1

    # Independent revocation stores
    assert revoke_admin_access_token(admin_token) is True
    assert decode_admin_access_token(admin_token) is None
    assert len(admin_token_revocation_store) == 1
    assert decode_access_token(player_token) is not None
    assert revoke_access_token(player_token) is True
    assert decode_access_token(player_token) is None


async def test_player_ban_and_token_version_http_interception(isolated_db) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        reg = await client.post(
            "/api/auth/register",
            json={"username": "ban_target", "nickname": "被封玩家", "password": "Password123"},
        )
        assert reg.status_code == 201
        token = reg.json()["access_token"]
        uid = reg.json()["user"]["id"]

        # Valid before ban
        me_ok = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me_ok.status_code == 200

        # Bump token_version without ban -> 401
        async with isolated_db() as db:
            u = await db.get(User, uid)
            assert u is not None
            u.token_version = 2
            await db.commit()

        me_stale = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me_stale.status_code == 401

        # Re-login gets tv=2 token
        login_v2 = await client.post(
            "/api/auth/login",
            json={"username": "ban_target", "password": "Password123"},
        )
        assert login_v2.status_code == 200
        token_v2 = login_v2.json()["access_token"]
        assert decode_access_token(token_v2)["tv"] == 2  # type: ignore[index]

        # Ban user
        async with isolated_db() as db:
            u = await db.get(User, uid)
            assert u is not None
            u.is_banned = True
            u.banned_reason = "恶意刷分"
            u.banned_at = datetime.now(timezone.utc)
            u.token_version += 1
            await db.commit()

        # Wrong password still returns 401 (no ban status leakage before password verification)
        wrong_pw = await client.post(
            "/api/auth/login",
            json={"username": "ban_target", "password": "WrongPassword9"},
        )
        assert wrong_pw.status_code == 401

        # Right password returns 403 with ban reason
        right_pw = await client.post(
            "/api/auth/login",
            json={"username": "ban_target", "password": "Password123"},
        )
        assert right_pw.status_code == 403
        assert "恶意刷分" in right_pw.json()["detail"]

        # Existing token rejected with 403 when banned
        me_banned = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_v2}"})
        assert me_banned.status_code == 403


def test_ws_handshake_rejects_banned_and_stale_token_version(tmp_path: Path) -> None:
    eng = _build_sqlite_engine(tmp_path / "ws_ban.db")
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
            reg = client.post(
                "/api/auth/register",
                json={"username": "ws_ban_u", "nickname": "WS封禁测试", "password": "Password123"},
            )
            assert reg.status_code == 201
            token = reg.json()["access_token"]
            uid = reg.json()["user"]["id"]

            rm = client.post(
                "/api/rooms",
                json={"name": "WS封禁测试房", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert rm.status_code == 201
            room_id = rm.json()["id"]

            # Bump token_version -> WS handshake closes 4003
            async def _bump_tv():
                async with factory() as db:
                    u = await db.get(User, uid)
                    assert u is not None
                    u.token_version = 2
                    await db.commit()

            asyncio.run(_bump_tv())
            with pytest.raises(WebSocketDisconnect) as exc_tv:
                with client.websocket_connect(f"/ws/rooms/{room_id}?token={token}"):
                    pass
            assert exc_tv.value.code == 4003

            # Login for fresh tv=2 token, then ban user -> WS handshake closes 4003
            login_res = client.post(
                "/api/auth/login",
                json={"username": "ws_ban_u", "password": "Password123"},
            )
            token2 = login_res.json()["access_token"]

            async def _ban_user():
                async with factory() as db:
                    u = await db.get(User, uid)
                    assert u is not None
                    u.is_banned = True
                    u.banned_reason = "违规"
                    await db.commit()

            asyncio.run(_ban_user())
            with pytest.raises(WebSocketDisconnect) as exc_ban:
                with client.websocket_connect(f"/ws/rooms/{room_id}?token={token2}"):
                    pass
            assert exc_ban.value.code == 4003
    finally:
        room_manager.shutdown_all()
        room_manager.session_factory = orig_factory
        db_module.engine = orig_engine
        db_module.AsyncSessionLocal = orig_session_local
        app.dependency_overrides.clear()
        asyncio.run(eng.dispose())


async def test_broadcaster_stats_and_force_disconnects() -> None:
    bc = InMemoryBroadcaster()
    ws1, ws2, ws3, ws4 = DummyWebSocket(), DummyWebSocket(), DummyWebSocket(), DummyWebSocket()

    await bc.connect(1, 10, ws1)  # type: ignore[arg-type]
    await bc.connect(1, 10, ws2)  # type: ignore[arg-type]
    await bc.connect(1, 20, ws3)  # type: ignore[arg-type]
    await bc.connect(2, 10, ws4)  # type: ignore[arg-type]

    stats = bc.get_global_stats()
    assert stats["total_connections"] == 4
    assert stats["online_users_count"] == 2
    assert stats["rooms"][1]["connections"] == 3
    assert stats["rooms"][1]["online_users"] == 2
    assert stats["rooms"][2]["connections"] == 1

    closed_u10 = await bc.disconnect_user_everywhere(10, code=4003, reason="Banned")
    assert closed_u10 == 3
    assert ws1.closed and ws1.close_code == 4003
    assert ws2.closed and ws4.closed
    assert not ws3.closed

    stats2 = bc.get_global_stats()
    assert stats2["total_connections"] == 1
    assert stats2["online_users_count"] == 1

    closed_r1 = await bc.disconnect_room(1, code=4004, reason="Closed")
    assert closed_r1 == 1
    assert ws3.closed and ws3.close_code == 4004
    assert bc.get_global_stats()["total_connections"] == 0


async def test_ledger_admin_adjust_chips(isolated_db) -> None:
    async with isolated_db() as db:
        u = User(username="chip_u", nickname="筹码测试", password_hash=hash_password("Pass1234"), chips=5000)
        db.add(u)
        await db.commit()
        await db.refresh(u)
        uid = u.id

    async with isolated_db() as db:
        with pytest.raises(ValueError):
            await admin_adjust_chips(db, uid, 0, "零调账")
        with pytest.raises(ValueError):
            await admin_adjust_chips(db, uid, settings.ADMIN_MAX_CHIP_ADJUST + 1, "超限")
        with pytest.raises(ValueError):
            await admin_adjust_chips(db, uid, 100, "   ")
        with pytest.raises(UserNotFoundError):
            await admin_adjust_chips(db, 999999, 100, "不存在")
        with pytest.raises(InsufficientChipsError):
            await admin_adjust_chips(db, uid, -5001, "扣成负数")

        user_after, log_add = await admin_adjust_chips(db, uid, 2500, "活动奖励")
        assert user_after.chips == 7500
        assert log_add.biz_type == "ADMIN_ADJUST"
        assert log_add.change_amount == 2500
        assert log_add.balance_after == 7500
        assert log_add.remark == "活动奖励"

        user_after2, log_sub = await admin_adjust_chips(db, uid, -7500, "违规扣除")
        assert user_after2.chips == 0
        assert log_sub.change_amount == -7500
        assert log_sub.balance_after == 0


async def test_table_and_room_manager_admin_controls_and_anti_cheat(isolated_db) -> None:
    bc = InMemoryBroadcaster()
    mgr = RoomManager(broadcaster=bc, session_factory=isolated_db)

    async with isolated_db() as db:
        dealer_u = User(username="adm_dealer", nickname="庄家A", password_hash=hash_password("Pass1234"), chips=5000)
        p1_u = User(username="adm_p1", nickname="闲家1", password_hash=hash_password("Pass1234"), chips=3000)
        p2_u = User(username="adm_p2", nickname="闲家2", password_hash=hash_password("Pass1234"), chips=3000)
        room = Room(name="管控测试桌", min_ante=10, max_ante=100, dealer_min_chips=2000, status="active")
        db.add_all([dealer_u, p1_u, p2_u, room])
        await db.commit()
        await db.refresh(dealer_u)
        await db.refresh(p1_u)
        await db.refresh(p2_u)
        await db.refresh(room)

    ws_d, ws_p1, ws_p2 = DummyWebSocket(), DummyWebSocket(), DummyWebSocket()
    await bc.connect(room.id, dealer_u.id, ws_d)  # type: ignore[arg-type]
    await bc.connect(room.id, p1_u.id, ws_p1)  # type: ignore[arg-type]
    await bc.connect(room.id, p2_u.id, ws_p2)  # type: ignore[arg-type]

    table = await mgr.get_or_create_table(room)
    table.auto_start_delay = 0

    await table.handle_sit_dealer(dealer_u.id)
    await table.handle_sit_player(p1_u.id, 1)
    await table.handle_sit_player(p2_u.id, 2)

    # 1. WAITING: sync_room_config works
    await mgr.sync_room_config(room.id, name="新名称桌", min_ante=20, max_ante=200, dealer_min_chips=2500)
    assert table.room_name == "新名称桌"
    assert table.min_ante == 20
    assert table.dealer_min_chips == 2500

    # 2. WAITING: admin_sync_user_chips updates dealer & stands down if below threshold
    await mgr.admin_sync_user_chips(dealer_u.id, new_chips=2000)
    assert table.dealer is None  # stood down because 2000 < 2500
    # Restore dealer balance and re-sit
    async with isolated_db() as db:
        u = await db.get(User, dealer_u.id)
        assert u is not None
        u.chips = 5000
        await db.commit()
    await table.handle_sit_dealer(dealer_u.id)
    assert table.dealer is not None

    # 3. Start round -> BETTING -> ACTION
    await table.handle_start_round(dealer_u.id)
    assert table.phase == "BETTING"
    await table.handle_place_ante(p1_u.id, 50)
    await table.handle_place_ante(p2_u.id, 50)
    assert table.phase == "ACTION"

    # 4. Admin live snapshot masks unsettled ACTION hole cards by default (anti-cheat)
    snap = table.get_admin_snapshot()
    assert snap["phase"] == "ACTION"
    assert snap["live_cards_masked"] is True
    assert snap["dealer"] is not None
    assert snap["dealer"]["cards"] == [table.dealer.cards[0], None, None, None, None]
    assert snap["dealer"]["hand_rank"] is None
    assert snap["dealer"]["qualified"] is None
    for seat in snap["players"]:
        if seat is not None:
            assert seat["cards"] == [None, None, None, None, None]
            assert seat["hand_rank"] is None

    # Explicit opt-in expose_live_cards=True reveals full hands + live hand ranks during ACTION
    snap_exposed = table.get_admin_snapshot(expose_live_cards=True)
    assert snap_exposed["live_cards_masked"] is False
    assert snap_exposed["dealer"] is not None
    assert snap_exposed["dealer"]["cards"] == list(table.dealer.cards)
    assert snap_exposed["dealer"]["hand_rank"]
    assert isinstance(snap_exposed["dealer"]["qualified"], bool)
    for seat in snap_exposed["players"]:
        if seat is not None:
            p_state = table.players[seat["seat_no"]]
            assert p_state is not None
            assert seat["cards"] == list(p_state.cards)
            assert seat["hand_rank"]

    # 5. Active round conflicts: config rule change, chip adjust, kick all rejected with AdminConflictError
    with pytest.raises(AdminConflictError):
        await mgr.sync_room_config(room.id, min_ante=50)
    with pytest.raises(AdminConflictError):
        await mgr.admin_sync_user_chips(p1_u.id, new_chips=9999)
    with pytest.raises(AdminConflictError):
        await mgr.admin_kick_user(room.id, p1_u.id)

    # 6. Ban during active round marks leave_after_round=True & disconnects WS
    ban_res = await mgr.admin_handle_user_banned(p2_u.id, reason="作弊")
    assert ban_res["action"] == "leave_after_round"
    assert ban_res["disconnected_connections"] == 1
    assert table.players[2] is not None and table.players[2].leave_after_round is True
    assert ws_p2.closed and ws_p2.close_code == 4003

    # 7. Admin abort round during ACTION refunds ante+bet, marks GameRound aborted, resets to WAITING, removes leave_after_round p2
    await table.handle_player_action(p1_u.id, "call")  # p1 puts 50 ante + 100 call = 150
    abort_res = await mgr.admin_abort_round(room.id, reason="系统维护中止")
    assert abort_res["aborted_phase"] == "ACTION"
    assert abort_res["refunded_users"][p1_u.id] == 150
    assert abort_res["refunded_users"][p2_u.id] == 50
    assert abort_res["total_refunded"] == 200
    assert table.phase == "WAITING"
    assert table.players[2] is None  # left after round!
    assert table.players[1] is not None and table.players[1].chips == 3000

    async with isolated_db() as db:
        u1 = await db.get(User, p1_u.id)
        u2 = await db.get(User, p2_u.id)
        gr = await db.get(GameRound, abort_res["aborted_round_id"])
        assert u1 is not None and u1.chips == 3000
        assert u2 is not None and u2.chips == 3000
        assert gr is not None and gr.status == "aborted"

    # 8. Kick in WAITING removes seat & disconnects WS
    kick_res = await mgr.admin_kick_user(room.id, p1_u.id, reason="测试踢出")
    assert kick_res["was_seated"] is True
    assert kick_res["seat_no"] == 1
    assert kick_res["disconnected_connections"] == 1
    assert table.players[1] is None
    assert ws_p1.closed and ws_p1.close_code == 4003

    with pytest.raises(AdminNotFoundError):
        await mgr.admin_kick_user(room.id, p1_u.id)

    # 9. Force close room during active round refunds wagers, commits DB, evicts memory, broadcasts ROOM_CLOSED & closes WS
    ws_p1_new = DummyWebSocket()
    await bc.connect(room.id, p1_u.id, ws_p1_new)  # type: ignore[arg-type]
    await table.handle_sit_player(p1_u.id, 1)
    await table.handle_start_round(dealer_u.id)
    await table.handle_place_ante(p1_u.id, 50)
    assert table.phase == "ACTION"

    async def _commit_close() -> bool:
        async with isolated_db() as db:
            rm = await db.get(Room, room.id)
            if rm is None or rm.status != "active":
                return False
            rm.status = "closed"
            await db.commit()
            return True

    fc_res = await mgr.force_close_room(room.id, _commit_close, reason="紧急关房")
    assert fc_res["closed"] is True
    assert fc_res["total_refunded"] == 50
    assert fc_res["disconnected_connections"] == 2
    assert mgr.get_table(room.id) is None
    assert ws_d.closed and ws_d.close_code == 4004
    assert ws_p1_new.closed and ws_p1_new.close_code == 4004
    assert any(
        m.get("type") == "error" and m.get("payload", {}).get("code") == "ROOM_CLOSED"
        for m in ws_d.sent
    )

    async with isolated_db() as db:
        rm = await db.get(Room, room.id)
        u1 = await db.get(User, p1_u.id)
        assert rm is not None and rm.status == "closed"
        assert u1 is not None and u1.chips == 3000


async def test_admin_models_and_schema_contracts(isolated_db) -> None:
    async with isolated_db() as db:
        admin = AdminUser(
            username="super_admin",
            display_name="超级管理员",
            password_hash=hash_password("AdminPass123"),
            role="superadmin",
        )
        db.add(admin)
        await db.commit()
        await db.refresh(admin)

        audit = AdminAuditLog(
            admin_id=admin.id,
            admin_username=admin.username,
            action="USER_BAN",
            target_type="user",
            target_id="42",
            detail={"reason": "测试审计"},
            ip_address="127.0.0.1",
        )
        db.add(audit)
        await db.commit()
        await db.refresh(audit)

        fetched = await db.scalar(select(AdminAuditLog).where(AdminAuditLog.id == audit.id))
        assert fetched is not None
        assert fetched.detail == {"reason": "测试审计"}

    # Schema validation checks
    with pytest.raises(ValidationError):
        AdminAdjustChipsRequest(delta=0, reason="不能为0")
    with pytest.raises(ValidationError):
        AdminChangePasswordRequest(current_password="OldPass123", new_password="OldPass123")
    with pytest.raises(ValidationError):
        AdminRoomCreateRequest(name="低门槛", min_ante=100, max_ante=50, dealer_min_chips=2000)
    with pytest.raises(ValidationError):
        AdminRoomUpdateRequest(password="1234", clear_password=True)

    page = PaginatedResponse[int](items=[1, 2], total=10, limit=2, offset=0)
    assert page.model_dump() == {"items": [1, 2], "total": 10, "limit": 2, "offset": 0}
