import asyncio
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.database import Base, build_engine, get_db
from app.game.broadcaster import InMemoryBroadcaster
from app.game.table_engine import TableEngine
from app.models.game import ChipLog, GameRound
from app.models.room import Room
from app.models.user import User
from app.services.auth_service import register_user
from app.schemas.auth import RegisterRequest
from main import app


@pytest.fixture
async def test_session_factory(tmp_path: Path):
    db_path = tmp_path / "test_poker.db"
    eng = build_engine(f"sqlite+aiosqlite:///{db_path}")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=eng, expire_on_commit=False)
    yield factory
    await eng.dispose()


async def test_auth_and_lobby_rest_api(test_session_factory) -> None:
    async def _override_get_db():
        async with test_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Register user
            r = await client.post(
                "/api/auth/register",
                json={"username": "alice_01", "nickname": "爱丽丝", "password": "secret123"},
            )
            assert r.status_code == 201
            body = r.json()
            assert body["user"]["chips"] == 10000
            token = body["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            # 2. Duplicate username fails with 409
            dup = await client.post(
                "/api/auth/register",
                json={"username": "alice_01", "nickname": "重名", "password": "secret123"},
            )
            assert dup.status_code == 409

            # 3. Login works
            login = await client.post(
                "/api/auth/login",
                json={"username": "alice_01", "password": "secret123"},
            )
            assert login.status_code == 200

            # 4. /me works
            me = await client.get("/api/auth/me", headers=headers)
            assert me.status_code == 200
            assert me.json()["nickname"] == "爱丽丝"

            # 5. Create room & list rooms
            create_rm = await client.post(
                "/api/rooms",
                json={
                    "name": "测试VIP桌",
                    "min_ante": 20,
                    "max_ante": 200,
                    "dealer_min_chips": 2000,
                },
                headers=headers,
            )
            assert create_rm.status_code == 201
            rooms = await client.get("/api/rooms", headers=headers)
            assert rooms.status_code == 200
            assert len(rooms.json()) == 1
            assert rooms.json()[0]["name"] == "测试VIP桌"

            # 6. Chip logs contain REGISTER_BONUS
            logs = await client.get("/api/history/chips", headers=headers)
            assert logs.status_code == 200
            assert logs.json()[0]["biz_type"] == "REGISTER_BONUS"
            assert logs.json()[0]["change_amount"] == 10000
    finally:
        app.dependency_overrides.clear()


async def test_seven_player_full_round_and_anti_cheat_masking(test_session_factory) -> None:
    """
    Simulate 1 human dealer + 6 human players playing a complete round simultaneously:
    - Verifies card masking during ACTION (dealer sees only 1 up card; players see only own 5 cards).
    - Verifies mid-round join waiting for next round.
    - Verifies MySQL/SQLite persistence of GameRound, RoundPlayer, ChipLog and chip conservation.
    """
    users: list[User] = []
    async with test_session_factory() as db:
        room = Room(name="七人测试桌", min_ante=10, max_ante=500, dealer_min_chips=2000)
        db.add(room)
        await db.commit()
        await db.refresh(room)
        room_id = room.id

        for i in range(7):
            u, _ = await register_user(
                db,
                RegisterRequest(
                    username=f"player_{i}",
                    nickname=f"玩家{i}",
                    password="password123",
                ),
            )
            users.append(u)

    broadcaster = InMemoryBroadcaster()
    table = TableEngine(
        room_id=room_id,
        room_name="七人测试桌",
        min_ante=10,
        max_ante=500,
        dealer_min_chips=2000,
        broadcaster=broadcaster,
        session_factory=test_session_factory,
        betting_timeout=60,
        action_timeout=60,
        showdown_delay=0,  # manual/instant inspect in test
        auto_start_delay=0,
    )

    dealer_u = users[0]
    player_users = users[1:]  # 6 players

    # Sit 1 dealer + 5 players first (leave seat 6 open to test mid-round join!)
    await table.handle_sit_dealer(dealer_u.id)
    for idx in range(5):
        await table.handle_sit_player(player_users[idx].id, seat_no=idx + 1)

    await table.handle_start_round(dealer_u.id)
    assert table.phase == "BETTING"

    # Seat 6 joins mid-round -> should be marked in_round=False (wait next round)
    await table.handle_sit_player(player_users[5].id, seat_no=6)
    assert table.players[6] is not None
    assert table.players[6].in_round is False

    # 5 active players place Ante = 50
    for idx in range(5):
        await table.handle_place_ante(player_users[idx].id, 50)

    # Automatically transitions to ACTION once all 5 active players bet
    assert table.phase == "ACTION"

    # ANTI-CHEAT CHECK:
    # 1) Dealer sees only 1 face-up card and 4 None, and all players' cards as None
    dealer_view = table.serialize_for_user(dealer_u.id)
    assert dealer_view["dealer"]["cards"][0] is not None
    assert dealer_view["dealer"]["cards"][1:] == [None, None, None, None]
    for seat_data in dealer_view["players"][:5]:
        assert seat_data["cards"] == [None, None, None, None, None]

    # 2) Player 1 sees own 5 cards + hand hint, dealer's 1 card, and Player 2's cards masked
    p1_view = table.serialize_for_user(player_users[0].id)
    assert all(c is not None for c in p1_view["players"][0]["cards"])
    assert p1_view["my_hand_hint"] is not None
    assert p1_view["players"][1]["cards"] == [None, None, None, None, None]
    assert p1_view["dealer"]["cards"][1:] == [None, None, None, None]

    # Players 1..3 call, Players 4..5 fold
    for idx in range(3):
        await table.handle_player_action(player_users[idx].id, "call")
    for idx in range(3, 5):
        await table.handle_player_action(player_users[idx].id, "fold")

    assert table.phase == "SHOWDOWN"
    assert table.last_settlement is not None

    # In SHOWDOWN, dealer reveals all 5 cards
    showdown_view = table.serialize_for_user(player_users[5].id)
    assert all(c is not None for c in showdown_view["dealer"]["cards"])

    # Verify DB persistence & total chip conservation (7 users * 10000 = 70000)
    async with test_session_factory() as db:
        all_users = (await db.scalars(select(User))).all()
        assert sum(u.chips for u in all_users) == 70000
        rounds = (await db.scalars(select(GameRound))).all()
        assert len(rounds) == 1
        logs = (await db.scalars(select(ChipLog))).all()
        assert len(logs) >= 7 + 5 + 3  # register + ante + call (+ settle)

    # Reset and verify seat 6 participates in next round (all 7 players!)
    async with table.lock:
        await table._reset_after_showdown_locked()
    assert table.phase == "WAITING"
    await table.handle_start_round(dealer_u.id)
    assert table.phase == "BETTING"
    assert all(table.players[s].in_round for s in range(1, 7))
    table._cancel_timer()
