import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.websockets import WebSocketDisconnect

import admin_app as admin_app_module
import app.database as db_module
from admin_app import admin_app
from app.config import settings
from app.database import Base, get_db
from app.game.room_manager import room_manager
from app.models.admin import AdminAuditLog, AdminUser
from app.models.game import ChipLog, GameRound
from app.models.room import Room
from app.models.user import User
from app.security import create_room_access_token, hash_password
from app.services.admin_service import ensure_bootstrap_admin
from main import app as player_app


class MockSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.closed = False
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


def _build_isolated_engine(db_path: Path):
    return create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )


@pytest.fixture
async def fullstack_env(tmp_path: Path):
    eng = _build_isolated_engine(tmp_path / "full_admin_e2e.db")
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

    player_app.dependency_overrides[get_db] = _override_get_db
    admin_app.dependency_overrides[get_db] = _override_get_db

    async with factory() as db:
        admin = AdminUser(
            username="superadmin",
            display_name="超级管理员",
            password_hash=hash_password("SuperPass123"),
            role="superadmin",
            is_active=True,
            token_version=1,
        )
        db.add(admin)
        await db.commit()

    try:
        yield factory
    finally:
        room_manager.shutdown_all()
        room_manager.session_factory = orig_factory
        db_module.engine = orig_engine
        db_module.AsyncSessionLocal = orig_session_local
        player_app.dependency_overrides.clear()
        admin_app.dependency_overrides.clear()
        await eng.dispose()


