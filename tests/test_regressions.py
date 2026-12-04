import asyncio
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import app.database as db_module
from app.api.deps import auth_rate_limiter
from app.config import Settings
from app.database import Base, build_engine, get_db
from app.game.broadcaster import InMemoryBroadcaster
from app.game.room_manager import RoomManager, room_manager
from app.game.table_engine import TableEngine
from app.models.game import ChipLog, GameRound
from app.models.room import Room
from app.models.user import User
from app.schemas.auth import RegisterRequest
from app.services.auth_service import register_user
from app.services.ledger_service import (
    deduct_ante_with_round,
    deduct_wager,
    reconcile_unfinished_rounds,
)
from main import app


class _RecordingWebSocket:
    def __init__(self, *, hang_seconds: float = 0.0) -> None:
        self.messages: list[dict] = []
        self.hang_seconds = hang_seconds

    async def send_json(self, data: dict) -> None:
        if self.hang_seconds > 0:
            await asyncio.sleep(self.hang_seconds)
        self.messages.append(data)


@pytest.fixture
async def reg_session_factory(tmp_path: Path):
    db_path = tmp_path / "reg_poker.db"
    eng = build_engine(f"sqlite+aiosqlite:///{db_path}")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=eng, expire_on_commit=False)
    yield factory
    await eng.dispose()


