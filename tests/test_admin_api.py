from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import admin_app as admin_app_module
import app.database as db_module
from admin_app import admin_app
from app.config import Settings, settings
from app.database import Base, get_db
from app.game.room_manager import room_manager
from app.models.admin import AdminAuditLog, AdminUser
from app.models.game import ChipLog, GameRound, RoundPlayer
from app.models.room import Room
from app.models.user import User
from app.security import hash_password
from app.services.admin_service import ensure_bootstrap_admin
from main import app as player_app
from server import build_servers


class DummyWS:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.closed = False
        self.close_code: int | None = None

    async def send_json(self, msg: dict[str, Any]) -> None:
        if self.closed:
            raise RuntimeError("closed")
        self.sent.append(msg)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = True
        self.close_code = code


def _build_sqlite_engine(db_path: Path):
    return create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )


@pytest.fixture
async def admin_env(tmp_path: Path):
    eng = _build_sqlite_engine(tmp_path / "admin_api.db")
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

    # Create a default superadmin directly for tests
    async with factory() as db:
        admin = AdminUser(
            username="rootadmin",
            display_name="总控管理员",
            password_hash=hash_password("AdminPass123"),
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


async def _login_admin(client: AsyncClient, username: str = "rootadmin", password: str = "AdminPass123") -> str:
    res = await client.post(
        "/api/admin/auth/login",
        json={"username": username, "password": password},
    )
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


async def test_port_isolation_and_spa_fallback(admin_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Player app must NOT expose /api/admin/*
    async with AsyncClient(transport=ASGITransport(app=player_app), base_url="http://player") as p_client:
        r1 = await p_client.get("/api/admin/health")
        assert r1.status_code == 404
        r2 = await p_client.post("/api/admin/auth/login", json={"username": "a", "password": "b"})
        assert r2.status_code == 404

    # Admin app must expose /api/admin/health with security headers and NOT expose player routes
    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://admin") as a_client:
        h = await a_client.get("/api/admin/health")
        assert h.status_code == 200
        assert h.json()["role"] == "admin"
        assert h.headers.get("cache-control") == "no-store"
        assert h.headers.get("x-frame-options") == "DENY"

        # Player API path is 404 JSON on admin_app
        p_res = await a_client.get("/api/auth/me")
        assert p_res.status_code == 404

        # SPA static serving when dist-admin exists
        dist_dir = tmp_path / "dist-admin"
        (dist_dir / "assets").mkdir(parents=True)
        (dist_dir / "index.html").write_text("<html>admin-spa</html>", encoding="utf-8")
        (dist_dir / "assets" / "app.js").write_text("console.log('admin');", encoding="utf-8")
        monkeypatch.setattr(admin_app_module, "DIST_ADMIN_DIR", dist_dir)

        spa_root = await a_client.get("/")
        assert spa_root.status_code == 200
        assert "admin-spa" in spa_root.text

        spa_deep = await a_client.get("/users/42")
        assert spa_deep.status_code == 200
        assert "admin-spa" in spa_deep.text

        asset = await a_client.get("/assets/app.js")
        assert asset.status_code == 200
        assert "console.log('admin')" in asset.text

        # Unknown /api/* still returns 404 JSON, never index.html
        api_404 = await a_client.get("/api/admin/nonexistent")
        assert api_404.status_code == 404


async def test_bootstrap_admin_idempotency_and_force_reset(admin_env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ADMIN_ENABLED", True)
    monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_USERNAME", "boot_admin")
    monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_PASSWORD", "BootPass123")
    monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_DISPLAY_NAME", "引导管理员")
    monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_FORCE_RESET", False)

    async with admin_env() as db:
        first = await ensure_bootstrap_admin(db)
        assert first is not None
        assert first.username == "boot_admin"
        assert first.token_version == 1
        old_hash = first.password_hash

        # Second call with different password but FORCE_RESET=False must NOT overwrite
        monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_PASSWORD", "AnotherPass999")
        second = await ensure_bootstrap_admin(db)
        assert second is not None
        assert second.password_hash == old_hash
        assert second.token_version == 1

        # With FORCE_RESET=True, updates password and increments token_version
        monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_FORCE_RESET", True)
        third = await ensure_bootstrap_admin(db)
        assert third is not None
        assert third.password_hash != old_hash
        assert third.token_version == 2

        # Short bootstrap password rejected
        monkeypatch.setattr(settings, "ADMIN_BOOTSTRAP_PASSWORD", "short")
        with pytest.raises(ValueError):
            await ensure_bootstrap_admin(db)


async def test_admin_auth_change_password_logout_and_audit_no_plaintext(admin_env) -> None:
    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://admin") as client:
        # Wrong password -> 401
        bad = await client.post(
            "/api/admin/auth/login",
            json={"username": "rootadmin", "password": "WrongPassword1"},
        )
        assert bad.status_code == 401

        # Correct login
        token = await _login_admin(client)
        headers = {"Authorization": f"Bearer {token}"}

        me = await client.get("/api/admin/auth/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["username"] == "rootadmin"
        assert me.json()["last_login_at"] is not None

        # Cross-port token isolation: admin token rejected on player app
        async with AsyncClient(transport=ASGITransport(app=player_app), base_url="http://player") as p_client:
            p_me = await p_client.get("/api/auth/me", headers=headers)
            assert p_me.status_code == 401

        # Change password -> old token invalidated
        cp = await client.post(
            "/api/admin/auth/change-password",
            json={"current_password": "AdminPass123", "new_password": "NewAdminPass456"},
            headers=headers,
        )
        assert cp.status_code == 200

        me_old = await client.get("/api/admin/auth/me", headers=headers)
        assert me_old.status_code == 401

        # Login with new password & logout
        token2 = await _login_admin(client, password="NewAdminPass456")
        headers2 = {"Authorization": f"Bearer {token2}"}
        out = await client.post("/api/admin/auth/logout", headers=headers2)
        assert out.status_code == 200
        assert (await client.get("/api/admin/auth/me", headers=headers2)).status_code == 401

    # Verify audit logs never contain any plaintext password
    async with admin_env() as db:
        logs = (await db.scalars(select(AdminAuditLog))).all()
        assert len(logs) >= 4
        for log in logs:
            serialized = str(log.detail or "")
            assert "AdminPass123" not in serialized
            assert "NewAdminPass456" not in serialized
            assert "WrongPassword1" not in serialized


async def test_users_chips_rooms_tables_rounds_and_logs_e2e(admin_env) -> None:
    async with AsyncClient(transport=ASGITransport(app=player_app), base_url="http://player") as p_client:
        reg1 = await p_client.post(
            "/api/auth/register",
            json={"username": "player_one", "nickname": "玩家一号", "password": "PlayerPass1"},
        )
        reg2 = await p_client.post(
            "/api/auth/register",
            json={"username": "player_two", "nickname": "玩家二号", "password": "PlayerPass2"},
        )
        assert reg1.status_code == 201 and reg2.status_code == 201
        u1_id = reg1.json()["user"]["id"]
        u1_token = reg1.json()["access_token"]
        u2_id = reg2.json()["user"]["id"]

    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://admin") as a_client:
        # Player token must be rejected on admin_app
        assert (
            await a_client.get("/api/admin/users", headers={"Authorization": f"Bearer {u1_token}"})
        ).status_code == 401

        a_token = await _login_admin(a_client)
        a_headers = {"Authorization": f"Bearer {a_token}"}

        # Create room via admin
        r_create = await a_client.post(
            "/api/admin/rooms",
            json={
                "name": "管理后台VIP桌",
                "min_ante": 20,
                "max_ante": 200,
                "dealer_min_chips": 2000,
                "password": "vip99",
            },
            headers=a_headers,
        )
        assert r_create.status_code == 201
        room_id = r_create.json()["id"]
        assert r_create.json()["is_private"] is True

        # List users & detail
        u_list = await a_client.get("/api/admin/users?q=player_one", headers=a_headers)
        assert u_list.status_code == 200
        assert u_list.json()["total"] == 1
        assert u_list.json()["items"][0]["username"] == "player_one"

        u_detail = await a_client.get(f"/api/admin/users/{u1_id}", headers=a_headers)
        assert u_detail.status_code == 200
        assert u_detail.json()["stats"]["rounds_played"] == 0

        # Adjust chips in WAITING
        adj = await a_client.post(
            f"/api/admin/users/{u1_id}/adjust-chips",
            json={"delta": 5000, "reason": "VIP充值补偿"},
            headers=a_headers,
        )
        assert adj.status_code == 200
        assert adj.json()["chips_before"] == 10000
        assert adj.json()["chips_after"] == 15000

        # Sit users into the room and start an active round
        async with admin_env() as db:
            room_obj = await db.get(Room, room_id)
            assert room_obj is not None
        table = await room_manager.get_or_create_table(room_obj)
        table.auto_start_delay = 0

        ws1, ws2 = DummyWS(), DummyWS()
        await room_manager.broadcaster.connect(room_id, u1_id, ws1)  # type: ignore[arg-type]
        await room_manager.broadcaster.connect(room_id, u2_id, ws2)  # type: ignore[arg-type]
        await table.handle_sit_dealer(u1_id)
        await table.handle_sit_player(u2_id, 1)
        await table.handle_start_round(u1_id)
        await table.handle_place_ante(u2_id, 50)
        assert table.phase == "ACTION"

        # Dashboard overview reflects live connections & playing table
        ov = await a_client.get("/api/admin/dashboard/overview", headers=a_headers)
        assert ov.status_code == 200
        ov_body = ov.json()
        assert ov_body["online_connections"] == 2
        assert ov_body["online_users_count"] == 2
        assert ov_body["playing_tables_count"] == 1
        assert ov_body["total_users"] == 2

        # Live table snapshot masks unsettled ACTION hole cards by default (anti-cheat)
        snap_res = await a_client.get(f"/api/admin/tables/{room_id}", headers=a_headers)
        assert snap_res.status_code == 200
        snap = snap_res.json()
        assert snap["phase"] == "ACTION"
        assert snap["live_cards_masked"] is True
        assert len(snap["dealer"]["cards"]) == 5
        assert snap["dealer"]["cards"][0] is not None
        assert snap["dealer"]["cards"][1:] == [None, None, None, None]
        assert snap["dealer"]["hand_rank"] is None
        assert snap["dealer"]["qualified"] is None
        assert snap["players"][0]["cards"] == [None, None, None, None, None]
        assert snap["players"][0]["hand_rank"] is None

        # Mid-round conflicts return 409
        assert (
            await a_client.post(
                f"/api/admin/users/{u2_id}/adjust-chips",
                json={"delta": 100, "reason": "牌局中调账"},
                headers=a_headers,
            )
        ).status_code == 409
        assert (
            await a_client.patch(
                f"/api/admin/rooms/{room_id}",
                json={"min_ante": 50},
                headers=a_headers,
            )
        ).status_code == 409
        assert (
            await a_client.post(
                f"/api/admin/tables/{room_id}/kick/{u2_id}",
                json={"reason": "测试"},
                headers=a_headers,
            )
        ).status_code == 409

        # Abort round via admin API -> refunds 50 and resets to WAITING
        abort = await a_client.post(
            f"/api/admin/tables/{room_id}/abort-round",
            json={"reason": "异常局中止"},
            headers=a_headers,
        )
        assert abort.status_code == 200
        assert abort.json()["total_refunded"] == 50
        assert table.phase == "WAITING"

        # Kick u2 in WAITING via POST /api/admin/tables/{room_id}/kick/{user_id}
        kick = await a_client.post(
            f"/api/admin/tables/{room_id}/kick/{u2_id}",
            json={"reason": "清理座位"},
            headers=a_headers,
        )
        assert kick.status_code == 200
        assert kick.json()["was_seated"] is True
        assert ws2.closed and ws2.close_code == 4003

        # Update room config in WAITING & clear password
        upd = await a_client.patch(
            f"/api/admin/rooms/{room_id}",
            json={"name": "公开标准桌", "min_ante": 30, "max_ante": 300, "dealer_min_chips": 3000, "clear_password": True},
            headers=a_headers,
        )
        assert upd.status_code == 200
        assert upd.json()["name"] == "公开标准桌"
        assert upd.json()["is_private"] is False

        # Ban & unban u2
        ban = await a_client.post(
            f"/api/admin/users/{u2_id}/ban",
            json={"reason": "外挂测试"},
            headers=a_headers,
        )
        assert ban.status_code == 200
        assert ban.json()["user"]["is_banned"] is True

        unban = await a_client.post(
            f"/api/admin/users/{u2_id}/unban",
            json={"reason": "误封解除"},
            headers=a_headers,
        )
        assert unban.status_code == 200
        assert unban.json()["is_banned"] is False

        # Reset user password (no plaintext in audit log)
        rp = await a_client.post(
            f"/api/admin/users/{u2_id}/reset-password",
            json={"new_password": "ResetPass789"},
            headers=a_headers,
        )
        assert rp.status_code == 200

        # Force close room
        fc = await a_client.post(
            f"/api/admin/rooms/{room_id}/force-close",
            json={"reason": "维护关房"},
            headers=a_headers,
        )
        assert fc.status_code == 200
        assert fc.json()["closed"] is True
        assert ws1.closed and ws1.close_code == 4004

        # Rounds list + detail + time-range filters
        now_iso = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        rounds_res = await a_client.get(
            f"/api/admin/rounds?room_id={room_id}&start_time={past_iso}&end_time={now_iso}",
            headers=a_headers,
        )
        assert rounds_res.status_code == 200
        assert rounds_res.json()["total"] == 1
        aborted_round_id = rounds_res.json()["items"][0]["id"]
        assert rounds_res.json()["items"][0]["status"] == "aborted"

        round_detail = await a_client.get(f"/api/admin/rounds/{aborted_round_id}", headers=a_headers)
        assert round_detail.status_code == 200
        assert len(round_detail.json()["chip_logs"]) >= 2  # ANTE_BET + REFUND

        # Chip logs with biz_type & time range
        cl_res = await a_client.get(
            f"/api/admin/chip-logs?user_id={u1_id}&biz_type=ADMIN_ADJUST&start_time={past_iso}&end_time={now_iso}",
            headers=a_headers,
        )
        assert cl_res.status_code == 200
        assert cl_res.json()["total"] == 1
        assert cl_res.json()["items"][0]["change_amount"] == 5000

        # Audit logs with action & time range
        al_res = await a_client.get(
            f"/api/admin/audit-logs?action=USER_RESET_PASSWORD&start_time={past_iso}&end_time={now_iso}",
            headers=a_headers,
        )
        assert al_res.status_code == 200
        assert al_res.json()["total"] == 1
        assert "ResetPass789" not in str(al_res.json()["items"][0])


def test_dual_port_server_builder() -> None:
    dual_cfg = Settings(
        DEBUG=True,
        HOST="127.0.0.1",
        PORT=8001,
        ADMIN_ENABLED=True,
        ADMIN_HOST="127.0.0.1",
        ADMIN_PORT=8002,
    )
    servers = build_servers(dual_cfg)
    assert len(servers) == 2
    assert servers[0].config.port == 8001
    assert servers[1].config.port == 8002

    single_cfg = Settings(
        DEBUG=True,
        HOST="127.0.0.1",
        PORT=8001,
        ADMIN_ENABLED=False,
    )
    servers_single = build_servers(single_cfg)
    assert len(servers_single) == 1
    assert servers_single[0].config.port == 8001
