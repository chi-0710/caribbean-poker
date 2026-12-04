import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy import BigInteger, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool
from starlette.websockets import WebSocketDisconnect

import app.database as db_module
from app.api.deps import (
    SlidingWindowRateLimiter,
    auth_rate_limiter,
    extract_client_ip,
    is_trusted_proxy,
)
from app.config import settings
from app.database import Base, get_db
from app.game.room_manager import room_manager
from app.models.room import Room
from app.models.user import User
from app.security import (
    ALGORITHM,
    TokenRevocationStore,
    hash_password,
    login_attempt_tracker,
    token_revocation_store,
)
from app.ws.table_ws import is_ws_origin_allowed
from main import app


# Compile BigInteger primary keys as INTEGER on SQLite strictly for isolated tests,
# keeping app/models pure MySQL without touching the live MySQL database.
@compiles(BigInteger, "sqlite")
def _compile_bigint_for_sqlite(element, compiler, **kw):
    return "INTEGER"


def _build_isolated_sqlite_engine(db_path: Path):
    return create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )


@pytest.fixture(autouse=True)
def _reset_security_state():
    auth_rate_limiter.reset()
    login_attempt_tracker.reset()
    token_revocation_store.reset()
    yield
    auth_rate_limiter.reset()
    login_attempt_tracker.reset()
    token_revocation_store.reset()


@pytest.fixture
async def sec_session_factory(tmp_path: Path):
    eng = _build_isolated_sqlite_engine(tmp_path / "sec_async.db")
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


@pytest.fixture
def isolated_ws_client(tmp_path: Path):
    """Sync TestClient wired to an isolated tmp SQLite database (never touches live MySQL)."""
    eng = _build_isolated_sqlite_engine(tmp_path / "sec_ws.db")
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


