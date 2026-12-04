from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.api.auth as auth_api_mod
import app.api.rooms as rooms_api_mod
import main as main_mod
from app.database import Base, get_db
from app.game.broadcaster import InMemoryBroadcaster
from app.game.engine.bot_strategy import (
    BOT_PERSONAS,
    choose_bot_ante,
    decide_basic_strategy,
    get_bot_persona_for_seat,
)
from app.game.room_manager import RoomManager
from app.game.table_engine import TableEngine
from app.models.game import ChipLog, GameRound, RoundPlayer
from app.models.room import Room
from app.models.user import User
from app.schemas.auth import RegisterRequest
from app.services.auth_service import register_user


class _RecordingWebSocket:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.closed_codes: list[tuple[int, str]] = []

    async def send_json(self, data: dict) -> None:
        self.messages.append(data)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed_codes.append((code, reason))


@pytest.fixture
async def sprint3_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "sprint3_poker.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        echo=False,
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=eng, expire_on_commit=False)

    broadcaster = InMemoryBroadcaster()
    rm = RoomManager(broadcaster=broadcaster, session_factory=factory)
    monkeypatch.setattr(auth_api_mod, "room_manager", rm)
    monkeypatch.setattr(rooms_api_mod, "room_manager", rm)

    async def _override_get_db():
        async with factory() as db:
            yield db

    main_mod.app.dependency_overrides[get_db] = _override_get_db
    try:
        yield factory, broadcaster, rm
    finally:
        main_mod.app.dependency_overrides.pop(get_db, None)
        rm.shutdown_all()
        await eng.dispose()


