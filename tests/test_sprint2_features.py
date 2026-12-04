import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.api.auth as auth_api_mod
import app.game.table_engine as te_mod
import main as main_mod
from app.database import Base, get_db
from app.game.broadcaster import InMemoryBroadcaster
from app.game.engine.cards import Deck
from app.game.room_manager import RoomManager
from app.game.table_engine import TableEngine
from app.models.game import ChipLog
from app.models.room import Room
from app.models.user import User
from app.schemas.auth import RegisterRequest
from app.services.auth_service import register_user
from app.services.ledger_service import (
    ReliefNotEligibleError,
    claim_bankruptcy_relief,
    get_relief_status,
)


class _RecordingWebSocket:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    async def send_json(self, data: dict) -> None:
        self.messages.append(data)


@pytest.fixture
async def sprint2_session_factory(tmp_path: Path):
    db_path = tmp_path / "sprint2_poker.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        echo=False,
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=eng, expire_on_commit=False)
    yield factory
    await eng.dispose()


async def test_bankruptcy_relief_daily_limit_and_next_day_reset(
    sprint2_session_factory,
) -> None:
    """
    Feature #1: Bankruptcy relief checks chips < threshold, enforces daily cap (default 3/day),
    records immutable ChipLog(biz_type='RELIEF_GRANT'), and resets on the next calendar day (UTC+8).
    """
    day1 = datetime(2026, 12, 4, 10, 0, 0, tzinfo=timezone.utc)  # 2026-12-04 18:00 UTC+8
    day2 = day1 + timedelta(hours=7)  # 2026-12-05 01:00 UTC+8 (next day in UTC+8)

    async with sprint2_session_factory() as db:
        user, _ = await register_user(
            db, RegisterRequest(username="s2_rel_1", nickname="低保测试员", password="password123")
        )
        # Sufficient chips (10,000 >= 500) -> not eligible
        status0 = await get_relief_status(db, user.id, now=day1)
        assert status0["eligible"] is False
        assert status0["remaining_today"] == 3
        with pytest.raises(ReliefNotEligibleError) as exc_info:
            await claim_bankruptcy_relief(db, user.id, now=day1)
        assert exc_info.value.code == "RELIEF_CHIPS_SUFFICIENT"

        # Claim 3 times on day 1 whenever chips drop below 500
        for expected_count in (1, 2, 3):
            u_row = await db.get(User, user.id)
            assert u_row is not None
            u_row.chips = 100
            await db.commit()

            st = await get_relief_status(db, user.id, now=day1)
            assert st["eligible"] is True
            assert st["remaining_today"] == 4 - expected_count

            res = await claim_bankruptcy_relief(db, user.id, now=day1)
            assert res["granted_amount"] == 2000
            assert res["chips"] == 2100
            assert res["claimed_today"] == expected_count
            assert res["remaining_today"] == 3 - expected_count

        # 4th attempt on same day -> rejected
        u_row = await db.get(User, user.id)
        assert u_row is not None
        u_row.chips = 0
        await db.commit()

        st_exhausted = await get_relief_status(db, user.id, now=day1)
        assert st_exhausted["eligible"] is False
        assert st_exhausted["remaining_today"] == 0
        with pytest.raises(ReliefNotEligibleError) as exc_limit:
            await claim_bankruptcy_relief(db, user.id, now=day1)
        assert exc_limit.value.code == "RELIEF_DAILY_LIMIT_REACHED"

        # Next calendar day (UTC+8) -> daily quota resets and claim succeeds again
        st_day2 = await get_relief_status(db, user.id, now=day2)
        assert st_day2["eligible"] is True
        assert st_day2["claimed_today"] == 0
        assert st_day2["remaining_today"] == 3

        res_day2 = await claim_bankruptcy_relief(db, user.id, now=day2)
        assert res_day2["chips"] == 2000
        assert res_day2["claimed_today"] == 1

        logs = (
            await db.scalars(
                select(ChipLog)
                .where(ChipLog.user_id == user.id, ChipLog.biz_type == "RELIEF_GRANT")
                .order_by(ChipLog.id.asc())
            )
        ).all()
        assert len(logs) == 4
        assert all(log.change_amount == 2000 for log in logs)


