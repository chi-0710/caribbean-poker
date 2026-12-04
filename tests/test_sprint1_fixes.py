import asyncio
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.game.table_engine as te_mod
from app.database import Base
from app.game.broadcaster import InMemoryBroadcaster
from app.game.engine.cards import Deck
from app.game.table_engine import TableEngine
from app.models.game import ChipLog
from app.models.room import Room
from app.models.user import User
from app.schemas.auth import RegisterRequest
from app.services.auth_service import register_user


class _RecordingWebSocket:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    async def send_json(self, data: dict) -> None:
        self.messages.append(data)


@pytest.fixture
async def sprint1_session_factory(tmp_path: Path):
    db_path = tmp_path / "sprint1_poker.db"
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


async def test_disconnect_in_waiting_cancels_ready_and_auto_start_preserves_grace_seat(
    sprint1_session_factory,
) -> None:
    """
    Sprint 1 #2: Disconnecting during WAITING immediately un-readies the human seat and cancels
    the queued auto-start countdown while preserving the seat during the disconnect grace window.
    """
    async with sprint1_session_factory() as db:
        room = Room(name="断线防拉局测试桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)
        room_id = room.id

        dealer_u, _ = await register_user(
            db, RegisterRequest(username="s1_dc_d", nickname="庄家甲", password="password123")
        )
        player_u, _ = await register_user(
            db, RegisterRequest(username="s1_dc_p", nickname="闲家乙", password="password123")
        )

    broadcaster = InMemoryBroadcaster()
    ws_d = _RecordingWebSocket()
    ws_p = _RecordingWebSocket()
    await broadcaster.connect(room_id, dealer_u.id, ws_d)  # type: ignore[arg-type]
    await broadcaster.connect(room_id, player_u.id, ws_p)  # type: ignore[arg-type]

    table = TableEngine(
        room_id=room_id,
        room_name="断线防拉局测试桌",
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=sprint1_session_factory,
        auto_start_delay=0.25,  # type: ignore[arg-type]
        disconnect_grace_seconds=0.8,  # type: ignore[arg-type]
    )

    try:
        await table.handle_sit_dealer(dealer_u.id)
        await table.handle_sit_player(player_u.id, 1)
        assert table.phase == "WAITING"
        assert table.deadline_ts is not None  # auto-start countdown armed

        # Player disconnects while countdown is ticking
        await broadcaster.disconnect(room_id, player_u.id, ws_p)  # type: ignore[arg-type]
        await table.handle_user_disconnected(player_u.id)

        assert table.players[1] is not None  # seat preserved during grace window
        assert table.players[1].is_ready is False
        assert table.players[1].online is False
        assert table.deadline_ts is None  # auto-start countdown cancelled
        assert table._can_start_round() is False

        # Wait past auto_start_delay: must NOT pull disconnected player into BETTING
        await asyncio.sleep(0.32)
        assert table.phase == "WAITING"

        # Dealer manually clicking start_round must also be rejected while player is offline
        ws_d.messages.clear()
        await table.handle_start_round(dealer_u.id)
        assert table.phase == "WAITING"
        assert any(
            m.get("type") == "error" and m["payload"]["code"] == "CANNOT_START"
            for m in ws_d.messages
        )

        # Player reconnects within grace window -> seat kept, online restored, stays unready until clicked
        ws_p2 = _RecordingWebSocket()
        await broadcaster.connect(room_id, player_u.id, ws_p2)  # type: ignore[arg-type]
        await table.handle_user_connected(player_u.id)
        assert table.players[1] is not None
        assert table.players[1].online is True
        assert table.players[1].is_ready is False

        # Player clicks ready -> auto-start arms again; now dealer disconnects -> cancels countdown too
        await table.handle_toggle_ready(player_u.id)
        assert table.players[1].is_ready is True
        assert table.deadline_ts is not None

        await broadcaster.disconnect(room_id, dealer_u.id, ws_d)  # type: ignore[arg-type]
        await table.handle_user_disconnected(dealer_u.id)
        assert table.dealer is not None
        assert table.dealer.is_ready is False
        assert table.dealer.online is False
        assert table.deadline_ts is None
        assert table._can_start_round() is False
    finally:
        table._cancel_all_timers()


async def test_disconnect_mid_round_unready_after_showdown_blocks_next_round(
    sprint1_session_factory,
) -> None:
    """
    Sprint 1 #2: A human player who disconnects mid-round is automatically un-readied when
    SHOWDOWN resets to WAITING, preventing both pulling the offline human and starting a pure-AI round.
    """
    async with sprint1_session_factory() as db:
        room = Room(name="局中断线测试桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)
        room_id = room.id

        human_u, _ = await register_user(
            db, RegisterRequest(username="s1_mid_dc", nickname="局中断线闲家", password="password123")
        )

    broadcaster = InMemoryBroadcaster()
    ws_h = _RecordingWebSocket()
    await broadcaster.connect(room_id, human_u.id, ws_h)  # type: ignore[arg-type]

    table = TableEngine(
        room_id=room_id,
        room_name="局中断线测试桌",
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=sprint1_session_factory,
        betting_timeout=30,
        action_timeout=30,
        showdown_delay=0,
        auto_start_delay=0.15,  # type: ignore[arg-type]
        disconnect_grace_seconds=5,
        bot_delay_range=(0.01, 0.02),
    )

    try:
        await table.handle_sit_player(human_u.id, 1)
        await table.handle_add_bot_player(human_u.id, 2)
        await table.handle_summon_bot_dealer(human_u.id)

        # Wait for auto-start -> BETTING
        await asyncio.sleep(0.22)
        assert table.phase == "BETTING"
        await table.handle_place_ante(human_u.id, 10)
        # Wait for bot player to also place ante -> ACTION
        for _ in range(30):
            if table.phase == "ACTION":
                break
            await asyncio.sleep(0.02)
        assert table.phase == "ACTION"

        # Human disconnects mid-round
        await broadcaster.disconnect(room_id, human_u.id, ws_h)  # type: ignore[arg-type]
        await table.handle_user_disconnected(human_u.id)
        assert table.players[1] is not None and table.players[1].online is False

        # Trigger action timeout -> SHOWDOWN -> reset to WAITING
        await table._on_action_timeout()
        assert table.phase == "SHOWDOWN"

        async with table.lock:
            await table._reset_after_showdown_locked()

        assert table.phase == "WAITING"
        assert table.players[1] is not None
        assert table.players[1].is_ready is False
        assert table._can_start_round() is False
        assert table.deadline_ts is None

        # Wait past auto_start_delay: AI dealer + AI player must NOT start a pure-AI round
        await asyncio.sleep(0.22)
        assert table.phase == "WAITING"
        assert table.round_seq == 1
    finally:
        table._cancel_all_timers()


async def test_ai_dealer_deep_bankroll_no_cap_on_royal_flush_and_auto_topup(
    sprint1_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Sprint 1 #3: AI dealer gets a deep bankroll covering a full-ante Royal Flush (201x max_ante)
    when max_loss_per_round is None, and 6x max_loss_per_round when configured; after large payout
    it preserves round conservation in SHOWDOWN and tops up on reset.
    """
    async with sprint1_session_factory() as db:
        room_uncapped = Room(
            name="深底池无封顶桌",
            min_ante=10,
            max_ante=500,
            dealer_min_chips=2000,
            max_loss_per_round=None,
        )
        room_capped = Room(
            name="深底池单手封顶桌",
            min_ante=10,
            max_ante=500,
            dealer_min_chips=2000,
            max_loss_per_round=10000,
        )
        db.add_all([room_uncapped, room_capped])
        await db.commit()
        await db.refresh(room_uncapped)
        await db.refresh(room_capped)

        p_u, _ = await register_user(
            db, RegisterRequest(username="s1_rf_p", nickname="皇家顺玩家", password="password123")
        )

    # Deterministic deck: seat 1 gets Royal Flush, dealer gets qualified A-K high
    fixed_cards = [
        "AS", "KS", "QS", "JS", "TS",
        "AH", "KD", "8C", "5H", "2S",
    ]
    monkeypatch.setattr(te_mod, "Deck", lambda: Deck(list(fixed_cards)))

    broadcaster = InMemoryBroadcaster()
    table = TableEngine(
        room_id=room_uncapped.id,
        room_name=room_uncapped.name,
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        max_loss_per_round=None,
        broadcaster=broadcaster,
        session_factory=sprint1_session_factory,
        showdown_delay=0,
        auto_start_delay=0,
    )

    try:
        await table.handle_sit_player(p_u.id, 1)
        await table.handle_summon_bot_dealer(p_u.id)

        assert table.dealer is not None and table.dealer.is_bot is True
        # max(2000 * 10, 500 * 250) = 125000
        assert table.dealer.chips == 125000
        bot_dealer_uid = table.dealer.user_id

        async with table.lock:
            await table._enter_betting_locked()
        assert table.phase == "BETTING"

        await table.handle_place_ante(p_u.id, 500)
        assert table.phase == "ACTION"

        await table.handle_player_action(p_u.id, "call")
        assert table.phase == "SHOWDOWN"
        assert table.last_settlement is not None

        s = table.last_settlement
        # Full 201x Ante payout = 500 + 1000 * 100 = 100500, NOT capped!
        assert s["dealer_capped"] is False
        assert s["hand_capped"] is False
        assert s["bankroll_capped"] is False
        assert s["cap_reason"] is None
        assert s["dealer_chips_before"] == 125000
        assert s["collected_from_losers"] == 0
        assert s["dealer_payout_pool"] == 125000
        assert s["total_expected_profit"] == 100500
        assert s["total_paid_profit"] == 100500
        assert s["dealer_net_profit"] == -100500
        assert s["dealer_chips_after"] == 24500
        assert table.dealer.chips == 24500  # matches round settlement during SHOWDOWN

        p_res = s["players"][0]
        assert p_res["return_principal"] == 1500
        assert p_res["expected_profit"] == 100500
        assert p_res["actual_profit"] == 100500
        assert p_res["total_return"] == 102000
        assert p_res["net_profit"] == 100500
        assert s["dealer_net_profit"] + p_res["net_profit"] == 0

        # Reset after showdown: AI dealer drops below threshold (24500 < 102500) -> auto-topup to 125000
        async with table.lock:
            await table._reset_after_showdown_locked()

        assert table.dealer is not None
        assert table.dealer.chips == 125000
        # Historical settlement record stays conserved at 24500
        assert table.last_settlement["dealer_chips_after"] == 24500

        async with sprint1_session_factory() as db:
            bot_db = await db.get(User, bot_dealer_uid)
            assert bot_db is not None and bot_db.chips == 125000
            topup_logs = (
                await db.scalars(
                    select(ChipLog).where(
                        ChipLog.user_id == bot_dealer_uid,
                        ChipLog.biz_type == "BOT_TOPUP",
                    )
                )
            ).all()
            assert len(topup_logs) == 1
            assert topup_logs[0].change_amount == 100500
    finally:
        table._cancel_all_timers()

    # Also verify room WITH max_loss_per_round formula: max(dealer_min*5, max_loss*6, max_ante*50)
    table_capped = TableEngine(
        room_id=room_capped.id,
        room_name=room_capped.name,
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        max_loss_per_round=10000,
        broadcaster=broadcaster,
        session_factory=sprint1_session_factory,
        showdown_delay=0,
        auto_start_delay=0,
    )
    try:
        await table_capped.handle_sit_player(p_u.id, 1)
        await table_capped.handle_summon_bot_dealer(p_u.id)
        assert table_capped.dealer is not None
        # max(2000 * 5, 10000 * 6, 500 * 50) = 60000
        assert table_capped.dealer.chips == 60000
    finally:
        table_capped._cancel_all_timers()


async def test_formatted_settlement_payload_contains_all_sprint1_contract_fields(
    sprint1_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Sprint 1 #4: _format_settlement and WS round_settled payload expose complete round-level
    and player-level settlement breakdown fields (including dual-cap flags and return_principal).
    """
    async with sprint1_session_factory() as db:
        room = Room(
            name="结算明细契约测试桌",
            min_ante=100,
            max_ante=500,
            dealer_min_chips=1000,
            max_loss_per_round=1000,
        )
        db.add(room)
        await db.commit()
        await db.refresh(room)

        dealer_u, _ = await register_user(
            db, RegisterRequest(username="s1_ct_d", nickname="契约庄", password="password123")
        )
        p1_u, _ = await register_user(
            db, RegisterRequest(username="s1_ct_p1", nickname="输家1", password="password123")
        )
        p2_u, _ = await register_user(
            db, RegisterRequest(username="s1_ct_p2", nickname="赢家2", password="password123")
        )
        p3_u, _ = await register_user(
            db, RegisterRequest(username="s1_ct_p3", nickname="赢家3", password="password123")
        )
        # Dealer starts with 1500; seat 1 loses 300 -> pool = 1800; seats 2 & 3 capped at 1000 each -> total 2000 > 1800
        dealer_u.chips = 1500
        await db.commit()

    fixed_cards = [
        # Seat 1: A-Q high (loses to dealer A-K high)
        "AH", "QD", "7C", "4S", "3D",
        # Seat 2: Four of a Kind (expected profit 4100 -> hand capped to 1000)
        "9S", "9H", "9D", "9C", "4H",
        # Seat 3: Full House (expected profit 1500 -> hand capped to 1000)
        "JS", "JH", "JD", "6C", "6S",
        # Dealer: A-K high (qualified)
        "AS", "KD", "8C", "5H", "2S",
    ]
    monkeypatch.setattr(te_mod, "Deck", lambda: Deck(list(fixed_cards)))

    broadcaster = InMemoryBroadcaster()
    ws_p2 = _RecordingWebSocket()
    await broadcaster.connect(room.id, p2_u.id, ws_p2)  # type: ignore[arg-type]

    table = TableEngine(
        room_id=room.id,
        room_name=room.name,
        min_ante=100,
        max_ante=500,
        dealer_min_chips=1000,
        max_loss_per_round=1000,
        broadcaster=broadcaster,
        session_factory=sprint1_session_factory,
        showdown_delay=0,
        auto_start_delay=0,
    )

    try:
        await table.handle_sit_dealer(dealer_u.id)
        await table.handle_sit_player(p1_u.id, 1)
        await table.handle_sit_player(p2_u.id, 2)
        await table.handle_sit_player(p3_u.id, 3)

        await table.handle_start_round(dealer_u.id)
        await table.handle_place_ante(p1_u.id, 100)
        await table.handle_place_ante(p2_u.id, 100)
        await table.handle_place_ante(p3_u.id, 100)

        await table.handle_player_action(p1_u.id, "call")
        await table.handle_player_action(p2_u.id, "call")
        await table.handle_player_action(p3_u.id, "call")

        assert table.phase == "SHOWDOWN"
        settled_events = [m for m in ws_p2.messages if m.get("type") == "round_settled"]
        assert len(settled_events) == 1
        payload = settled_events[0]["payload"]
        assert payload == table.last_settlement

        # Round-level new + legacy fields
        assert payload["dealer_chips_before"] == 1500
        assert payload["collected_from_losers"] == 300
        assert payload["dealer_payout_pool"] == 1800
        assert payload["total_expected_profit"] == 5600
        assert payload["total_paid_profit"] == 1800
        assert payload["dealer_capped"] is True
        assert payload["cap_reason"] == "bankroll"
        assert payload["hand_capped"] is True
        assert payload["bankroll_capped"] is True
        assert payload["dealer_net_profit"] == -1500
        assert payload["dealer_chips_after"] == 0

        # Player-level return_principal + existing fields
        by_seat = {p["seat_no"]: p for p in payload["players"]}
        assert by_seat[1]["return_principal"] == 0
        assert by_seat[1]["net_profit"] == -300
        assert by_seat[2]["return_principal"] == 300
        assert by_seat[2]["actual_profit"] == 900
        assert by_seat[2]["total_return"] == 1200
        assert by_seat[3]["return_principal"] == 300
        assert by_seat[3]["actual_profit"] == 900
        assert by_seat[3]["total_return"] == 1200
    finally:
        table._cancel_all_timers()


async def test_broke_player_cannot_sit_ready_or_trigger_pure_ai_loop(
    sprint1_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Sprint 1 #5:
    - Human player with chips < 3x min_ante is rejected on sit_player with clear message.
    - Human player who drops below 3x min_ante after showdown is automatically un-readied with notice,
      cannot toggle_ready back on, and does NOT trigger fake auto-start or pure-AI infinite loop.
    """
    async with sprint1_session_factory() as db:
        room = Room(name="破产防假开局桌", min_ante=50, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)

        poor_u, _ = await register_user(
            db, RegisterRequest(username="s1_poor", nickname="余额不足玩家", password="password123")
        )
        edge_u, _ = await register_user(
            db, RegisterRequest(username="s1_edge", nickname="刚好入座玩家", password="password123")
        )
        poor_u.chips = 140  # < 50 * 3 = 150
        edge_u.chips = 150  # == 50 * 3 = 150
        await db.commit()

    # Deterministic deck: seat 1 (human) gets weak high card, seat 2 (bot) gets weak high card, dealer gets Pair of Aces
    fixed_cards = [
        "9H", "7D", "4C", "3S", "2D",
        "8H", "6D", "5C", "3H", "2S",
        "AS", "AD", "KC", "QH", "JS",
    ]
    monkeypatch.setattr(te_mod, "Deck", lambda: Deck(list(fixed_cards)))

    broadcaster = InMemoryBroadcaster()
    ws_poor = _RecordingWebSocket()
    ws_edge = _RecordingWebSocket()
    await broadcaster.connect(room.id, poor_u.id, ws_poor)  # type: ignore[arg-type]
    await broadcaster.connect(room.id, edge_u.id, ws_edge)  # type: ignore[arg-type]

    table = TableEngine(
        room_id=room.id,
        room_name=room.name,
        min_ante=50,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=sprint1_session_factory,
        showdown_delay=0,
        auto_start_delay=0.15,  # type: ignore[arg-type]
        bot_delay_range=(0.01, 0.02),
    )

    try:
        # 1) Player with 140 (< 150) cannot sit down
        await table.handle_sit_player(poor_u.id, 1)
        assert table.players[1] is None
        sit_errs = [m for m in ws_poor.messages if m.get("type") == "error"]
        assert len(sit_errs) == 1
        assert sit_errs[0]["payload"]["code"] == "INSUFFICIENT_PLAYER_CHIPS"
        assert "150" in sit_errs[0]["payload"]["message"]
        assert "2×" in sit_errs[0]["payload"]["message"]
        assert "3×" in sit_errs[0]["payload"]["message"]

        # 2) Player with exactly 150 sits at seat 1, adds AI player + AI dealer, plays 1 round and goes broke
        await table.handle_sit_player(edge_u.id, 1)
        assert table.players[1] is not None
        await table.handle_add_bot_player(edge_u.id, 2)
        await table.handle_summon_bot_dealer(edge_u.id)

        # Wait for auto-start -> BETTING
        await asyncio.sleep(0.22)
        assert table.phase == "BETTING"
        await table.handle_place_ante(edge_u.id, 50)
        for _ in range(30):
            if table.phase == "ACTION":
                break
            await asyncio.sleep(0.02)
        assert table.phase == "ACTION"

        # Human calls (100 more) and loses all 150 -> chips becomes 0
        await table.handle_player_action(edge_u.id, "call")
        for _ in range(30):
            if table.phase == "SHOWDOWN":
                break
            await asyncio.sleep(0.02)
        assert table.phase == "SHOWDOWN"
        assert table.players[1].chips == 0

        # 3) Reset after showdown -> WAITING: human auto-unreadied with clear notice, NO pure-AI loop!
        async with table.lock:
            await table._reset_after_showdown_locked()

        assert table.phase == "WAITING"
        assert table.players[1] is not None
        assert table.players[1].is_ready is False
        assert "150" in table.notice
        assert "3×" in table.notice
        assert table._can_start_round() is False
        assert table.deadline_ts is None

        # Wait past auto_start_delay: must stay WAITING at round_seq == 1 (no pure-AI round!)
        await asyncio.sleep(0.22)
        assert table.phase == "WAITING"
        assert table.round_seq == 1

        # 4) Broke human attempting to toggle_ready back to True is rejected
        ws_edge.messages.clear()
        await table.handle_toggle_ready(edge_u.id)
        assert table.players[1].is_ready is False
        assert any(
            m.get("type") == "error" and m["payload"]["code"] == "INSUFFICIENT_PLAYER_CHIPS"
            for m in ws_edge.messages
        )
    finally:
        table._cancel_all_timers()