async def test_career_stats_and_paginated_history_filters(sprint3_env) -> None:
    """
    Sprint 3 Feature #1:
    - GET /api/history/stats computes true full-career stats across all rounds (beyond recent 30),
      ranks best_hand_rank by poker hierarchy (not alphabetical), calculates exact streaks,
      and provides cumulative P&L trend with trend_baseline_profit.
    - GET /api/history/rounds/paged supports offset/limit/has_more + role/result filters.
    - GET /api/history/chips/paged supports offset/limit/has_more + biz_type filter.
    - Legacy /api/history/rounds and /api/history/chips remain compatible.
    """
    factory, _, _ = sprint3_env
    base_time = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)

    async with factory() as db:
        hero, hero_token = await register_user(
            db, RegisterRequest(username="s3_hist_hero", nickname="生涯大师", password="password123")
        )
        opponent, _ = await register_user(
            db, RegisterRequest(username="s3_hist_opp", nickname="对手甲", password="password123")
        )
        room = Room(name="战绩统计测试桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)

        # Seed 16 settled rounds in chronological order:
        # 12 as player + 4 as dealer; deliberate mix of win/lose/push/fold & hand ranks.
        # Chronological profit sequence:
        #  1: P win  +300  (三条)           streak +1
        #  2: P win  +500  (同花顺)         streak +2  <-- strongest hand
        #  3: P win  +150  (一对)           streak +3  <-- max_win_streak = 3
        #  4: P fold -50   (高牌)           streak -1
        #  5: P lose -150  (高牌)           streak -2
        #  6: P push   0   (两对)           streak  0
        #  7: D win  +200  (高牌)           streak +1
        #  8: D lose -400  (葫芦)           streak -1
        #  9: P win  +100  (两对)           streak +1
        # 10: P win  +100  (顺子)           streak +2
        # 11: D push   0   (一对)           streak  0
        # 12: P fold -20   (高牌)           streak -1
        # 13: P lose -60   (一对)           streak -2
        # 14: D win  +250  (同花)           streak +1
        # 15: P win  +80   (高牌)           streak +2
        # 16: P win  +120  (两对)           streak +3 (current_streak = 3)
        specs = [
            ("player", 300, "player_win", "call", "三条"),
            ("player", 500, "player_win", "call", "同花顺"),
            ("player", 150, "player_win", "call", "一对"),
            ("player", -50, "fold", "fold", "高牌"),
            ("player", -150, "dealer_win", "call", "高牌"),
            ("player", 0, "push", "call", "两对"),
            ("dealer", 200, "dealer_win", "call", "高牌"),
            ("dealer", -400, "player_win", "call", "葫芦"),
            ("player", 100, "player_win", "call", "两对"),
            ("player", 100, "player_win", "call", "顺子"),
            ("dealer", 0, "push", "call", "一对"),
            ("player", -20, "fold", "fold", "高牌"),
            ("player", -60, "dealer_win", "call", "一对"),
            ("dealer", 250, "dealer_win", "call", "同花"),
            ("player", 80, "player_win", "call", "高牌"),
            ("player", 120, "player_win", "call", "两对"),
        ]

        for idx, (role, profit, result_code, action, hand_rank) in enumerate(specs, start=1):
            t_start = base_time + timedelta(minutes=idx * 2)
            t_end = t_start + timedelta(seconds=45)
            if role == "player":
                gr = GameRound(
                    room_id=room.id,
                    dealer_user_id=opponent.id,
                    dealer_cards=["AS", "KH", "QD", "JC", "9S"],
                    dealer_hand_rank="高牌",
                    dealer_qualified=True,
                    dealer_capped=False,
                    dealer_net_profit=-profit,
                    status="settled",
                    started_at=t_start,
                    settled_at=t_end,
                )
                db.add(gr)
                await db.flush()
                rp = RoundPlayer(
                    round_id=gr.id,
                    user_id=hero.id,
                    seat_no=1,
                    cards=["AS", "KS", "QS", "JS", "9S"],
                    ante_amount=50,
                    bet_amount=0 if action == "fold" else 100,
                    action=action,
                    hand_rank=hand_rank,
                    expected_profit=profit,
                    actual_profit=profit,
                    net_profit=profit,
                    result_code=result_code,
                )
                db.add(rp)
            else:
                gr = GameRound(
                    room_id=room.id,
                    dealer_user_id=hero.id,
                    dealer_cards=["AH", "AD", "AC", "KH", "KD"],
                    dealer_hand_rank=hand_rank,
                    dealer_qualified=True,
                    dealer_capped=False,
                    dealer_net_profit=profit,
                    status="settled",
                    started_at=t_start,
                    settled_at=t_end,
                )
                db.add(gr)
                await db.flush()
                rp = RoundPlayer(
                    round_id=gr.id,
                    user_id=opponent.id,
                    seat_no=2,
                    cards=["2S", "4H", "7D", "9C", "JS"],
                    ante_amount=50,
                    bet_amount=100,
                    action="call",
                    hand_rank="高牌",
                    expected_profit=-profit,
                    actual_profit=-profit,
                    net_profit=-profit,
                    result_code=result_code,
                )
                db.add(rp)

        # Add extra chip logs (user already has 1 INIT log from register_user)
        for i in range(4):
            db.add(
                ChipLog(
                    user_id=hero.id,
                    change_amount=2000,
                    balance_after=10000 + (i + 1) * 2000,
                    biz_type="RELIEF_GRANT",
                    remark=f"低保 #{i + 1}",
                )
            )
        for i in range(3):
            db.add(
                ChipLog(
                    user_id=hero.id,
                    change_amount=-50,
                    balance_after=17950 - i * 50,
                    biz_type="BET",
                    remark=f"下注 #{i + 1}",
                )
            )
        await db.commit()

    headers = {"Authorization": f"Bearer {hero_token}"}
    expected_total_profit = sum(s[1] for s in specs)
    expected_baseline_first6 = sum(s[1] for s in specs[:6])

    async with AsyncClient(
        transport=ASGITransport(app=main_mod.app), base_url="http://test"
    ) as client:
        # 1. Career stats with trend_limit=10 (6 earlier rounds folded into baseline)
        r_stats = await client.get("/api/history/stats?trend_limit=10", headers=headers)
        assert r_stats.status_code == 200
        st = r_stats.json()
        assert st["total_rounds"] == 16
        assert st["rounds_as_dealer"] == 4
        assert st["rounds_as_player"] == 12
        assert st["wins"] == 9
        assert st["losses"] == 5
        assert st["pushes"] == 2
        assert st["folds"] == 2
        assert st["total_net_profit"] == expected_total_profit
        assert st["best_single_win"] == 500
        assert st["worst_single_loss"] == -400
        assert st["best_hand_rank"] == "同花顺"
        assert st["max_win_streak"] == 3
        assert st["current_streak"] == 3
        assert st["trend_baseline_profit"] == expected_baseline_first6
        assert len(st["trend_points"]) == 10
        assert st["trend_points"][-1]["cumulative_profit"] == expected_total_profit
        assert st["hand_rank_counts"]["同花顺"] == 1
        assert st["hand_rank_counts"]["葫芦"] == 1

        # 2. Paginated rounds + filters
        r_page1 = await client.get("/api/history/rounds/paged?limit=5&offset=0", headers=headers)
        assert r_page1.status_code == 200
        p1 = r_page1.json()
        assert p1["total"] == 16
        assert len(p1["items"]) == 5
        assert p1["has_more"] is True

        r_page4 = await client.get("/api/history/rounds/paged?limit=5&offset=15", headers=headers)
        p4 = r_page4.json()
        assert p4["total"] == 16
        assert len(p4["items"]) == 1
        assert p4["has_more"] is False

        r_dealer = await client.get("/api/history/rounds/paged?role=dealer", headers=headers)
        assert r_dealer.json()["total"] == 4
        assert all(item["dealer_user_id"] == hero.id for item in r_dealer.json()["items"])

        r_fold = await client.get("/api/history/rounds/paged?result=fold", headers=headers)
        assert r_fold.json()["total"] == 2
        assert all(
            any(p["user_id"] == hero.id and p["result_code"] == "fold" for p in item["players"])
            for item in r_fold.json()["items"]
        )

        r_win = await client.get("/api/history/rounds/paged?result=win", headers=headers)
        assert r_win.json()["total"] == 9
        for item in r_win.json()["items"]:
            if item["dealer_user_id"] == hero.id:
                assert item["dealer_net_profit"] > 0
            else:
                hero_p = next(p for p in item["players"] if p["user_id"] == hero.id)
                assert hero_p["net_profit"] > 0

        # 3. Paginated chip logs + biz_type filter
        r_chips_all = await client.get("/api/history/chips/paged?limit=3&offset=0", headers=headers)
        assert r_chips_all.status_code == 200
        c_all = r_chips_all.json()
        assert c_all["total"] == 8  # 1 INIT + 4 RELIEF_GRANT + 3 BET
        assert len(c_all["items"]) == 3
        assert c_all["has_more"] is True

        r_chips_relief = await client.get(
            "/api/history/chips/paged?biz_type=RELIEF_GRANT&limit=10", headers=headers
        )
        c_rel = r_chips_relief.json()
        assert c_rel["total"] == 4
        assert len(c_rel["items"]) == 4
        assert c_rel["has_more"] is False

        # 4. Legacy endpoints still work
        r_legacy_rounds = await client.get("/api/history/rounds?limit=5", headers=headers)
        assert r_legacy_rounds.status_code == 200
        assert len(r_legacy_rounds.json()) == 5
        r_legacy_chips = await client.get("/api/history/chips?limit=5", headers=headers)
        assert r_legacy_chips.status_code == 200
        assert len(r_legacy_chips.json()) == 5


async def test_table_reactions_and_ai_personas(sprint3_env) -> None:
    """
    Sprint 3 Feature #2:
    - Whitelisted quick reactions broadcast `table_reaction` with role/seat_no/emoji/text.
    - Enforces 2.0s cooldown (REACTION_COOLDOWN) and rejects unknown reaction IDs (INVALID_REACTION).
    - Spectators can also send reactions with role='spectator'.
    - AI players receive seat-mapped lightweight personas serialized in room_state and influencing strategy.
    """
    factory, broadcaster, _ = sprint3_env
    async with factory() as db:
        room = Room(name="表情与人格测试桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)

        u1, _ = await register_user(
            db, RegisterRequest(username="s3_react_1", nickname="互动玩家", password="password123")
        )
        u2, _ = await register_user(
            db, RegisterRequest(username="s3_react_2", nickname="观战观众", password="password123")
        )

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
        session_factory=factory,
        showdown_delay=0,
        auto_start_delay=0,
    )
    try:
        await table.handle_sit_player(u1.id, 1)
        ws1.messages.clear()
        ws2.messages.clear()

        # Invalid reaction ID -> error INVALID_REACTION
        await table.handle_send_reaction(u1.id, "invalid_xss_payload")
        assert any(
            m.get("type") == "error" and m["payload"]["code"] == "INVALID_REACTION"
            for m in ws1.messages
        )

        # Valid reaction from seated player -> broadcast to both player and spectator
        ws1.messages.clear()
        ws2.messages.clear()
        await table.handle_send_reaction(u1.id, "good_luck")
        ev1 = [m for m in ws1.messages if m.get("type") == "table_reaction"]
        ev2 = [m for m in ws2.messages if m.get("type") == "table_reaction"]
        assert len(ev1) == 1 and len(ev2) == 1
        assert ev1[0]["payload"]["role"] == "player"
        assert ev1[0]["payload"]["seat_no"] == 1
        assert ev1[0]["payload"]["reaction_id"] == "good_luck"
        assert ev1[0]["payload"]["emoji"] == "🍀"

        # Immediate second reaction -> REACTION_COOLDOWN
        ws1.messages.clear()
        await table.handle_send_reaction(u1.id, "cheer")
        assert any(
            m.get("type") == "error" and m["payload"]["code"] == "REACTION_COOLDOWN"
            for m in ws1.messages
        )

        # Spectator reaction works independently (role=None, seat_no=None)
        ws1.messages.clear()
        await table.handle_send_reaction(u2.id, "nice_hand")
        spec_events = [m for m in ws1.messages if m.get("type") == "table_reaction"]
        assert len(spec_events) == 1
        assert spec_events[0]["payload"]["role"] is None
        assert spec_events[0]["payload"]["seat_no"] is None
        assert spec_events[0]["payload"]["nickname"] == "观战观众"

        # AI Personas assigned on add_bot_player and serialized in room_state
        await table.handle_add_bot_player(u1.id, 2)
        await table.handle_add_bot_player(u1.id, 3)
        state = table.serialize_for_user(u1.id)
        assert "reactions" in state["rules"] and len(state["rules"]["reactions"]) >= 10
        p2 = state["players"][1]
        p3 = state["players"][2]
        assert p2 is not None and p2["is_bot"] is True
        assert p2["bot_persona"] == get_bot_persona_for_seat(2).key
        assert p2["bot_persona_label"] == get_bot_persona_for_seat(2).label
        assert p3 is not None and p3["bot_persona"] == get_bot_persona_for_seat(3).key
        assert p2["bot_persona"] != p3["bot_persona"]

        # Strategy & ante sizing respond to persona traits (deterministic rng)
        class _LowRng:
            def random(self) -> float:
                return 0.05

        marginal_akj = ["AS", "KH", "JD", "6C", "2H"]
        # Base strategy folds A-K-J-6-2 vs 9S; aggressive persona calls when rng < 0.28
        assert decide_basic_strategy(marginal_akj, "9S") == "fold"
        assert (
            decide_basic_strategy(marginal_akj, "9S", persona="aggressive", rng=_LowRng())  # type: ignore[arg-type]
            == "call"
        )
        # Base strategy calls A-K-J-6-2 vs JS (matched J); cautious persona folds when rng < 0.22
        assert decide_basic_strategy(marginal_akj, "JS") == "call"
        assert (
            decide_basic_strategy(marginal_akj, "JS", persona="cautious", rng=_LowRng())  # type: ignore[arg-type]
            == "fold"
        )
        # Ante sizing respects bounds & reflects persona aggressiveness (deterministic mid rng)
        class _MidRng:
            def random(self) -> float:
                return 0.5

        quick_chips = [10, 20, 50, 100, 250, 500]
        antes_by_persona: dict[str, int] = {}
        for pkey in BOT_PERSONAS:
            ante = choose_bot_ante(
                10000, 10, 500, quick_chips, rng=_MidRng(), persona=pkey  # type: ignore[arg-type]
            )
            assert ante is not None and 10 <= ante <= 500
            antes_by_persona[pkey] = ante
        assert antes_by_persona["aggressive"] > antes_by_persona["cautious"]
    finally:
        table._cancel_timer()
        table._cancel_bot_tasks()


async def test_room_owner_governance_update_password_and_kick(sprint3_env) -> None:
    """
    Sprint 3 Feature #3:
    - Owner can PATCH room name, stakes, betting_timeout_seconds, max_loss_per_round, and password.
    - Changing password increments password_version, invalidating old room access tokens.
    - Non-owner gets 403 on PATCH and kick.
    - Mid-round stake modification returns 409, while name rename still succeeds; mid-round kick returns 409.
    - Owner kick in WAITING removes seated user, emits OWNER_KICKED, and disconnects their WS; self-kick returns 400.
    """
    factory, broadcaster, rm = sprint3_env

    async with factory() as db:
        owner, owner_token = await register_user(
            db, RegisterRequest(username="s3_owner", nickname="房主老大", password="password123")
        )
        guest, guest_token = await register_user(
            db, RegisterRequest(username="s3_member", nickname="受邀玩家", password="password123")
        )

    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    guest_headers = {"Authorization": f"Bearer {guest_token}"}

    async with AsyncClient(
        transport=ASGITransport(app=main_mod.app), base_url="http://test"
    ) as client:
        # Owner creates private room
        r_create = await client.post(
            "/api/rooms",
            headers=owner_headers,
            json={
                "name": "房主初版房",
                "min_ante": 10,
                "max_ante": 200,
                "dealer_min_chips": 2000,
                "betting_timeout_seconds": 15,
                "password": "oldpass",
            },
        )
        assert r_create.status_code == 201
        room_id = r_create.json()["id"]
        assert r_create.json()["is_private"] is True
        assert r_create.json()["has_access"] is True

        # Guest unlocks with old password -> gets room token
        r_unlock_old = await client.post(
            f"/api/rooms/{room_id}/unlock",
            headers=guest_headers,
            json={"password": "oldpass"},
        )
        assert r_unlock_old.status_code == 200
        old_room_token = r_unlock_old.json()["room_token"]

        # Non-owner cannot PATCH or kick
        r_forbid_patch = await client.patch(
            f"/api/rooms/{room_id}",
            headers=guest_headers,
            json={"name": "非法改名"},
        )
        assert r_forbid_patch.status_code == 403
        r_forbid_kick = await client.post(
            f"/api/rooms/{room_id}/kick",
            headers=guest_headers,
            json={"user_id": owner.id},
        )
        assert r_forbid_kick.status_code == 403

        # Load table in memory & connect both sockets
        async with factory() as db:
            room_row = await db.get(Room, room_id)
            assert room_row is not None
        table = await rm.get_or_create_table(room_row)
        table.auto_start_delay = 0
        table.showdown_delay = 0

        ws_owner = _RecordingWebSocket()
        ws_guest = _RecordingWebSocket()
        await broadcaster.connect(room_id, owner.id, ws_owner)  # type: ignore[arg-type]
        await broadcaster.connect(room_id, guest.id, ws_guest)  # type: ignore[arg-type]

        # Owner updates name, stakes, max_loss_per_round, betting_timeout_seconds, and rotates password
        r_patch = await client.patch(
            f"/api/rooms/{room_id}",
            headers=owner_headers,
            json={
                "name": "房主升级贵宾房",
                "min_ante": 20,
                "max_ante": 500,
                "dealer_min_chips": 3000,
                "max_loss_per_round": 4000,
                "betting_timeout_seconds": 25,
                "password_mode": "set",
                "password": "newpass99",
            },
        )
        assert r_patch.status_code == 200
        updated = r_patch.json()
        assert updated["name"] == "房主升级贵宾房"
        assert updated["min_ante"] == 20
        assert updated["max_ante"] == 500
        assert updated["dealer_min_chips"] == 3000
        assert updated["max_loss_per_round"] == 4000
        assert updated["betting_timeout_seconds"] == 25
        assert updated["is_private"] is True

        # Old room token is now invalid (password_version incremented)
        r_check_old = await client.get(
            f"/api/rooms/{room_id}",
            headers={**guest_headers, "X-Room-Token": old_room_token},
        )
        assert r_check_old.status_code == 200
        assert r_check_old.json()["has_access"] is False

        # Unlock with new password succeeds
        r_unlock_new = await client.post(
            f"/api/rooms/{room_id}/unlock",
            headers=guest_headers,
            json={"password": "newpass99"},
        )
        assert r_unlock_new.status_code == 200

        # Clear password -> room becomes public
        r_clear_pwd = await client.patch(
            f"/api/rooms/{room_id}",
            headers=owner_headers,
            json={"password_mode": "clear", "clear_max_loss_per_round": True},
        )
        assert r_clear_pwd.status_code == 200
        assert r_clear_pwd.json()["is_private"] is False
        assert r_clear_pwd.json()["max_loss_per_round"] is None

        # Verify is_room_owner flag in room_state serialization
        assert table.serialize_for_user(owner.id)["is_room_owner"] is True
        assert table.serialize_for_user(guest.id)["is_room_owner"] is False

        # Start an active round: mid-round stake change & kick are blocked (409), name change allowed
        await table.handle_sit_dealer(owner.id)
        await table.handle_sit_player(guest.id, 1)
        await table.handle_start_round(owner.id)
        assert table.phase == "BETTING"

        r_mid_stakes = await client.patch(
            f"/api/rooms/{room_id}",
            headers=owner_headers,
            json={"min_ante": 50},
        )
        assert r_mid_stakes.status_code == 409

        r_mid_name = await client.patch(
            f"/api/rooms/{room_id}",
            headers=owner_headers,
            json={"name": "牌局中改名成功"},
        )
        assert r_mid_name.status_code == 200
        assert table.room_name == "牌局中改名成功"

        r_mid_kick = await client.post(
            f"/api/rooms/{room_id}/kick",
            headers=owner_headers,
            json={"user_id": guest.id},
        )
        assert r_mid_kick.status_code == 409

        # Finish round & reset to WAITING
        await table.handle_place_ante(guest.id, 20)
        await table.handle_player_action(guest.id, "fold")
        async with table.lock:
            await table._reset_after_showdown_locked()
        assert table.phase == "WAITING"

        # Self-kick rejected (400)
        r_self_kick = await client.post(
            f"/api/rooms/{room_id}/kick",
            headers=owner_headers,
            json={"user_id": owner.id},
        )
        assert r_self_kick.status_code == 400

        # Owner kicks guest in WAITING -> seat cleared, OWNER_KICKED sent, WS closed with 4003
        ws_guest.messages.clear()
        r_kick = await client.post(
            f"/api/rooms/{room_id}/kick",
            headers=owner_headers,
            json={"user_id": guest.id, "reason": "房主请离测试"},
        )
        assert r_kick.status_code == 200
        assert table.players[1] is None
        assert any(
            m.get("type") == "error" and m["payload"]["code"] == "OWNER_KICKED"
            for m in ws_guest.messages
        )
        assert any(code == 4003 for code, _ in ws_guest.closed_codes)


async def test_guest_login_upgrade_quick_join_and_practice_room(sprint3_env) -> None:
    """
    Sprint 3 Feature #4 + Guest Sandbox Economic Isolation:
    - POST /api/auth/guest creates guest_ user with 5,000 chips, is_guest=True, GUEST_INIT ChipLog.
    - Registering with reserved `guest_` prefix is rejected (400).
    - Per-IP guest creation quota enforces max 3/hour (4th returns 429).
    - Guests are strictly isolated to AI practice sandbox rooms:
      * Blocked (403) from quick-join, manual room creation, fetching/unlocking public rooms, and PATCHing sandbox rules.
      * Blocked from formal bankruptcy relief (status enabled=False, claim returns 400).
      * Formal users cannot see, fetch, or unlock any guest sandbox room (403).
    - POST /api/rooms/practice creates private practice room with AI dealer + requested AI players
      and reuses existing idle practice room on repeat calls.
    - POST /api/auth/upgrade-guest blocks during active round (409), succeeds in WAITING by minting
      a brand-new formal User with exact INITIAL_CHIPS (10,000) & 0 trial rounds (zero free-roll arbitrage),
      retires/bans the old guest, closes the idle guest sandbox room, and enables formal quick-join.
    """
    factory, broadcaster, rm = sprint3_env

    # Seed two public rooms (one affordable, one too expensive for 10,000 chips) + one formal bystander
    async with factory() as db:
        pub_rookie = Room(name="公共新手桌", min_ante=10, max_ante=100, dealer_min_chips=2000)
        pub_vip = Room(name="公共豪客桌", min_ante=5000, max_ante=50000, dealer_min_chips=500000)
        db.add_all([pub_rookie, pub_vip])
        await db.commit()
        await db.refresh(pub_rookie)

        _, bystander_token = await register_user(
            db, RegisterRequest(username="s3_bystander", nickname="正式围观者", password="password123")
        )

    bystander_headers = {"Authorization": f"Bearer {bystander_token}"}

    async with AsyncClient(
        transport=ASGITransport(app=main_mod.app), base_url="http://test"
    ) as client:
        # Reserved guest_ prefix blocked in normal registration
        r_bad_reg = await client.post(
            "/api/auth/register",
            json={"username": "guest_fake1", "nickname": "冒充游客", "password": "password123"},
        )
        assert r_bad_reg.status_code == 400

        # 1. One-click guest login
        r_guest = await client.post("/api/auth/guest")
        assert r_guest.status_code == 201
        g_data = r_guest.json()
        guest_token = g_data["access_token"]
        guest_user = g_data["user"]
        assert guest_user["username"].startswith("guest_")
        assert guest_user["is_guest"] is True
        assert guest_user["chips"] == 5000

        async with factory() as db:
            init_logs = (
                await db.scalars(
                    select(ChipLog).where(
                        ChipLog.user_id == guest_user["id"],
                        ChipLog.biz_type == "GUEST_INIT",
                    )
                )
            ).all()
            assert len(init_logs) == 1
            assert init_logs[0].change_amount == 5000

        g_headers = {"Authorization": f"Bearer {guest_token}"}

        # 2. Guests are strictly blocked from formal economy & public tables
        assert (await client.post("/api/rooms/quick-join", headers=g_headers)).status_code == 403
        assert (
            await client.post(
                "/api/rooms",
                headers=g_headers,
                json={"name": "游客自建房", "min_ante": 10, "max_ante": 100, "dealer_min_chips": 2000},
            )
        ).status_code == 403
        assert (await client.get(f"/api/rooms/{pub_rookie.id}", headers=g_headers)).status_code == 403
        assert (
            await client.post(
                f"/api/rooms/{pub_rookie.id}/unlock",
                headers=g_headers,
                json={"password": "any"},
            )
        ).status_code == 403

        # Guests cannot claim formal bankruptcy relief even with 0 chips
        async with factory() as db:
            g_row = await db.get(User, guest_user["id"])
            assert g_row is not None
            g_row.chips = 0
            await db.commit()
        r_rel_st = await client.get("/api/auth/relief/status", headers=g_headers)
        assert r_rel_st.status_code == 200
        assert r_rel_st.json()["enabled"] is False
        assert r_rel_st.json()["eligible"] is False
        assert (await client.post("/api/auth/relief/claim", headers=g_headers)).status_code == 400
        # Restore guest trial chips for practice round
        async with factory() as db:
            g_row = await db.get(User, guest_user["id"])
            assert g_row is not None
            g_row.chips = 5000
            await db.commit()

        # 3. AI single-player practice room pre-seats AI dealer + 2 AI players with personas
        r_prac1 = await client.post(
            "/api/rooms/practice",
            headers=g_headers,
            json={"level": "rookie", "bot_players": 2},
        )
        assert r_prac1.status_code == 200
        prac1 = r_prac1.json()
        assert prac1["auto_sit"] is True
        assert prac1["suggested_seat_no"] == 1
        practice_room_id = prac1["room_id"]

        prac_table = rm.get_table(practice_room_id)
        assert prac_table is not None
        assert prac_table.dealer is not None and prac_table.dealer.is_bot is True
        assert prac_table.players[1] is None  # Seat 1 reserved for human
        assert prac_table.players[2] is not None and prac_table.players[2].is_bot is True
        assert prac_table.players[3] is not None and prac_table.players[3].is_bot is True
        assert prac_table.players[2].bot_persona is not None
        assert prac_table.players[4] is None

        # Guest cannot PATCH sandbox room to remove password/open it to formal players
        assert (
            await client.patch(
                f"/api/rooms/{practice_room_id}",
                headers=g_headers,
                json={"password_mode": "clear"},
            )
        ).status_code == 403

        # Formal players CANNOT see, fetch, or unlock a guest's sandbox practice room
        r_bystander_list = await client.get("/api/rooms", headers=bystander_headers)
        assert all(rm_item["id"] != practice_room_id for rm_item in r_bystander_list.json())
        assert (
            await client.get(f"/api/rooms/{practice_room_id}", headers=bystander_headers)
        ).status_code == 403
        assert (
            await client.post(
                f"/api/rooms/{practice_room_id}/unlock",
                headers=bystander_headers,
                json={"password": "any"},
            )
        ).status_code == 403

        # Calling practice again when idle reuses the SAME practice room and adjusts bot count cleanly
        r_prac2 = await client.post(
            "/api/rooms/practice",
            headers=g_headers,
            json={"level": "rookie", "bot_players": 1},
        )
        assert r_prac2.status_code == 200
        assert r_prac2.json()["room_id"] == practice_room_id
        assert prac_table.players[2] is not None and prac_table.players[2].is_bot is True
        assert prac_table.players[3] is None

        # 4. Guest upgrade blocked during active round; succeeds in WAITING with ZERO free-roll carryover
        prac_table.auto_start_delay = 0
        prac_table.showdown_delay = 0
        ws_g = _RecordingWebSocket()
        await broadcaster.connect(practice_room_id, guest_user["id"], ws_g)  # type: ignore[arg-type]
        await prac_table.handle_sit_player(guest_user["id"], 1)
        await prac_table.handle_remove_bot_player(guest_user["id"], 2)
        assert prac_table.dealer is not None
        await prac_table.handle_start_round(prac_table.dealer.user_id)
        await prac_table.handle_place_ante(guest_user["id"], 10)
        assert prac_table.phase == "ACTION"

        r_upg_mid = await client.post(
            "/api/auth/upgrade-guest",
            headers=g_headers,
            json={
                "username": "formal_player_01",
                "nickname": "转正大神",
                "password": "password123",
            },
        )
        assert r_upg_mid.status_code == 409

        # Finish round & simulate huge guest jackpot (50,000 chips) in sandbox
        await prac_table.handle_player_action(guest_user["id"], "fold")
        async with prac_table.lock:
            await prac_table._reset_after_showdown_locked()
        assert prac_table.phase == "WAITING"

        async with factory() as db:
            g_row = await db.get(User, guest_user["id"])
            assert g_row is not None
            g_row.chips = 50000  # Simulates big sandbox win that MUST NOT carry over!
            await db.commit()

        r_upg = await client.post(
            "/api/auth/upgrade-guest",
            headers=g_headers,
            json={
                "username": "formal_player_01",
                "nickname": "转正大神",
                "password": "password123",
            },
        )
        assert r_upg.status_code == 200
        upg_data = r_upg.json()
        new_token = upg_data["access_token"]
        # Brand-new formal identity with exact standard 10,000 chips (no 50,000 free-roll!)
        assert upg_data["user"]["id"] != guest_user["id"]
        assert upg_data["user"]["username"] == "formal_player_01"
        assert upg_data["user"]["nickname"] == "转正大神"
        assert upg_data["user"]["is_guest"] is False
        assert upg_data["user"]["chips"] == 10000

        # Old guest JWT is revoked & old guest account is retired
        r_old_me = await client.get("/api/auth/me", headers=g_headers)
        assert r_old_me.status_code in (401, 403)
        async with factory() as db:
            retired_guest = await db.get(User, guest_user["id"])
            assert retired_guest is not None and retired_guest.is_banned is True
            closed_sandbox = await db.get(Room, practice_room_id)
            assert closed_sandbox is not None and closed_sandbox.status == "closed"

        # New formal account has completely clean 0-round career history (no practice stat pollution)
        formal_headers = {"Authorization": f"Bearer {new_token}"}
        r_new_me = await client.get("/api/auth/me", headers=formal_headers)
        assert r_new_me.status_code == 200
        assert r_new_me.json()["is_guest"] is False
        assert r_new_me.json()["chips"] == 10000

        r_stats = await client.get("/api/history/stats", headers=formal_headers)
        assert r_stats.status_code == 200
        assert r_stats.json()["total_rounds"] == 0

        # Formal user CAN quick-join affordable public rookie room
        r_qj = await client.post("/api/rooms/quick-join", headers=formal_headers)
        assert r_qj.status_code == 200
        qj = r_qj.json()
        assert qj["room_id"] == pub_rookie.id
        assert qj["auto_sit"] is True
        assert qj["suggested_seat_no"] == 1

        # 5. Per-IP guest creation quota (1 already created above -> 2nd & 3rd succeed, 4th returns 429)
        assert (await client.post("/api/auth/guest")).status_code == 201
        assert (await client.post("/api/auth/guest")).status_code == 201
        r_guest_4th = await client.post("/api/auth/guest")
        assert r_guest_4th.status_code == 429
        assert "retry-after" in r_guest_4th.headers