async def test_relief_api_blocks_active_round_and_syncs_waiting_seat(
    sprint2_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Feature #1 API + table coordination:
    - Blocks relief claim (409) when player is actively participating in an unsettled round.
    - When seated in WAITING with low chips, claiming relief updates DB, syncs in-memory seat chips,
      broadcasts room_state, and allows the player to ready up again immediately.
    """
    broadcaster = InMemoryBroadcaster()
    rm = RoomManager(broadcaster=broadcaster, session_factory=sprint2_session_factory)
    monkeypatch.setattr(auth_api_mod, "room_manager", rm)

    async def _override_get_db():
        async with sprint2_session_factory() as db:
            yield db

    main_mod.app.dependency_overrides[get_db] = _override_get_db

    try:
        async with sprint2_session_factory() as db:
            room = Room(name="救济金联调桌", min_ante=100, max_ante=500, dealer_min_chips=2000)
            db.add(room)
            await db.commit()
            await db.refresh(room)

            dealer_u, _ = await register_user(
                db, RegisterRequest(username="s2_api_d", nickname="测试庄", password="password123")
            )
            player_u, player_token = await register_user(
                db, RegisterRequest(username="s2_api_p", nickname="测试闲", password="password123")
            )
            player_u.chips = 400  # enough for 100 ante (3x=300), but < 500 threshold
            await db.commit()

        table = await rm.get_or_create_table(room)
        table.auto_start_delay = 0
        table.showdown_delay = 0
        ws_p = _RecordingWebSocket()
        await broadcaster.connect(room.id, player_u.id, ws_p)  # type: ignore[arg-type]

        await table.handle_sit_dealer(dealer_u.id)
        await table.handle_sit_player(player_u.id, 1)
        await table.handle_start_round(dealer_u.id)
        await table.handle_place_ante(player_u.id, 100)  # chips -> 300, phase -> ACTION
        assert table.phase == "ACTION"

        headers = {"Authorization": f"Bearer {player_token}"}
        async with AsyncClient(
            transport=ASGITransport(app=main_mod.app), base_url="http://test"
        ) as client:
            # Active round: status reports in_active_round=True & eligible=False, claim returns 409
            r_status = await client.get("/api/auth/relief/status", headers=headers)
            assert r_status.status_code == 200
            assert r_status.json()["in_active_round"] is True
            assert r_status.json()["eligible"] is False

            r_claim_mid = await client.post("/api/auth/relief/claim", headers=headers)
            assert r_claim_mid.status_code == 409

            # Fold and reset to WAITING with chips=300 (< 500)
            await table.handle_player_action(player_u.id, "fold")
            async with table.lock:
                await table._reset_after_showdown_locked()
            assert table.phase == "WAITING"
            assert table.players[1] is not None and table.players[1].chips == 300

            ws_p.messages.clear()
            r_claim = await client.post("/api/auth/relief/claim", headers=headers)
            assert r_claim.status_code == 200
            data = r_claim.json()
            assert data["granted_amount"] == 2000
            assert data["chips"] == 2300
            assert data["claimed_today"] == 1
            assert data["remaining_today"] == 2

            # In-memory seat chips updated and room_state broadcast pushed
            assert table.players[1].chips == 2300
            assert any(
                m.get("type") == "room_state" and m["payload"]["players"][0]["chips"] == 2300
                for m in ws_p.messages
            )
    finally:
        main_mod.app.dependency_overrides.pop(get_db, None)
        rm.shutdown_all()


async def test_human_priority_bumps_ai_dealer_and_ai_player(
    sprint2_session_factory,
) -> None:
    """
    Feature #5A:
    - Human can directly bump an AI dealer in WAITING (including switching from a player seat).
    - Human cannot bump an AI dealer mid-round.
    - Human can directly bump an AI player in WAITING or BETTING (before bot places ante),
      even when all 6 seats are occupied by bots; cannot bump a bot actively in ACTION.
    """
    async with sprint2_session_factory() as db:
        room = Room(name="真人优先顶替AI测试桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)

        u1, _ = await register_user(
            db, RegisterRequest(username="s2_bump_1", nickname="真人甲", password="password123")
        )
        u2, _ = await register_user(
            db, RegisterRequest(username="s2_bump_2", nickname="真人乙", password="password123")
        )

    broadcaster = InMemoryBroadcaster()
    ws1 = _RecordingWebSocket()
    ws2 = _RecordingWebSocket()
    await broadcaster.connect(room.id, u1.id, ws1)  # type: ignore[arg-type]
    await broadcaster.connect(room.id, u2.id, ws2)  # type: ignore[arg-type]

    table = TableEngine(
        room_id=room.id,
        room_name=room.name,
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=sprint2_session_factory,
        showdown_delay=0,
        auto_start_delay=0,
        afk_ready_timeout=0,
        bot_delay_range=(5.0, 6.0),  # slow bot so we can test BETTING bump before bot bets
    )

    try:
        # u1 summons AI dealer and fills seats 2..6 with AI players (seat 1 taken by u1)
        await table.handle_sit_player(u1.id, 1)
        await table.handle_summon_bot_dealer(u1.id)
        for seat_no in range(2, 7):
            await table.handle_add_bot_player(u1.id, seat_no)

        assert table.dealer is not None and table.dealer.is_bot is True
        assert all(table.players[s] is not None for s in range(1, 7))

        # u2 bumps AI player at seat 2 directly even though all 6 seats are full
        await table.handle_sit_player(u2.id, 2)
        assert table.players[2] is not None
        assert table.players[2].user_id == u2.id
        assert table.players[2].is_bot is False
        assert "顶替" in table.notice

        # u2 switches from seat 2 to bump AI dealer directly in WAITING
        await table.handle_sit_dealer(u2.id)
        assert table.dealer is not None
        assert table.dealer.user_id == u2.id
        assert table.dealer.is_bot is False
        assert table.players[2] is None
        assert "顶替" in table.notice

        # Replace dealer back with AI dealer, put AI back on seat 2, enter BETTING
        await table.handle_leave_seat(u2.id)
        await table.handle_summon_bot_dealer(u1.id)
        await table.handle_add_bot_player(u1.id, 2)
        # Keep only seat 1 (u1) and seat 2 (AI) to test clean BETTING transition
        for seat_no in range(3, 7):
            await table.handle_remove_bot_player(u1.id, seat_no)

        async with table.lock:
            await table._enter_betting_locked()
        assert table.phase == "BETTING"

        # u1 places ante; bot at seat 2 hasn't bet yet (bot delay is 5s)
        await table.handle_place_ante(u1.id, 10)
        assert table.phase == "BETTING"

        # u2 cannot bump AI dealer mid-round
        ws2.messages.clear()
        await table.handle_sit_dealer(u2.id)
        assert table.dealer is not None and table.dealer.is_bot is True
        assert any(m.get("type") == "error" and m["payload"]["code"] == "INVALID_PHASE" for m in ws2.messages)

        # u2 CAN bump un-betted AI player at seat 2 during BETTING -> triggers betting completion -> ACTION
        await table.handle_sit_player(u2.id, 2)
        assert table.players[2] is not None
        assert table.players[2].user_id == u2.id
        assert table.players[2].in_round is False  # sits out current round, joins next
        assert table.phase == "ACTION"  # u1 was the only remaining in-round player and already bet
    finally:
        table._cancel_all_timers()


async def test_afk_betting_timeout_action_timeout_and_waiting_ready_timeout(
    sprint2_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Feature #5B:
    1. Human timing out in BETTING without placing ante is automatically un-readied (AFK).
    2. Human timing out in ACTION (timeout_fold) is automatically un-readied after SHOWDOWN reset.
    3. Human staying ready in WAITING longer than afk_ready_timeout is automatically un-readied.
    """
    async with sprint2_session_factory() as db:
        room = Room(name="AFK自动取消准备桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)

        dealer_u, _ = await register_user(
            db, RegisterRequest(username="s2_afk_d", nickname="庄家AFK", password="password123")
        )
        p1_u, _ = await register_user(
            db, RegisterRequest(username="s2_afk_p1", nickname="挂机闲家1", password="password123")
        )

    fixed_cards = [
        "9H", "7D", "4C", "3S", "2D",
        "AS", "AD", "KC", "QH", "JS",
    ]
    monkeypatch.setattr(te_mod, "Deck", lambda: Deck(list(fixed_cards)))

    broadcaster = InMemoryBroadcaster()
    table = TableEngine(
        room_id=room.id,
        room_name=room.name,
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=sprint2_session_factory,
        betting_timeout=30,
        action_timeout=30,
        showdown_delay=0,
        auto_start_delay=0,
        afk_ready_timeout=0.25,
    )

    try:
        await table.handle_sit_dealer(dealer_u.id)
        await table.handle_sit_player(p1_u.id, 1)
        assert table.players[1] is not None and table.players[1].is_ready is True

        # 1) BETTING timeout without placing ante -> auto-unready
        await table.handle_start_round(dealer_u.id)
        assert table.phase == "BETTING"
        await table._on_betting_timeout()
        assert table.phase == "WAITING"
        assert table.players[1].is_ready is False
        assert "AFK" in table.notice

        # 2) Player toggles ready again, places ante, then times out in ACTION -> auto-unready after SHOWDOWN
        await table.handle_toggle_ready(p1_u.id)
        assert table.players[1].is_ready is True
        await table.handle_start_round(dealer_u.id)
        await table.handle_place_ante(p1_u.id, 10)
        assert table.phase == "ACTION"

        await table._on_action_timeout()
        assert table.phase == "SHOWDOWN"
        async with table.lock:
            await table._reset_after_showdown_locked()
        assert table.phase == "WAITING"
        assert table.players[1].is_ready is False
        assert "AFK" in table.notice

        # 3) Player toggles ready in WAITING and sits idle past afk_ready_timeout (0.25s) -> auto-unready
        await table.handle_toggle_ready(p1_u.id)
        assert table.players[1].is_ready is True
        await asyncio.sleep(0.35)
        assert table.phase == "WAITING"
        assert table.players[1].is_ready is False
        assert "AFK" in table.notice
    finally:
        table._cancel_all_timers()