async def _admin_headers(
    client: AsyncClient,
    username: str = "superadmin",
    password: str = "SuperPass123",
) -> dict[str, str]:
    res = await client.post(
        "/api/admin/auth/login",
        json={"username": username, "password": password},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


async def test_port_route_isolation_and_real_dist_admin_spa(fullstack_env) -> None:
    """Verify strict route isolation between player app and admin app, plus real dist-admin hosting."""
    async with AsyncClient(transport=ASGITransport(app=player_app), base_url="http://player") as p_cli:
        for path in (
            "/api/admin/health",
            "/api/admin/auth/me",
            "/api/admin/dashboard/overview",
            "/api/admin/users",
            "/api/admin/rooms",
            "/api/admin/rounds",
            "/api/admin/audit-logs",
        ):
            r = await p_cli.get(path)
            assert r.status_code == 404, f"Player app unexpectedly exposed {path}"

    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://admin") as a_cli:
        assert (await a_cli.get("/api/admin/health")).status_code == 200
        assert (await a_cli.post("/api/auth/login", json={"username": "x", "password": "y"})).status_code == 404
        assert (await a_cli.get("/api/rooms")).status_code == 404
        assert (await a_cli.get("/api/history/rounds")).status_code == 404

        # Verify actual built frontend/dist-admin bundle is served cleanly by admin_app
        dist_dir = admin_app_module.DIST_ADMIN_DIR
        assert (dist_dir / "index.html").is_file(), "frontend/dist-admin/index.html must be built"

        root_html = await a_cli.get("/")
        assert root_html.status_code == 200
        assert "<title>" in root_html.text and "/assets/" in root_html.text

        # SPA history fallback for deep routes
        for spa_route in ("/login", "/users", "/rooms", "/rounds", "/chip-logs", "/audit-logs"):
            res = await a_cli.get(spa_route)
            assert res.status_code == 200, f"SPA fallback failed for {spa_route}"
            assert '<div id="app"></div>' in res.text

        # Unknown /api/* returns JSON 404 (never index.html)
        missing_api = await a_cli.get("/api/admin/does-not-exist")
        assert missing_api.status_code == 404
        assert missing_api.headers["content-type"].startswith("application/json")

        # Built asset file is directly served
        asset_files = list((dist_dir / "assets").glob("*.js"))
        assert asset_files, "Expected built JS assets under frontend/dist-admin/assets"
        asset_res = await a_cli.get(f"/assets/{asset_files[0].name}")
        assert asset_res.status_code == 200


async def test_bootstrap_admin_and_dual_secret_isolation(
    fullstack_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify bootstrap idempotency, non-overwrite after password change, force_reset, and JWT isolation."""
    monkeypatch.setattr(settings, "ADMIN_ENABLED", True)
    monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_USERNAME", "ops_admin")
    monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_PASSWORD", "InitPass123")
    monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_DISPLAY_NAME", "运维超管")
    monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_FORCE_RESET", False)

    async with fullstack_env() as db:
        created = await ensure_bootstrap_admin(db)
        assert created is not None and created.username == "ops_admin"

    async with (
        AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://admin") as a_cli,
        AsyncClient(transport=ASGITransport(app=player_app), base_url="http://player") as p_cli,
    ):
        # Login as bootstrapped admin & change password
        h1 = await _admin_headers(a_cli, "ops_admin", "InitPass123")
        cp = await a_cli.post(
            "/api/admin/auth/change-password",
            json={"current_password": "InitPass123", "new_password": "RotatedPass456"},
            headers=h1,
        )
        assert cp.status_code == 200

        # Old admin token immediately invalidated
        assert (await a_cli.get("/api/admin/auth/me", headers=h1)).status_code == 401

        # Second bootstrap run without force_reset MUST NOT overwrite changed password
        async with fullstack_env() as db:
            kept = await ensure_bootstrap_admin(db)
            assert kept is not None

        assert (
            await a_cli.post("/api/admin/auth/login", json={"username": "ops_admin", "password": "InitPass123"})
        ).status_code == 401
        h2 = await _admin_headers(a_cli, "ops_admin", "RotatedPass456")

        # Cross-key isolation: admin JWT rejected on player port
        assert (await p_cli.get("/api/auth/me", headers=h2)).status_code == 401

        # Register player -> player JWT rejected on admin port
        p_reg = await p_cli.post(
            "/api/auth/register",
            json={"username": "iso_player", "nickname": "隔离测试玩家", "password": "PlayerPass1"},
        )
        assert p_reg.status_code == 201
        p_headers = {"Authorization": f"Bearer {p_reg.json()['access_token']}"}
        assert (await a_cli.get("/api/admin/auth/me", headers=p_headers)).status_code == 401

        # Bootstrap with FORCE_RESET=True resets password and invalidates existing admin token
        monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_PASSWORD", "EmergencyPass789")
        monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_FORCE_RESET", True)
        async with fullstack_env() as db:
            reset_admin = await ensure_bootstrap_admin(db)
            assert reset_admin is not None and reset_admin.token_version >= 3

        assert (await a_cli.get("/api/admin/auth/me", headers=h2)).status_code == 401
        h3 = await _admin_headers(a_cli, "ops_admin", "EmergencyPass789")
        assert (await a_cli.get("/api/admin/auth/me", headers=h3)).status_code == 200


async def test_ban_unban_reset_password_full_chain(fullstack_env) -> None:
    """Verify ban blocks login (403), player HTTP (403), disconnects active WS, and unban/reset-password invalidate old tokens."""
    async with (
        AsyncClient(transport=ASGITransport(app=player_app), base_url="http://player") as p_cli,
        AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://admin") as a_cli,
    ):
        reg = await p_cli.post(
            "/api/auth/register",
            json={"username": "ban_e2e_user", "nickname": "封禁全链路", "password": "PlayerPass1"},
        )
        assert reg.status_code == 201
        uid = reg.json()["user"]["id"]
        old_token = reg.json()["access_token"]
        old_headers = {"Authorization": f"Bearer {old_token}"}

        a_headers = await _admin_headers(a_cli)
        room_res = await a_cli.post(
            "/api/admin/rooms",
            json={"name": "封禁测试桌", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
            headers=a_headers,
        )
        assert room_res.status_code == 201
        room_id = room_res.json()["id"]

        async with fullstack_env() as db:
            room_obj = await db.get(Room, room_id)
            assert room_obj is not None
        table = await room_manager.get_or_create_table(room_obj)

        ws = MockSocket()
        await room_manager.broadcaster.connect(room_id, uid, ws)  # type: ignore[arg-type]
        await table.handle_sit_player(uid, 1)
        assert table.players[1] is not None

        # Ban user via admin API
        ban_res = await a_cli.post(
            f"/api/admin/users/{uid}/ban",
            json={"reason": "严重违规"},
            headers=a_headers,
        )
        assert ban_res.status_code == 200
        assert ban_res.json()["table_action"] == "removed_immediately"
        assert ban_res.json()["disconnected_connections"] == 1
        assert ws.closed and ws.close_code == 4003
        assert table.players[1] is None

        # Banned user login -> 403; old JWT HTTP -> 403
        assert (
            await p_cli.post("/api/auth/login", json={"username": "ban_e2e_user", "password": "PlayerPass1"})
        ).status_code == 403
        assert (await p_cli.get("/api/auth/me", headers=old_headers)).status_code == 403

        # Unban -> old pre-ban JWT MUST STILL be rejected (401) because token_version bumped!
        unban_res = await a_cli.post(
            f"/api/admin/users/{uid}/unban",
            json={"reason": "申诉通过"},
            headers=a_headers,
        )
        assert unban_res.status_code == 200
        assert unban_res.json()["is_banned"] is False
        assert (await p_cli.get("/api/auth/me", headers=old_headers)).status_code == 401

        # Fresh login after unban succeeds
        relogin = await p_cli.post(
            "/api/auth/login",
            json={"username": "ban_e2e_user", "password": "PlayerPass1"},
        )
        assert relogin.status_code == 200
        token2 = relogin.json()["access_token"]
        headers2 = {"Authorization": f"Bearer {token2}"}
        assert (await p_cli.get("/api/auth/me", headers=headers2)).status_code == 200

        # Reset password invalidates token2 and disconnects WS; new password works
        ws2 = MockSocket()
        await room_manager.broadcaster.connect(room_id, uid, ws2)  # type: ignore[arg-type]
        rp = await a_cli.post(
            f"/api/admin/users/{uid}/reset-password",
            json={"new_password": "NewPlayerPass9"},
            headers=a_headers,
        )
        assert rp.status_code == 200
        assert ws2.closed and ws2.close_code == 4003
        assert (await p_cli.get("/api/auth/me", headers=headers2)).status_code == 401
        assert (
            await p_cli.post("/api/auth/login", json={"username": "ban_e2e_user", "password": "PlayerPass1"})
        ).status_code == 401
        assert (
            await p_cli.post("/api/auth/login", json={"username": "ban_e2e_user", "password": "NewPlayerPass9"})
        ).status_code == 200


def test_ws_handshake_rejected_after_admin_ban(tmp_path: Path) -> None:
    """Real TestClient WebSocket handshake returns 4003 once user is banned via admin API."""
    eng = _build_isolated_engine(tmp_path / "ws_admin_ban.db")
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
    player_app.dependency_overrides[get_db] = _override_get_db
    admin_app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(player_app) as p_cli, TestClient(admin_app) as a_cli:
            async def _seed_admin():
                async with factory() as db:
                    db.add(
                        AdminUser(
                            username="ws_admin",
                            display_name="WS管理",
                            password_hash=hash_password("WsAdminPass1"),
                            role="superadmin",
                            is_active=True,
                        )
                    )
                    await db.commit()

            asyncio.run(_seed_admin())

            reg = p_cli.post(
                "/api/auth/register",
                json={"username": "ws_live_p", "nickname": "在线玩家", "password": "PlayerPass1"},
            )
            assert reg.status_code == 201
            p_token = reg.json()["access_token"]
            p_uid = reg.json()["user"]["id"]

            a_login = a_cli.post(
                "/api/admin/auth/login",
                json={"username": "ws_admin", "password": "WsAdminPass1"},
            )
            a_headers = {"Authorization": f"Bearer {a_login.json()['access_token']}"}
            rm = a_cli.post(
                "/api/admin/rooms",
                json={"name": "WS实测房", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
                headers=a_headers,
            )
            room_id = rm.json()["id"]

            # Connect before ban succeeds
            with p_cli.websocket_connect(f"/ws/rooms/{room_id}?token={p_token}") as ws:
                msg = ws.receive_json()
                assert msg["type"] == "room_state"

            # Ban via admin_app
            ban = a_cli.post(
                f"/api/admin/users/{p_uid}/ban",
                json={"reason": "WS封禁验收"},
                headers=a_headers,
            )
            assert ban.status_code == 200

            # Subsequent WS handshake rejected with 4003
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with p_cli.websocket_connect(f"/ws/rooms/{room_id}?token={p_token}"):
                    pass
            assert exc_info.value.code == 4003
    finally:
        room_manager.shutdown_all()
        room_manager.session_factory = orig_factory
        db_module.engine = orig_engine
        db_module.AsyncSessionLocal = orig_session_local
        player_app.dependency_overrides.clear()
        admin_app.dependency_overrides.clear()
        asyncio.run(eng.dispose())


async def test_chip_adjust_concurrency_and_dealer_standdown(fullstack_env) -> None:
    """Verify chip adjustments, negative-balance guard, WAITING sync + dealer auto-stand-down, and 409 during active round."""
    async with (
        AsyncClient(transport=ASGITransport(app=player_app), base_url="http://player") as p_cli,
        AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://admin") as a_cli,
    ):
        a_headers = await _admin_headers(a_cli)
        d_reg = await p_cli.post(
            "/api/auth/register",
            json={"username": "chip_dealer", "nickname": "调账庄家", "password": "PlayerPass1"},
        )
        p_reg = await p_cli.post(
            "/api/auth/register",
            json={"username": "chip_player", "nickname": "调账闲家", "password": "PlayerPass1"},
        )
        d_id = d_reg.json()["user"]["id"]
        p_id = p_reg.json()["user"]["id"]

        rm = await a_cli.post(
            "/api/admin/rooms",
            json={"name": "调账测试桌", "min_ante": 20, "max_ante": 200, "dealer_min_chips": 5000},
            headers=a_headers,
        )
        room_id = rm.json()["id"]
        async with fullstack_env() as db:
            room_obj = await db.get(Room, room_id)
            assert room_obj is not None
        table = await room_manager.get_or_create_table(room_obj)
        table.auto_start_delay = 0

        await table.handle_sit_dealer(d_id)
        await table.handle_sit_player(p_id, 1)
        assert table.dealer is not None and table.dealer.chips == 10000

        # Cannot adjust below 0 -> 400
        neg_res = await a_cli.post(
            f"/api/admin/users/{p_id}/adjust-chips",
            json={"delta": -20000, "reason": "超额扣减"},
            headers=a_headers,
        )
        assert neg_res.status_code == 400

        # Adjust player in WAITING -> updates in-memory seat chips & writes ADMIN_ADJUST log
        p_adj = await a_cli.post(
            f"/api/admin/users/{p_id}/adjust-chips",
            json={"delta": 3500, "reason": "活动发奖"},
            headers=a_headers,
        )
        assert p_adj.status_code == 200
        assert p_adj.json()["chips_after"] == 13500
        assert table.players[1] is not None and table.players[1].chips == 13500

        # Deduct dealer below dealer_min_chips (5000) in WAITING -> auto-stand-down!
        d_adj = await a_cli.post(
            f"/api/admin/users/{d_id}/adjust-chips",
            json={"delta": -6000, "reason": "风控扣减"},
            headers=a_headers,
        )
        assert d_adj.status_code == 200
        assert d_adj.json()["chips_after"] == 4000
        assert d_adj.json()["dealer_auto_stood_down"] is True
        assert table.dealer is None

        # Top dealer back up, re-sit, start round -> mid-round chip adjust returns 409!
        await a_cli.post(
            f"/api/admin/users/{d_id}/adjust-chips",
            json={"delta": 5000, "reason": "补回筹码"},
            headers=a_headers,
        )
        await table.handle_sit_dealer(d_id)
        await table.handle_start_round(d_id)
        await table.handle_place_ante(p_id, 50)
        assert table.phase == "ACTION"

        conflict = await a_cli.post(
            f"/api/admin/users/{p_id}/adjust-chips",
            json={"delta": 500, "reason": "对局中调账"},
            headers=a_headers,
        )
        assert conflict.status_code == 409


async def test_room_password_rotation_settled_round_and_audit_filters(fullstack_env) -> None:
    """
    Full-stack verification:
    - Room password update increments password_version and invalidates old player room token
    - Play a full settled round -> verify /api/admin/rounds & /api/admin/rounds/{id} show full settled data
    - Verify anti-cheat masking during ACTION and force-close during active round refunds + disconnects
    - Verify case-insensitive audit action filter matching frontend quick-filter suggestions & zero plaintext passwords
    """
    async with (
        AsyncClient(transport=ASGITransport(app=player_app), base_url="http://player") as p_cli,
        AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://admin") as a_cli,
    ):
        a_headers = await _admin_headers(a_cli)
        d_reg = await p_cli.post(
            "/api/auth/register",
            json={"username": "full_dealer", "nickname": "完整庄家", "password": "PlayerPass1"},
        )
        p_reg = await p_cli.post(
            "/api/auth/register",
            json={"username": "full_player", "nickname": "完整闲家", "password": "PlayerPass1"},
        )
        d_id = d_reg.json()["user"]["id"]
        p_id = p_reg.json()["user"]["id"]
        p_headers = {"Authorization": f"Bearer {p_reg.json()['access_token']}"}

        # Create private room via admin
        r_res = await a_cli.post(
            "/api/admin/rooms",
            json={
                "name": "密码轮换测试桌",
                "min_ante": 20,
                "max_ante": 200,
                "dealer_min_chips": 2000,
                "password": "pass1111",
            },
            headers=a_headers,
        )
        assert r_res.status_code == 201
        room_id = r_res.json()["id"]

        # Player unlocks room with old password
        unlock = await p_cli.post(
            f"/api/rooms/{room_id}/unlock",
            json={"password": "pass1111"},
            headers=p_headers,
        )
        assert unlock.status_code == 200
        old_room_token = unlock.json()["room_token"]

        # Admin rotates room password -> password_version increments, old room_token loses access
        upd = await a_cli.patch(
            f"/api/admin/rooms/{room_id}",
            json={"password": "pass2222"},
            headers=a_headers,
        )
        assert upd.status_code == 200
        room_check = await p_cli.get(
            f"/api/rooms/{room_id}",
            headers={**p_headers, "X-Room-Token": old_room_token},
        )
        assert room_check.status_code == 200
        assert room_check.json()["has_access"] is False

        # Play a full round to SHOWDOWN (settled in DB)
        async with fullstack_env() as db:
            room_obj = await db.get(Room, room_id)
            assert room_obj is not None
        table = await room_manager.get_or_create_table(room_obj)
        table.auto_start_delay = 0
        table.showdown_delay = 0

        ws_d, ws_p = MockSocket(), MockSocket()
        await room_manager.broadcaster.connect(room_id, d_id, ws_d)  # type: ignore[arg-type]
        await room_manager.broadcaster.connect(room_id, p_id, ws_p)  # type: ignore[arg-type]
        await table.handle_sit_dealer(d_id)
        await table.handle_sit_player(p_id, 1)
        await table.handle_start_round(d_id)
        await table.handle_place_ante(p_id, 50)
        assert table.phase == "ACTION"

        # Admin live snapshot masks unsettled ACTION hole cards by default (anti-cheat)
        snap = (await a_cli.get(f"/api/admin/tables/{room_id}", headers=a_headers)).json()
        assert snap["live_cards_masked"] is True
        assert len(snap["dealer"]["cards"]) == 5
        assert snap["dealer"]["cards"][0] is not None
        assert snap["dealer"]["cards"][1:] == [None, None, None, None]
        assert snap["dealer"]["hand_rank"] is None
        assert snap["players"][0]["cards"] == [None, None, None, None, None]
        assert snap["players"][0]["hand_rank"] is None

        # Player calls -> settles round; SHOWDOWN snapshot reveals settled cards
        await table.handle_player_action(p_id, "call")
        assert table.phase == "SHOWDOWN"
        sd_snap = (await a_cli.get(f"/api/admin/tables/{room_id}", headers=a_headers)).json()
        assert all(c is not None for c in sd_snap["dealer"]["cards"])
        assert sd_snap["dealer"]["hand_rank"]
        assert all(c is not None for c in sd_snap["players"][0]["cards"])
        assert sd_snap["players"][0]["hand_rank"]

        # Query settled rounds via admin API
        rounds_res = await a_cli.get(f"/api/admin/rounds?room_id={room_id}&status=settled", headers=a_headers)
        assert rounds_res.status_code == 200
        assert rounds_res.json()["total"] == 1
        settled_round_id = rounds_res.json()["items"][0]["id"]

        detail = (await a_cli.get(f"/api/admin/rounds/{settled_round_id}", headers=a_headers)).json()
        assert len(detail["dealer_cards"]) == 5
        assert len(detail["players"]) == 1
        assert len(detail["players"][0]["cards"]) == 5
        assert len(detail["chip_logs"]) >= 2

        # Reset back to WAITING, start another round, then force-close mid-round!
        await table._on_showdown_timeout()
        assert table.phase == "WAITING"
        await table.handle_start_round(d_id)
        await table.handle_place_ante(p_id, 40)
        assert table.phase == "ACTION"

        fc = await a_cli.post(
            f"/api/admin/rooms/{room_id}/force-close",
            json={"reason": "全栈强关测试"},
            headers=a_headers,
        )
        assert fc.status_code == 200
        assert fc.json()["closed"] is True
        assert fc.json()["total_refunded"] == 40
        assert fc.json()["disconnected_connections"] == 2
        assert ws_d.closed and ws_p.closed

        # Reopen closed room -> becomes active again, visible in player lobby, duplicate reopen returns 409
        reopen = await a_cli.post(
            f"/api/admin/rooms/{room_id}/reopen",
            json={"reason": "维护完成恢复开放"},
            headers=a_headers,
        )
        assert reopen.status_code == 200
        assert reopen.json()["status"] == "active"

        reopen_dup = await a_cli.post(
            f"/api/admin/rooms/{room_id}/reopen",
            json={},
            headers=a_headers,
        )
        assert reopen_dup.status_code == 409

        lobby_after_reopen = await p_cli.get("/api/rooms", headers=p_headers)
        assert lobby_after_reopen.status_code == 200
        assert any(r["id"] == room_id for r in lobby_after_reopen.json())

        al_reopen = await a_cli.get(
            "/api/admin/audit-logs?action=room_reopen&target_type=room",
            headers=a_headers,
        )
        assert al_reopen.status_code == 200
        assert al_reopen.json()["total"] == 1

        # Verify audit logs support lowercase frontend action filter & contain NO plaintext passwords
        now_iso = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        al_lower = await a_cli.get(
            f"/api/admin/audit-logs?action=room_update&start_time={past_iso}&end_time={now_iso}",
            headers=a_headers,
        )
        assert al_lower.status_code == 200
        assert al_lower.json()["total"] == 1

        all_logs = (await a_cli.get("/api/admin/audit-logs?limit=200", headers=a_headers)).json()["items"]
        serialized = str(all_logs)
        assert "pass1111" not in serialized
        assert "pass2222" not in serialized
        assert "SuperPass123" not in serialized