async def test_register_password_policy_and_input_validation(sec_session_factory) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Weak passwords rejected
        weak_cases = [
            {"username": "u_short", "nickname": "短密码", "password": "abc1234"},  # < 8 chars
            {"username": "u_alpha", "nickname": "纯字母", "password": "abcdefgh"},  # no digit
            {"username": "u_digit", "nickname": "纯数字", "password": "12345678"},  # no letter
            {"username": "u_space", "nickname": "含空格", "password": "pass 1234"},  # whitespace
            {"username": "Alice123", "nickname": "同账号", "password": "alice123"},  # equals username
            {"username": "u_bytes", "nickname": "超字节", "password": "a1" + "密" * 25},  # > 72 UTF-8 bytes
        ]
        for payload in weak_cases:
            res = await client.post("/api/auth/register", json=payload)
            assert res.status_code == 422, f"Expected 422 for {payload}, got {res.status_code}"

        # Blank / invisible / control-character nicknames rejected
        bad_nicknames = ["   ", "\u200b\u200c", "合法\x00注入", "控制\n换行", "伪装\u202e字符"]
        for idx, nick in enumerate(bad_nicknames):
            res = await client.post(
                "/api/auth/register",
                json={"username": f"nick_bad_{idx}", "nickname": nick, "password": "Strong123"},
            )
            assert res.status_code == 422, f"Expected 422 for nickname {nick!r}"

        # Case-insensitive bot_ prefix rejected
        bot_res = await client.post(
            "/api/auth/register",
            json={"username": "BOT_spoof", "nickname": "冒充人机", "password": "Strong123"},
        )
        assert bot_res.status_code == 400

        # Valid strong registration succeeds with backward-compatible response shape
        ok = await client.post(
            "/api/auth/register",
            json={"username": "sec_alice", "nickname": "安全爱丽丝", "password": "Strong123"},
        )
        assert ok.status_code == 201
        body = ok.json()
        assert body["token_type"] == "bearer"
        assert body["access_token"]
        assert body["user"]["username"] == "sec_alice"
        assert body["user"]["chips"] == settings.INITIAL_CHIPS

        # Room name with control characters rejected
        headers = {"Authorization": f"Bearer {body['access_token']}"}
        bad_room = await client.post(
            "/api/rooms",
            json={"name": "VIP\x07房", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
            headers=headers,
        )
        assert bad_room.status_code == 422

        # Backward compatibility: legacy user with older 6-char password can still log in
        async with sec_session_factory() as db:
            legacy = User(
                username="legacy_user",
                nickname="老用户",
                password_hash=hash_password("123456"),
                chips=10000,
            )
            db.add(legacy)
            await db.commit()

        legacy_login = await client.post(
            "/api/auth/login",
            json={"username": "legacy_user", "password": "123456"},
        )
        assert legacy_login.status_code == 200
        assert legacy_login.json()["user"]["username"] == "legacy_user"


def test_jwt_claims_and_logout_revocation(isolated_ws_client) -> None:
    client, _factory = isolated_ws_client

    reg = client.post(
        "/api/auth/register",
        json={"username": "jwt_user", "nickname": "令牌用户", "password": "Strong123"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["id"]

    # Verify standard JWT claims are present
    decoded = jwt.decode(
        token,
        settings.SECRET_KEY,
        algorithms=[ALGORITHM],
        issuer=settings.JWT_ISSUER,
    )
    assert decoded["sub"] == str(user_id)
    assert decoded["iss"] == settings.JWT_ISSUER
    assert decoded["type"] == "access"
    assert isinstance(decoded["jti"], str) and len(decoded["jti"]) >= 16
    assert "iat" in decoded and "nbf" in decoded and "exp" in decoded

    # Forged tokens with invalid iss / type / missing jti are rejected
    now = datetime.now(timezone.utc)
    base_claims = {
        "sub": str(user_id),
        "username": "jwt_user",
        "iss": settings.JWT_ISSUER,
        "jti": "custom-jti-1",
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    bad_tokens = [
        jwt.encode({**base_claims, "iss": "other-issuer"}, settings.SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({**base_claims, "type": "refresh"}, settings.SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({k: v for k, v in base_claims.items() if k != "jti"}, settings.SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({**base_claims, "jti": "   "}, settings.SECRET_KEY, algorithm=ALGORITHM),
    ]
    for bad in bad_tokens:
        r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {bad}"})
        assert r.status_code == 401

    # Create a room for WS revocation test
    rm = client.post(
        "/api/rooms",
        json={"name": "登出测试桌", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert rm.status_code == 201
    room_id = rm.json()["id"]

    # Active logout revokes token immediately
    logout_res = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert logout_res.status_code == 200
    assert logout_res.json() == {"status": "ok", "message": "已退出登录"}

    # Revoked token rejected on REST and second logout
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    # Revoked token rejected on WebSocket
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(
            f"/ws/rooms/{room_id}",
            subprotocols=["caribbean-poker", f"bearer.{token}"],
        ):
            pass
    assert exc_info.value.code == 4001

    # Fresh login issues a new valid token with distinct jti
    relogin = client.post(
        "/api/auth/login",
        json={"username": "jwt_user", "password": "Strong123"},
    )
    assert relogin.status_code == 200
    new_token = relogin.json()["access_token"]
    assert new_token != token
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200

    # Revocation store expiry cleanup prevents memory leak
    store = TokenRevocationStore()
    store.revoke("expired_jti", exp=1000.0)
    assert len(store) == 0  # already expired -> not stored
    future_exp = datetime.now(timezone.utc).timestamp() + 120
    store.revoke("active_jti", exp=future_exp)
    assert store.is_revoked("active_jti") is True
    removed = store.cleanup(now=future_exp + 1)
    assert removed == 1
    assert len(store) == 0


async def test_account_login_lockout_and_recovery(sec_session_factory) -> None:
    transport = ASGITransport(app=app)
    orig_max = login_attempt_tracker.max_failed_attempts
    orig_lockout = login_attempt_tracker.lockout_seconds
    login_attempt_tracker.max_failed_attempts = 3
    login_attempt_tracker.lockout_seconds = 60
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            reg = await client.post(
                "/api/auth/register",
                json={"username": "lock_user", "nickname": "防爆破", "password": "Strong123"},
            )
            assert reg.status_code == 201

            # 1st & 2nd failures return 401
            for _ in range(2):
                r = await client.post(
                    "/api/auth/login",
                    json={"username": "lock_user", "password": "WrongPass1"},
                )
                assert r.status_code == 401

            # 3rd failure triggers account-level lockout (429 + Retry-After)
            r3 = await client.post(
                "/api/auth/login",
                json={"username": "lock_user", "password": "WrongPass1"},
            )
            assert r3.status_code == 429
            assert "Retry-After" in r3.headers

            # Even the CORRECT password is rejected while account is locked
            r_correct_while_locked = await client.post(
                "/api/auth/login",
                json={"username": "lock_user", "password": "Strong123"},
            )
            assert r_correct_while_locked.status_code == 429

            # Non-existent account also locks after threshold (no enumeration differential)
            for _ in range(2):
                assert (
                    await client.post(
                        "/api/auth/login",
                        json={"username": "ghost_acct", "password": "WrongPass1"},
                    )
                ).status_code == 401
            assert (
                await client.post(
                    "/api/auth/login",
                    json={"username": "ghost_acct", "password": "WrongPass1"},
                )
            ).status_code == 429

            # After lockout window expires, cleanup clears it and login succeeds
            login_attempt_tracker.reset()
            ok = await client.post(
                "/api/auth/login",
                json={"username": "lock_user", "password": "Strong123"},
            )
            assert ok.status_code == 200
    finally:
        login_attempt_tracker.max_failed_attempts = orig_max
        login_attempt_tracker.lockout_seconds = orig_lockout
        login_attempt_tracker.reset()


async def test_rate_limiter_trusted_proxy_and_bucket_cleanup(sec_session_factory) -> None:
    # 1. Unit tests for trusted proxy IP extraction
    assert is_trusted_proxy("127.0.0.1", ["127.0.0.1", "::1"]) is True
    assert is_trusted_proxy("10.0.0.5", ["10.0.0.0/8"]) is True
    assert is_trusted_proxy("203.0.113.9", ["127.0.0.1", "::1"]) is False

    def _fake_request(peer_host: str, headers: dict[str, str]):
        return SimpleNamespace(
            client=SimpleNamespace(host=peer_host),
            headers={k.lower(): v for k, v in headers.items()},
        )

    # Untrusted peer CANNOT spoof X-Forwarded-For or X-Real-IP
    untrusted_req = _fake_request(
        "203.0.113.50",
        {"x-forwarded-for": "1.1.1.1", "x-real-ip": "2.2.2.2"},
    )
    assert extract_client_ip(untrusted_req) == "203.0.113.50"  # type: ignore[arg-type]

    # Trusted proxy (127.0.0.1): rightmost untrusted IP wins even if attacker prepended fake XFF
    proxied_req = _fake_request(
        "127.0.0.1",
        {"x-forwarded-for": "9.9.9.9, 198.51.100.42"},
    )
    assert extract_client_ip(proxied_req) == "198.51.100.42"  # type: ignore[arg-type]

    # Trusted proxy fallback to X-Real-IP when XFF is absent
    real_ip_req = _fake_request("127.0.0.1", {"x-real-ip": "198.51.100.88"})
    assert extract_client_ip(real_ip_req) == "198.51.100.88"  # type: ignore[arg-type]

    # 2. HTTP test: rotating spoofed X-Forwarded-For from direct untrusted client cannot bypass rate limit
    orig_max = auth_rate_limiter.max_requests
    auth_rate_limiter.reset()
    auth_rate_limiter.max_requests = 2
    try:
        untrusted_transport = ASGITransport(app=app, client=("203.0.113.50", 54321))
        async with AsyncClient(transport=untrusted_transport, base_url="http://test") as client:
            r1 = await client.post(
                "/api/auth/login",
                json={"username": "nobody", "password": "x"},
                headers={"X-Forwarded-For": "10.1.1.1"},
            )
            r2 = await client.post(
                "/api/auth/login",
                json={"username": "nobody", "password": "x"},
                headers={"X-Forwarded-For": "10.2.2.2"},
            )
            r3 = await client.post(
                "/api/auth/login",
                json={"username": "nobody", "password": "x"},
                headers={"X-Forwarded-For": "10.3.3.3"},
            )
            assert r1.status_code == 401
            assert r2.status_code == 401
            assert r3.status_code == 429
            assert "Retry-After" in r3.headers

        # From a trusted proxy (127.0.0.1), rotating only the spoofed leftmost XFF entry
        # while the proxy appends the real client IP still triggers rate limiting.
        auth_rate_limiter.reset()
        trusted_transport = ASGITransport(app=app, client=("127.0.0.1", 54321))
        async with AsyncClient(transport=trusted_transport, base_url="http://test") as client:
            t1 = await client.post(
                "/api/auth/login",
                json={"username": "nobody", "password": "x"},
                headers={"X-Forwarded-For": "1.1.1.1, 198.51.100.77"},
            )
            t2 = await client.post(
                "/api/auth/login",
                json={"username": "nobody", "password": "x"},
                headers={"X-Forwarded-For": "2.2.2.2, 198.51.100.77"},
            )
            t3 = await client.post(
                "/api/auth/login",
                json={"username": "nobody", "password": "x"},
                headers={"X-Forwarded-For": "3.3.3.3, 198.51.100.77"},
            )
            assert t1.status_code == 401
            assert t2.status_code == 401
            assert t3.status_code == 429
    finally:
        auth_rate_limiter.max_requests = orig_max
        auth_rate_limiter.reset()

    # 3. Periodic cleanup removes expired buckets (no memory leak) & enforces max_keys cap
    limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=10, max_keys=3)
    for i in range(5):
        allowed, _ = limiter.allow(f"ip-{i}")
        assert allowed is True
    assert len(limiter) <= 3
    removed = limiter.cleanup(now=1e12)
    assert removed > 0
    assert len(limiter) == 0


async def test_security_response_headers_middleware(sec_session_factory) -> None:
    untrusted_transport = ASGITransport(app=app, client=("203.0.113.50", 54321))
    async with AsyncClient(transport=untrusted_transport, base_url="http://test") as client:
        res = await client.get("/api/health")
        assert res.status_code == 200
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("x-frame-options") == "DENY"
        assert res.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert "camera=()" in res.headers.get("permissions-policy", "")
        assert res.headers.get("x-permitted-cross-domain-policies") == "none"
        assert res.headers.get("cross-origin-opener-policy") == "same-origin"
        assert res.headers.get("cross-origin-resource-policy") == "same-site"
        assert res.headers.get("cache-control") == "no-store"
        # Plain HTTP without trusted proxy must NOT emit HSTS
        assert "strict-transport-security" not in res.headers

        # Spoofed X-Forwarded-Proto from untrusted peer does NOT emit HSTS
        spoof_hsts = await client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
        assert "strict-transport-security" not in spoof_hsts.headers

    # Trusted proxy with X-Forwarded-Proto: https emits HSTS
    trusted_transport = ASGITransport(app=app, client=("127.0.0.1", 54321))
    async with AsyncClient(transport=trusted_transport, base_url="http://test") as proxied_client:
        proxied_hsts = await proxied_client.get(
            "/api/health", headers={"X-Forwarded-Proto": "https"}
        )
        assert "max-age=31536000" in proxied_hsts.headers.get("strict-transport-security", "")

    # Direct HTTPS scheme emits HSTS
    async with AsyncClient(transport=untrusted_transport, base_url="https://test") as https_client:
        https_res = await https_client.get("/api/health")
        assert https_res.status_code == 200
        assert "max-age=31536000" in https_res.headers.get("strict-transport-security", "")


async def test_delete_room_toctou_race_and_validation(sec_session_factory) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r_owner = await client.post(
            "/api/auth/register",
            json={"username": "rm_owner", "nickname": "房主", "password": "Strong123"},
        )
        r_other = await client.post(
            "/api/auth/register",
            json={"username": "rm_other", "nickname": "旁人", "password": "Strong123"},
        )
        assert r_owner.status_code == 201 and r_other.status_code == 201
        owner_headers = {"Authorization": f"Bearer {r_owner.json()['access_token']}"}
        other_headers = {"Authorization": f"Bearer {r_other.json()['access_token']}"}
        other_id = r_other.json()["user"]["id"]

        # Invalid room_id <= 0 rejected with 422
        assert (await client.get("/api/rooms/0", headers=owner_headers)).status_code == 422
        assert (await client.delete("/api/rooms/0", headers=owner_headers)).status_code == 422

        # Create room
        rm = await client.post(
            "/api/rooms",
            json={"name": "竞态测试桌", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
            headers=owner_headers,
        )
        assert rm.status_code == 201
        room_id = rm.json()["id"]

        # Non-owner cannot delete
        assert (await client.delete(f"/api/rooms/{room_id}", headers=other_headers)).status_code == 403

        # Seated player blocks delete (409)
        table = room_manager.get_table(room_id)
        assert table is not None
        await table.handle_sit_player(other_id, 1)
        assert (await client.delete(f"/api/rooms/{room_id}", headers=owner_headers)).status_code == 409
        await table.handle_leave_seat(other_id)

        # Concurrent race: DELETE vs sit_player MUST NOT both succeed!
        del_task = asyncio.create_task(client.delete(f"/api/rooms/{room_id}", headers=owner_headers))
        sit_task = asyncio.create_task(table.handle_sit_player(other_id, 2))
        del_res, _ = await asyncio.gather(del_task, sit_task)

        async with sec_session_factory() as db:
            db_room = await db.get(Room, room_id)
            assert db_room is not None
            if del_res.status_code == 204:
                # Room closed: player must NOT have been seated in the closed table
                assert db_room.status == "closed"
                assert table.closed is True
                assert table.players[2] is None
                assert room_manager.get_table(room_id) is None
            else:
                # Player sat first: delete must have failed with 409 and room stays active
                assert del_res.status_code == 409
                assert db_room.status == "active"
                assert table.players[2] is not None
                await table.handle_leave_seat(other_id)
                assert (await client.delete(f"/api/rooms/{room_id}", headers=owner_headers)).status_code == 204

        # Concurrent double-delete on a fresh room: exactly one 204 and one 404
        rm2 = await client.post(
            "/api/rooms",
            json={"name": "双删测试桌", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
            headers=owner_headers,
        )
        room2_id = rm2.json()["id"]
        d1, d2 = await asyncio.gather(
            client.delete(f"/api/rooms/{room2_id}", headers=owner_headers),
            client.delete(f"/api/rooms/{room2_id}", headers=owner_headers),
        )
        assert sorted([d1.status_code, d2.status_code]) == [204, 404]


def test_ws_origin_whitelist_cswsh_defense(isolated_ws_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _factory = isolated_ws_client
    monkeypatch.setattr(
        settings,
        "CORS_ORIGINS",
        "http://localhost:5173,https://poker.example.com",
    )

    assert is_ws_origin_allowed(None) is True
    assert is_ws_origin_allowed("http://localhost:5173") is True
    assert is_ws_origin_allowed("http://LOCALHOST:5173/") is True
    assert is_ws_origin_allowed("https://poker.example.com:443") is True
    assert is_ws_origin_allowed("https://evil.example.com") is False
    assert is_ws_origin_allowed("http://localhost:5173.evil.com") is False
    assert is_ws_origin_allowed("null") is False

    reg = client.post(
        "/api/auth/register",
        json={"username": "ws_orig_u", "nickname": "来源测试", "password": "Strong123"},
    )
    token = reg.json()["access_token"]
    rm = client.post(
        "/api/rooms",
        json={"name": "Origin测试桌", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
        headers={"Authorization": f"Bearer {token}"},
    )
    room_id = rm.json()["id"]

    # Disallowed Origin is rejected before handshake acceptance (4003)
    with pytest.raises(WebSocketDisconnect) as exc_evil:
        with client.websocket_connect(
            f"/ws/rooms/{room_id}",
            subprotocols=["caribbean-poker", f"bearer.{token}"],
            headers={"Origin": "https://evil.example.com"},
        ):
            pass
    assert exc_evil.value.code == 4003

    # Null Origin is rejected
    with pytest.raises(WebSocketDisconnect) as exc_null:
        with client.websocket_connect(
            f"/ws/rooms/{room_id}",
            subprotocols=["caribbean-poker", f"bearer.{token}"],
            headers={"Origin": "null"},
        ):
            pass
    assert exc_null.value.code == 4003

    # Whitelisted Origin succeeds
    with client.websocket_connect(
        f"/ws/rooms/{room_id}",
        subprotocols=["caribbean-poker", f"bearer.{token}"],
        headers={"Origin": "http://localhost:5173"},
    ) as ws:
        snap = ws.receive_json()
        assert snap["type"] == "room_state"
        assert snap["payload"]["room_id"] == room_id


def test_ws_rate_limit_and_malformed_payload_defense(
    isolated_ws_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _factory = isolated_ws_client
    monkeypatch.setattr(settings, "WS_MAX_MESSAGES_PER_WINDOW", 6)
    monkeypatch.setattr(settings, "WS_RATE_LIMIT_WINDOW_SECONDS", 60)
    monkeypatch.setattr(settings, "WS_MAX_MESSAGE_BYTES", 256)

    reg = client.post(
        "/api/auth/register",
        json={"username": "ws_fuzz_u", "nickname": "载荷测试", "password": "Strong123"},
    )
    token = reg.json()["access_token"]
    rm = client.post(
        "/api/rooms",
        json={"name": "载荷测试桌", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
        headers={"Authorization": f"Bearer {token}"},
    )
    room_id = rm.json()["id"]

    # 1. Malformed / oversized / bool-as-int / binary payloads return structured errors without crashing
    with client.websocket_connect(
        f"/ws/rooms/{room_id}",
        subprotocols=["caribbean-poker", f"bearer.{token}"],
    ) as ws:
        assert ws.receive_json()["type"] == "room_state"

        # Invalid JSON text
        ws.send_text("{broken json")
        err1 = ws.receive_json()
        assert err1["type"] == "error" and err1["payload"]["code"] == "INVALID_JSON"

        # Non-object JSON
        ws.send_text("[1, 2, 3]")
        err2 = ws.receive_json()
        assert err2["type"] == "error" and err2["payload"]["code"] == "INVALID_PAYLOAD"

        # Non-dict payload
        ws.send_json({"type": "sit_player", "payload": "invalid"})
        err3 = ws.receive_json()
        assert err3["type"] == "error" and err3["payload"]["code"] == "INVALID_PAYLOAD"

        # Bool masquerading as seat_no=1 must be rejected as INVALID_SEAT
        ws.send_json({"type": "sit_player", "payload": {"seat_no": True}})
        err4 = ws.receive_json()
        assert err4["type"] == "error" and err4["payload"]["code"] == "INVALID_SEAT"

        # Oversized payload rejected
        ws.send_text('{"type":"ping","payload":{"pad":"' + ("A" * 400) + '"}}')
        err5 = ws.receive_json()
        assert err5["type"] == "error" and err5["payload"]["code"] == "PAYLOAD_TOO_LARGE"

        # Binary frame rejected cleanly
        ws.send_bytes(b"\x00\x01\x02")
        err6 = ws.receive_json()
        assert err6["type"] == "error" and err6["payload"]["code"] == "INVALID_PAYLOAD"

    # 2. Per-connection rate limit triggers RATE_LIMITED and closes after repeated strikes (4008)
    with client.websocket_connect(
        f"/ws/rooms/{room_id}",
        subprotocols=["caribbean-poker", f"bearer.{token}"],
    ) as ws:
        assert ws.receive_json()["type"] == "room_state"

        # Consume all 6 allowed messages
        for _ in range(6):
            ws.send_json({"type": "ping", "payload": {}})
            assert ws.receive_json()["type"] == "pong"

        # Next 4 exceed limit -> RATE_LIMITED errors; 5th strike triggers close 4008
        for _ in range(5):
            ws.send_json({"type": "ping", "payload": {}})
            msg = ws.receive_json()
            assert msg["type"] == "error" and msg["payload"]["code"] == "RATE_LIMITED"

        with pytest.raises(WebSocketDisconnect) as exc_rl:
            ws.receive_json()
        assert exc_rl.value.code == 4008


def test_ws_bot_control_authorization(isolated_ws_client) -> None:
    client, _factory = isolated_ws_client

    r_owner = client.post(
        "/api/auth/register",
        json={"username": "ctrl_owner", "nickname": "房主甲", "password": "Strong123"},
    )
    r_spec = client.post(
        "/api/auth/register",
        json={"username": "ctrl_spec", "nickname": "旁观乙", "password": "Strong123"},
    )
    assert r_owner.status_code == 201 and r_spec.status_code == 201
    tok_owner = r_owner.json()["access_token"]
    tok_spec = r_spec.json()["access_token"]

    # Create private room owned by bot_owner
    rm = client.post(
        "/api/rooms",
        json={"name": "权限测试桌", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
        headers={"Authorization": f"Bearer {tok_owner}"},
    )
    private_room_id = rm.json()["id"]

    # Fetch a default system room (created_by is None) created during lifespan
    rooms_list = client.get("/api/rooms", headers={"Authorization": f"Bearer {tok_owner}"}).json()
    default_room = next(r for r in rooms_list if r["id"] != private_room_id)
    default_room_id = default_room["id"]

    def recv_until(ws, predicate):
        for _ in range(25):
            msg = ws.receive_json()
            if predicate(msg):
                return msg
        raise AssertionError("Expected WebSocket message not received")

    # Part A: Private room — unseated non-owner spectator CANNOT summon/add/dismiss/remove bots
    with (
        client.websocket_connect(
            f"/ws/rooms/{private_room_id}",
            subprotocols=["caribbean-poker", f"bearer.{tok_owner}"],
        ) as ws_owner,
        client.websocket_connect(
            f"/ws/rooms/{private_room_id}",
            subprotocols=["caribbean-poker", f"bearer.{tok_spec}"],
        ) as ws_spec,
    ):
        assert ws_owner.receive_json()["type"] == "room_state"
        assert ws_spec.receive_json()["type"] == "room_state"

        # Unseated spectator blocked from summoning bot dealer or adding bot player
        ws_spec.send_json({"type": "summon_bot_dealer", "payload": {}})
        err_d = recv_until(ws_spec, lambda m: m.get("type") == "error")
        assert err_d["payload"]["code"] == "FORBIDDEN"

        ws_spec.send_json({"type": "add_bot_player", "payload": {"seat_no": 2}})
        err_p = recv_until(ws_spec, lambda m: m.get("type") == "error")
        assert err_p["payload"]["code"] == "FORBIDDEN"

        # Room owner CAN summon AI dealer & add AI player even before sitting
        ws_owner.send_json({"type": "summon_bot_dealer", "payload": {}})
        st1 = recv_until(
            ws_owner,
            lambda m: m.get("type") == "room_state" and m["payload"]["dealer"] is not None,
        )
        assert st1["payload"]["dealer"]["is_bot"] is True

        ws_owner.send_json({"type": "add_bot_player", "payload": {"seat_no": 2}})
        st2 = recv_until(
            ws_owner,
            lambda m: m.get("type") == "room_state" and m["payload"]["players"][1] is not None,
        )
        assert st2["payload"]["players"][1]["is_bot"] is True

        # Unseated spectator STILL blocked from dismissing/removing bots
        ws_spec.send_json({"type": "dismiss_bot_dealer", "payload": {}})
        err_dis = recv_until(ws_spec, lambda m: m.get("type") == "error")
        assert err_dis["payload"]["code"] == "FORBIDDEN"

        ws_spec.send_json({"type": "remove_bot_player", "payload": {"seat_no": 2}})
        err_rem = recv_until(ws_spec, lambda m: m.get("type") == "error")
        assert err_rem["payload"]["code"] == "FORBIDDEN"

        # Once spectator sits down as a human player, they CAN manage bots
        ws_spec.send_json({"type": "sit_player", "payload": {"seat_no": 1}})
        recv_until(
            ws_spec,
            lambda m: m.get("type") == "room_state" and m["payload"]["players"][0] is not None,
        )
        ws_spec.send_json({"type": "remove_bot_player", "payload": {"seat_no": 2}})
        st_removed = recv_until(
            ws_spec,
            lambda m: m.get("type") == "room_state" and m["payload"]["players"][1] is None,
        )
        assert st_removed["payload"]["players"][1] is None

        ws_spec.send_json({"type": "dismiss_bot_dealer", "payload": {}})
        st_dismissed = recv_until(
            ws_spec,
            lambda m: m.get("type") == "room_state" and m["payload"]["dealer"] is None,
        )
        assert st_dismissed["payload"]["dealer"] is None

    # Part B: Default room (created_by=None) — single-player UX preserved while blocking other spectators
    with (
        client.websocket_connect(
            f"/ws/rooms/{default_room_id}",
            subprotocols=["caribbean-poker", f"bearer.{tok_owner}"],
        ) as ws_first,
        client.websocket_connect(
            f"/ws/rooms/{default_room_id}",
            subprotocols=["caribbean-poker", f"bearer.{tok_spec}"],
        ) as ws_second,
    ):
        assert ws_first.receive_json()["type"] == "room_state"
        assert ws_second.receive_json()["type"] == "room_state"

        # First preparer on empty default table can summon AI dealer before sitting
        ws_first.send_json({"type": "summon_bot_dealer", "payload": {}})
        st_def = recv_until(
            ws_first,
            lambda m: m.get("type") == "room_state" and m["payload"]["dealer"] is not None,
        )
        assert st_def["payload"]["dealer"]["is_bot"] is True

        # Second unseated spectator cannot hijack or dismiss the AI dealer
        ws_second.send_json({"type": "dismiss_bot_dealer", "payload": {}})
        err_hijack = recv_until(ws_second, lambda m: m.get("type") == "error")
        assert err_hijack["payload"]["code"] == "FORBIDDEN"

        # After first player sits down, second unseated spectator remains blocked
        ws_first.send_json({"type": "sit_player", "payload": {"seat_no": 1}})
        recv_until(
            ws_first,
            lambda m: m.get("type") == "room_state" and m["payload"]["players"][0] is not None,
        )
        ws_second.send_json({"type": "add_bot_player", "payload": {"seat_no": 3}})
        err_spec_add = recv_until(ws_second, lambda m: m.get("type") == "error")
        assert err_spec_add["payload"]["code"] == "FORBIDDEN"