async def test_timer_driven_full_lifecycle_and_chip_conservation(reg_session_factory) -> None:
    """B-1 regression: auto_start -> BETTING timeout -> ACTION timeout -> SHOWDOWN -> WAITING."""
    async with reg_session_factory() as db:
        room = Room(name="计时器测试桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)
        room_id = room.id

        dealer_u, _ = await register_user(
            db, RegisterRequest(username="tm_dealer", nickname="庄", password="password123")
        )
        p1_u, _ = await register_user(
            db, RegisterRequest(username="tm_p1", nickname="闲1", password="password123")
        )
        p2_u, _ = await register_user(
            db, RegisterRequest(username="tm_p2", nickname="闲2", password="password123")
        )

    broadcaster = InMemoryBroadcaster()
    ws_d = _RecordingWebSocket()
    ws_p1 = _RecordingWebSocket()
    await broadcaster.connect(room_id, dealer_u.id, ws_d)  # type: ignore[arg-type]
    await broadcaster.connect(room_id, p1_u.id, ws_p1)  # type: ignore[arg-type]

    table = TableEngine(
        room_id=room_id,
        room_name="计时器测试桌",
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=reg_session_factory,
        betting_timeout=0.2,  # type: ignore[arg-type]
        action_timeout=0.2,  # type: ignore[arg-type]
        showdown_delay=0.35,  # type: ignore[arg-type]
        auto_start_delay=0.1,  # type: ignore[arg-type]
    )

    async def _wait_for_phase(target: str, timeout: float = 2.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            if table.phase == target:
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"Timed out waiting for phase={target}, got {table.phase}")

    try:
        await table.handle_sit_dealer(dealer_u.id)
        await table.handle_sit_player(p1_u.id, 1)
        await table.handle_sit_player(p2_u.id, 2)

        # Wait for auto_start_delay -> BETTING
        await _wait_for_phase("BETTING")
        await asyncio.sleep(0.02)
        assert any(
            m.get("type") == "room_state" and m["payload"]["phase"] == "BETTING"
            for m in ws_p1.messages
        )

        # Only p1 places ante; p2 lets BETTING timeout expire
        await table.handle_place_ante(p1_u.id, 10)
        await _wait_for_phase("ACTION")
        await asyncio.sleep(0.02)
        assert any(
            m.get("type") == "room_state" and m["payload"]["phase"] == "ACTION"
            for m in ws_p1.messages
        )

        # Nobody acts -> ACTION timeout settles round and enters SHOWDOWN
        await _wait_for_phase("SHOWDOWN")
        await asyncio.sleep(0.02)
        assert table.last_settlement is not None
        assert any(m.get("type") == "round_settled" for m in ws_p1.messages)

        async with reg_session_factory() as db:
            rounds = (await db.scalars(select(GameRound))).all()
            assert len(rounds) == 1
            assert rounds[0].status == "settled"
            users = (await db.scalars(select(User))).all()
            assert sum(u.chips for u in users) == 30000

        # SHOWDOWN delay resets table back to WAITING and broadcasts
        await _wait_for_phase("WAITING")
        await asyncio.sleep(0.02)
        assert any(
            m.get("type") == "room_state" and m["payload"]["phase"] == "WAITING"
            for m in ws_d.messages[-3:]
        )
    finally:
        table._cancel_all_timers()


async def test_settlement_failure_refunds_wagers_and_startup_reconciliation(
    reg_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B-2 regression: failed settlement refunds bets; startup reconciles in_progress rounds."""
    async with reg_session_factory() as db:
        room = Room(name="退款对账桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)
        room_id = room.id

        dealer_u, _ = await register_user(
            db, RegisterRequest(username="rf_dealer", nickname="庄", password="password123")
        )
        p1_u, _ = await register_user(
            db, RegisterRequest(username="rf_p1", nickname="闲1", password="password123")
        )

    broadcaster = InMemoryBroadcaster()
    table = TableEngine(
        room_id=room_id,
        room_name="退款对账桌",
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=reg_session_factory,
        betting_timeout=30,
        action_timeout=30,
        showdown_delay=0,
        auto_start_delay=0,
    )

    await table.handle_sit_dealer(dealer_u.id)
    await table.handle_sit_player(p1_u.id, 1)
    await table.handle_start_round(dealer_u.id)
    await table.handle_place_ante(p1_u.id, 50)
    assert table.phase == "ACTION"

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("Simulated DB error during settlement")

    monkeypatch.setattr("app.game.table_engine.persist_and_settle_round", _boom)

    await table.handle_player_action(p1_u.id, "fold")
    assert table.phase == "WAITING"

    async with reg_session_factory() as db:
        p1_db = await db.get(User, p1_u.id)
        assert p1_db is not None and p1_db.chips == 10000
        gr = (await db.scalars(select(GameRound))).one()
        assert gr.status == "aborted"

    # Simulate abrupt crash mid-round with in_progress GameRound + ANTE_BET + CALL_BET
    async with reg_session_factory() as db:
        bal, crashed_round_id = await deduct_ante_with_round(
            db=db,
            room_id=room_id,
            dealer_user_id=dealer_u.id,
            round_id=None,
            user_id=p1_u.id,
            amount=100,
            min_balance_required=300,
            remark="崩溃前底注",
        )
        assert bal == 9900
        bal2 = await deduct_wager(
            db=db,
            user_id=p1_u.id,
            amount=200,
            min_balance_required=200,
            biz_type="CALL_BET",
            remark="崩溃前加注",
            round_id=crashed_round_id,
        )
        assert bal2 == 9700

        reconciled_count = await reconcile_unfinished_rounds(db)
        assert reconciled_count == 1
        # Idempotent second run
        assert await reconcile_unfinished_rounds(db) == 0

        p1_after = await db.get(User, p1_u.id)
        assert p1_after is not None and p1_after.chips == 10000
        crashed_gr = await db.get(GameRound, crashed_round_id)
        assert crashed_gr is not None and crashed_gr.status == "aborted"


async def test_cross_room_seat_exclusivity_and_idle_cleanup(reg_session_factory) -> None:
    """B-3 & B-10 regression: user cannot sit in two rooms concurrently; idle tables evict."""
    async with reg_session_factory() as db:
        r1 = Room(name="房1", min_ante=10, max_ante=100, dealer_min_chips=2000)
        r2 = Room(name="房2", min_ante=10, max_ante=100, dealer_min_chips=2000)
        db.add_all([r1, r2])
        await db.commit()
        await db.refresh(r1)
        await db.refresh(r2)
        u, _ = await register_user(
            db, RegisterRequest(username="multi_u", nickname="跨房用户", password="password123")
        )

    mgr = RoomManager(broadcaster=InMemoryBroadcaster(), session_factory=reg_session_factory)
    t1 = await mgr.get_or_create_table(r1)
    t2 = await mgr.get_or_create_table(r2)

    await t1.handle_sit_dealer(u.id)
    assert t1.dealer is not None and t1.dealer.user_id == u.id

    await t2.handle_sit_dealer(u.id)
    await t2.handle_sit_player(u.id, 1)
    assert t2.dealer is None
    assert t2.players[1] is None

    # Leave t1 -> both tables empty & idle -> cleanup_idle_tables(0) evicts both
    await t1.handle_leave_seat(u.id)
    removed = await mgr.cleanup_idle_tables(max_idle_seconds=0)
    assert removed == 2
    assert mgr.get_table(r1.id) is None


async def test_broadcaster_timeout_disconnects_slow_client() -> None:
    """B-4 regression: slow socket times out and is disconnected without hanging."""
    broadcaster = InMemoryBroadcaster(send_timeout=0.05)
    slow_ws = _RecordingWebSocket(hang_seconds=1.0)
    fast_ws = _RecordingWebSocket()
    await broadcaster.connect(1, 10, slow_ws)  # type: ignore[arg-type]
    await broadcaster.connect(1, 20, fast_ws)  # type: ignore[arg-type]

    await asyncio.wait_for(
        broadcaster.send_batch(
            1,
            {
                10: {"type": "ping", "payload": {}},
                20: {"type": "ping", "payload": {}},
            },
        ),
        timeout=0.5,
    )
    assert not broadcaster.is_user_connected(1, 10)
    assert broadcaster.is_user_connected(1, 20)
    assert len(fast_ws.messages) == 1


async def test_disconnect_grace_evicts_offline_seated_player(reg_session_factory) -> None:
    """B-5 regression: disconnected player/dealer is evicted after grace timeout."""
    async with reg_session_factory() as db:
        room = Room(name="掉线踢出桌", min_ante=10, max_ante=100, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)
        u, _ = await register_user(
            db, RegisterRequest(username="dc_user", nickname="掉线玩家", password="password123")
        )

    broadcaster = InMemoryBroadcaster()
    table = TableEngine(
        room_id=room.id,
        room_name="掉线踢出桌",
        min_ante=10,
        max_ante=100,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=reg_session_factory,
        disconnect_grace_seconds=0.1,  # type: ignore[arg-type]
        auto_start_delay=0,
    )
    ws = _RecordingWebSocket()
    await broadcaster.connect(room.id, u.id, ws)  # type: ignore[arg-type]
    await table.handle_sit_player(u.id, 1)
    assert table.players[1] is not None

    await broadcaster.disconnect(room.id, u.id, ws)  # type: ignore[arg-type]
    await table.handle_user_disconnected(u.id)
    await asyncio.sleep(0.2)
    assert table.players[1] is None


async def test_api_validation_utc_timezone_room_delete_and_rate_limit(reg_session_factory) -> None:
    """B-6, B-7, B-8, B-9, B-10 regressions."""
    # B-9: insecure SECRET_KEY rejected when DEBUG=False
    with pytest.raises(ValidationError):
        Settings(DEBUG=False, SECRET_KEY="dev-local-secret-key-caribbean-stud-poker-2026")
    prod_cfg = Settings(
        DEBUG=False,
        SECRET_KEY="x" * 32,
        ADMIN_JWT_SECRET_KEY="y" * 32,
    )
    assert prod_cfg.DEBUG is False

    async def _override_get_db():
        async with reg_session_factory() as session:
            yield session

    auth_rate_limiter.reset()
    app.dependency_overrides[get_db] = _override_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # B-7: whitespace-only nickname rejected with 422
            ws_nick = await client.post(
                "/api/auth/register",
                json={"username": "valid_u1", "nickname": "   ", "password": "password123"},
            )
            assert ws_nick.status_code == 422

            # B-6: created_at ends with UTC 'Z'
            ok = await client.post(
                "/api/auth/register",
                json={"username": "utc_user", "nickname": "时间用户", "password": "password123"},
            )
            assert ok.status_code == 201
            assert ok.json()["user"]["created_at"].endswith("Z")
            headers = {"Authorization": f"Bearer {ok.json()['access_token']}"}

            # B-10: room creation limit + delete room
            created_ids: list[int] = []
            for idx in range(5):
                rm = await client.post(
                    "/api/rooms",
                    json={
                        "name": f"限额房{idx}",
                        "min_ante": 10,
                        "max_ante": 100,
                        "dealer_min_chips": 2000,
                    },
                    headers=headers,
                )
                assert rm.status_code == 201
                assert rm.json()["created_at"].endswith("Z")
                created_ids.append(rm.json()["id"])

            over_limit = await client.post(
                "/api/rooms",
                json={
                    "name": "超限房",
                    "min_ante": 10,
                    "max_ante": 100,
                    "dealer_min_chips": 2000,
                },
                headers=headers,
            )
            assert over_limit.status_code == 400

            del_res = await client.delete(f"/api/rooms/{created_ids[0]}", headers=headers)
            assert del_res.status_code == 204
            get_deleted = await client.get(f"/api/rooms/{created_ids[0]}", headers=headers)
            assert get_deleted.status_code == 404

            # B-10: auth rate limiter triggers 429
            orig_max = auth_rate_limiter.max_requests
            auth_rate_limiter.reset()
            auth_rate_limiter.max_requests = 2
            try:
                assert (
                    await client.post(
                        "/api/auth/login",
                        json={"username": "utc_user", "password": "wrong"},
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/api/auth/login",
                        json={"username": "utc_user", "password": "wrong"},
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/api/auth/login",
                        json={"username": "utc_user", "password": "wrong"},
                    )
                ).status_code == 429
            finally:
                auth_rate_limiter.max_requests = orig_max
                auth_rate_limiter.reset()
    finally:
        app.dependency_overrides.clear()


async def test_concurrent_duplicate_register_returns_409(reg_session_factory) -> None:
    """B-8 regression: race condition on unique username yields 409 instead of 500."""
    req = RegisterRequest(username="race_user", nickname="并发", password="password123")
    async with reg_session_factory() as db1, reg_session_factory() as db2:
        results = await asyncio.gather(
            register_user(db1, req),
            register_user(db2, req),
            return_exceptions=True,
        )
    successes = [r for r in results if not isinstance(r, Exception)]
    errors = [r for r in results if isinstance(r, Exception)]
    assert len(successes) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], HTTPException)
    assert errors[0].status_code == 409


def test_ws_subprotocol_token_auth(tmp_path: Path) -> None:
    """P3 regression: WS authenticates via Sec-WebSocket-Protocol without query token."""
    db_path = tmp_path / "ws_subproto.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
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
    auth_rate_limiter.reset()
    app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(app) as client:
            r = client.post(
                "/api/auth/register",
                json={"username": "ws_sub_u", "nickname": "协议用户", "password": "password123"},
            )
            assert r.status_code == 201
            token = r.json()["access_token"]
            rm = client.post(
                "/api/rooms",
                json={"name": "协议测试桌", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
                headers={"Authorization": f"Bearer {token}"},
            )
            room_id = rm.json()["id"]

            with client.websocket_connect(
                f"/ws/rooms/{room_id}",
                subprotocols=["caribbean-poker", f"bearer.{token}"],
            ) as ws:
                snap = ws.receive_json()
                assert snap["type"] == "room_state"
                assert snap["payload"]["room_id"] == room_id
    finally:
        room_manager.shutdown_all()
        room_manager.session_factory = orig_factory
        db_module.engine = orig_engine
        db_module.AsyncSessionLocal = orig_session_local
        app.dependency_overrides.clear()
        auth_rate_limiter.reset()


async def test_player_can_switch_to_dealer_after_first_dealer_leaves(reg_session_factory) -> None:
    """After dealer leaves in WAITING, a seated player can switch directly to dealer without leaving first."""
    async with reg_session_factory() as db:
        room = Room(name="换位抢庄测试桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)
        room_id = room.id

        u1, _ = await register_user(
            db, RegisterRequest(username="sw_d1", nickname="一庄", password="password123")
        )
        u2, _ = await register_user(
            db, RegisterRequest(username="sw_p1", nickname="二庄", password="password123")
        )

    broadcaster = InMemoryBroadcaster()
    ws1, ws2 = _RecordingWebSocket(), _RecordingWebSocket()
    await broadcaster.connect(room_id, u1.id, ws1)  # type: ignore[arg-type]
    await broadcaster.connect(room_id, u2.id, ws2)  # type: ignore[arg-type]

    table = TableEngine(
        room_id=room_id,
        room_name="换位抢庄测试桌",
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=reg_session_factory,
        auto_start_delay=0,
    )
    try:
        await table.handle_sit_dealer(u1.id)
        await table.handle_sit_player(u2.id, 1)
        assert table.dealer is not None and table.dealer.user_id == u1.id
        assert table.players[1] is not None and table.players[1].user_id == u2.id

        # First dealer leaves in WAITING
        await table.handle_leave_seat(u1.id)
        assert table.dealer is None

        # Seated player u2 switches directly to dealer
        await table.handle_sit_dealer(u2.id)
        assert table.dealer is not None and table.dealer.user_id == u2.id
        assert table.players[1] is None
    finally:
        table._cancel_all_timers()


async def test_betting_timeout_no_bets_executes_dealer_leave_after_round(reg_session_factory) -> None:
    """If dealer requests leave during BETTING and round aborts with no bets, dealer must actually stand down."""
    async with reg_session_factory() as db:
        room = Room(name="流局下庄测试桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)
        room_id = room.id

        u1, _ = await register_user(
            db, RegisterRequest(username="nl_d1", nickname="流局庄", password="password123")
        )
        u2, _ = await register_user(
            db, RegisterRequest(username="nl_p1", nickname="接任庄", password="password123")
        )

    broadcaster = InMemoryBroadcaster()
    ws1, ws2 = _RecordingWebSocket(), _RecordingWebSocket()
    await broadcaster.connect(room_id, u1.id, ws1)  # type: ignore[arg-type]
    await broadcaster.connect(room_id, u2.id, ws2)  # type: ignore[arg-type]

    table = TableEngine(
        room_id=room_id,
        room_name="流局下庄测试桌",
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=reg_session_factory,
        betting_timeout=0,
        auto_start_delay=0,
    )
    try:
        await table.handle_sit_dealer(u1.id)
        await table.handle_sit_player(u2.id, 1)
        await table.handle_start_round(u1.id)
        assert table.phase == "BETTING"

        # Dealer requests leave during BETTING
        await table.handle_leave_seat(u1.id)
        assert table.dealer is not None and table.dealer.leave_after_round is True

        # Betting times out with no bets -> returns to WAITING AND dealer stands down
        await table._on_betting_timeout()
        assert table.phase == "WAITING"
        assert table.dealer is None

        # u2 can now immediately take dealer seat
        await table.handle_sit_dealer(u2.id)
        assert table.dealer is not None and table.dealer.user_id == u2.id
        assert table.players[1] is None
    finally:
        table._cancel_all_timers()


def test_betting_timeout_minimum_5_seconds_validation() -> None:
    """Betting timeout must be >= 5 seconds across global settings and room schemas."""
    from app.schemas.admin import AdminRoomCreateRequest, AdminRoomUpdateRequest
    from app.schemas.room import RoomCreateRequest

    with pytest.raises(ValidationError):
        Settings(BETTING_TIMEOUT_SECONDS=4)
    assert Settings(BETTING_TIMEOUT_SECONDS=5).BETTING_TIMEOUT_SECONDS == 5

    with pytest.raises(ValidationError):
        RoomCreateRequest(name="低限时桌", min_ante=10, max_ante=100, dealer_min_chips=2000, betting_timeout_seconds=4)
    assert (
        RoomCreateRequest(
            name="快节奏桌", min_ante=10, max_ante=100, dealer_min_chips=2000, betting_timeout_seconds=5
        ).betting_timeout_seconds
        == 5
    )

    with pytest.raises(ValidationError):
        AdminRoomCreateRequest(name="后台低限时", min_ante=10, max_ante=100, dealer_min_chips=2000, betting_timeout_seconds=3)
    with pytest.raises(ValidationError):
        AdminRoomUpdateRequest(betting_timeout_seconds=4)
    assert AdminRoomUpdateRequest(betting_timeout_seconds=5).betting_timeout_seconds == 5


async def test_idle_player_room_auto_dissolves_after_10_minutes(reg_session_factory) -> None:
    """
    Player-created rooms (created_by IS NOT NULL) empty for >= 600s auto-dissolve (status='closed'),
    both when loaded in memory and when never loaded in memory.
    Rooms with active users or < 600s idle stay active; system rooms (created_by IS NULL) stay active.
    """
    from datetime import datetime, timedelta, timezone
    import time as time_mod

    now_dt = datetime.now(timezone.utc)
    now_ts = time_mod.time()

    async with reg_session_factory() as db:
        owner, _ = await register_user(
            db, RegisterRequest(username="idle_owner", nickname="房主", password="password123")
        )
        sys_room = Room(
            name="系统常驻桌",
            min_ante=10,
            max_ante=100,
            dealer_min_chips=2000,
            created_by=None,
            created_at=now_dt - timedelta(minutes=30),
        )
        mem_idle_room = Room(
            name="内存空置10分钟桌",
            min_ante=10,
            max_ante=100,
            dealer_min_chips=2000,
            created_by=owner.id,
            created_at=now_dt - timedelta(minutes=15),
        )
        db_unloaded_idle_room = Room(
            name="未加载空置10分钟桌",
            min_ante=10,
            max_ante=100,
            dealer_min_chips=2000,
            created_by=owner.id,
            created_at=now_dt - timedelta(minutes=11),
        )
        fresh_room = Room(
            name="新建5分钟桌",
            min_ante=10,
            max_ante=100,
            dealer_min_chips=2000,
            created_by=owner.id,
            created_at=now_dt - timedelta(minutes=5),
        )
        db.add_all([sys_room, mem_idle_room, db_unloaded_idle_room, fresh_room])
        await db.commit()
        for rm in (sys_room, mem_idle_room, db_unloaded_idle_room, fresh_room):
            await db.refresh(rm)

    mgr = RoomManager(broadcaster=InMemoryBroadcaster(), session_factory=reg_session_factory)
    t_sys = await mgr.get_or_create_table(sys_room)
    t_mem = await mgr.get_or_create_table(mem_idle_room)
    t_fresh = await mgr.get_or_create_table(fresh_room)

    # Simulate last_active_ts timestamps
    t_sys.last_active_ts = now_ts - 650
    t_mem.last_active_ts = now_ts - 605
    t_fresh.last_active_ts = now_ts - 300

    removed = await mgr.cleanup_idle_tables(max_idle_seconds=600, now=now_ts)
    assert removed == 3  # t_sys evicted + t_mem dissolved + db_unloaded_idle_room dissolved
    assert mgr.get_table(sys_room.id) is None
    assert mgr.get_table(mem_idle_room.id) is None
    assert mgr.get_table(fresh_room.id) is not None

    async with reg_session_factory() as db:
        assert (await db.get(Room, sys_room.id)).status == "active"  # type: ignore[union-attr]
        assert (await db.get(Room, mem_idle_room.id)).status == "closed"  # type: ignore[union-attr]
        assert (await db.get(Room, db_unloaded_idle_room.id)).status == "closed"  # type: ignore[union-attr]
        assert (await db.get(Room, fresh_room.id)).status == "active"  # type: ignore[union-attr]


async def test_cross_room_transfer_seat_atomic_and_safety_guards(reg_session_factory) -> None:
    """
    Cross-room seat transfer:
    - Normal sit in room 2 returns structured ALREADY_SEATED_OTHER_ROOM with can_force_leave
    - Failed target validation (occupied seat) keeps original seat untouched (atomic rollback)
    - Valid transfer_seat atomically leaves room 1 and sits in room 2
    - Active round in room 2 sets can_force_leave=False and blocks transfer_seat
    - Simultaneous opposite transfers (A: 1->2, B: 2->1) complete without deadlock
    """
    async with reg_session_factory() as db:
        r1 = Room(name="房间一", min_ante=10, max_ante=100, dealer_min_chips=2000)
        r2 = Room(name="房间二", min_ante=10, max_ante=100, dealer_min_chips=2000)
        db.add_all([r1, r2])
        await db.commit()
        await db.refresh(r1)
        await db.refresh(r2)

        ua, _ = await register_user(db, RegisterRequest(username="tr_ua", nickname="玩家A", password="password123"))
        ub, _ = await register_user(db, RegisterRequest(username="tr_ub", nickname="玩家B", password="password123"))
        uc, _ = await register_user(db, RegisterRequest(username="tr_uc", nickname="玩家C", password="password123"))

    broadcaster = InMemoryBroadcaster()
    ws_a1, ws_a2 = _RecordingWebSocket(), _RecordingWebSocket()
    ws_b2 = _RecordingWebSocket()
    await broadcaster.connect(r1.id, ua.id, ws_a1)  # type: ignore[arg-type]
    await broadcaster.connect(r2.id, ua.id, ws_a2)  # type: ignore[arg-type]
    await broadcaster.connect(r2.id, ub.id, ws_b2)  # type: ignore[arg-type]

    mgr = RoomManager(broadcaster=broadcaster, session_factory=reg_session_factory)
    t1 = await mgr.get_or_create_table(r1)
    t2 = await mgr.get_or_create_table(r2)
    t1.auto_start_delay = 0
    t2.auto_start_delay = 0

    try:
        # A sits in room 1 seat 1; B sits in room 2 seat 1
        await t1.handle_sit_player(ua.id, 1)
        await t2.handle_sit_player(ub.id, 1)

        # A tries normal sit in room 2 seat 2 -> structured error with can_force_leave=True
        ws_a2.messages.clear()
        await t2.handle_sit_player(ua.id, 2)
        err_msgs = [m for m in ws_a2.messages if m.get("type") == "error"]
        assert len(err_msgs) == 1
        payload = err_msgs[0]["payload"]
        assert payload["code"] == "ALREADY_SEATED_OTHER_ROOM"
        assert payload["other_room_id"] == r1.id
        assert payload["other_room_name"] == "房间一"
        assert payload["can_force_leave"] is True
        assert payload["target_action"] == "sit_player"
        assert payload["target_seat_no"] == 2

        # Target seat 1 in room 2 is occupied by B -> transfer fails with zero side effects on room 1!
        ok_fail = await mgr.transfer_seat(ua.id, t2, target_action="sit_player", target_seat_no=1)
        assert ok_fail is False
        assert t1.players[1] is not None and t1.players[1].user_id == ua.id
        assert t2.players[1] is not None and t2.players[1].user_id == ub.id

        # Concurrent opposite transfers: A (r1 -> r2 seat 2) and B (r2 -> r1 seat 2) -> deadlock-free!
        res_a, res_b = await asyncio.gather(
            mgr.transfer_seat(ua.id, t2, target_action="sit_player", target_seat_no=2),
            mgr.transfer_seat(ub.id, t1, target_action="sit_player", target_seat_no=2),
        )
        assert res_a is True and res_b is True
        assert t1.players[1] is None
        assert t1.players[2] is not None and t1.players[2].user_id == ub.id
        assert t2.players[1] is None
        assert t2.players[2] is not None and t2.players[2].user_id == ua.id

        # Start round in room 2 with C as dealer and A placing ante -> A cannot transfer out mid-round!
        await t2.handle_sit_dealer(uc.id)
        await t2.handle_start_round(uc.id)
        await t2.handle_place_ante(ua.id, 20)
        assert t2.phase == "ACTION"

        ws_a1.messages.clear()
        await t1.handle_sit_player(ua.id, 3)
        err_active = [m for m in ws_a1.messages if m.get("type") == "error"]
        assert err_active[-1]["payload"]["code"] == "ALREADY_SEATED_OTHER_ROOM"
        assert err_active[-1]["payload"]["can_force_leave"] is False

        ok_blocked = await mgr.transfer_seat(ua.id, t1, target_action="sit_player", target_seat_no=3)
        assert ok_blocked is False
        assert t2.players[2] is not None and t2.players[2].user_id == ua.id
        assert t1.players[3] is None
    finally:
        t1._cancel_all_timers()
        t2._cancel_all_timers()


async def test_deal_order_players_1_to_6_then_dealer(
    reg_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deck deals 5 consecutive cards clockwise to players (seat 1..6), then 5 cards to dealer last."""
    import app.game.table_engine as te_mod
    from app.game.engine.cards import Deck

    fixed_cards = [
        # Seat 1 (5 cards)
        "2S", "3S", "4S", "5S", "6S",
        # Seat 3 (5 cards)
        "7H", "8H", "9H", "TH", "JH",
        # Dealer last (5 cards)
        "AC", "KC", "QC", "JC", "TC",
    ]
    monkeypatch.setattr(te_mod, "Deck", lambda: Deck(list(fixed_cards)))

    async with reg_session_factory() as db:
        room = Room(name="发牌顺序测试桌", min_ante=10, max_ante=100, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)

        ud, _ = await register_user(db, RegisterRequest(username="do_d", nickname="庄", password="password123"))
        u1, _ = await register_user(db, RegisterRequest(username="do_p1", nickname="闲1", password="password123"))
        u3, _ = await register_user(db, RegisterRequest(username="do_p3", nickname="闲3", password="password123"))

    table = TableEngine(
        room_id=room.id,
        room_name=room.name,
        min_ante=10,
        max_ante=100,
        dealer_min_chips=2000,
        broadcaster=InMemoryBroadcaster(),
        session_factory=reg_session_factory,
        auto_start_delay=0,
    )
    try:
        await table.handle_sit_dealer(ud.id)
        await table.handle_sit_player(u1.id, 1)
        await table.handle_sit_player(u3.id, 3)
        await table.handle_start_round(ud.id)
        await table.handle_place_ante(u1.id, 10)
        await table.handle_place_ante(u3.id, 10)

        assert table.phase == "ACTION"
        assert table.players[1] is not None and table.players[1].cards == fixed_cards[0:5]
        assert table.players[3] is not None and table.players[3].cards == fixed_cards[5:10]
        assert table.dealer is not None and table.dealer.cards == fixed_cards[10:15]
    finally:
        table._cancel_all_timers()




