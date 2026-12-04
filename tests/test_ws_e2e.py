from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import create_async_engine

from app.database import Base, get_db
from app.game.room_manager import room_manager
import app.database as db_module
from main import app


def test_websocket_end_to_end_round(tmp_path: Path) -> None:
    """Test real HTTP register/login + WebSocket 1-dealer + 2-player round end-to-end."""
    db_path = tmp_path / "ws_e2e.db"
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
    app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(app) as client:
            # Register dealer + 2 players
            r_d = client.post(
                "/api/auth/register",
                json={"username": "ws_dealer", "nickname": "庄家老王", "password": "password123"},
            )
            assert r_d.status_code == 201
            token_d = r_d.json()["access_token"]

            r_p1 = client.post(
                "/api/auth/register",
                json={"username": "ws_p1", "nickname": "闲家一号", "password": "password123"},
            )
            assert r_p1.status_code == 201
            token_p1 = r_p1.json()["access_token"]

            r_p2 = client.post(
                "/api/auth/register",
                json={"username": "ws_p2", "nickname": "闲家二号", "password": "password123"},
            )
            assert r_p2.status_code == 201
            token_p2 = r_p2.json()["access_token"]

            # Create room
            rm = client.post(
                "/api/rooms",
                json={"name": "WS实测桌", "min_ante": 20, "max_ante": 200, "dealer_min_chips": 2000},
                headers={"Authorization": f"Bearer {token_d}"},
            )
            assert rm.status_code == 201
            room_id = rm.json()["id"]

            def recv_until(ws, predicate):
                for _ in range(25):
                    msg = ws.receive_json()
                    if msg.get("type") == "room_state" and predicate(msg["payload"]):
                        return msg["payload"]
                raise AssertionError("Did not receive matching room_state")

            with (
                client.websocket_connect(f"/ws/rooms/{room_id}?token={token_d}") as ws_d,
                client.websocket_connect(f"/ws/rooms/{room_id}?token={token_p1}") as ws_p1,
                client.websocket_connect(f"/ws/rooms/{room_id}?token={token_p2}") as ws_p2,
            ):
                # Consume initial snapshots
                assert ws_d.receive_json()["type"] == "room_state"
                assert ws_p1.receive_json()["type"] == "room_state"
                assert ws_p2.receive_json()["type"] == "room_state"

                # Sit dealer and wait for confirmation
                ws_d.send_json({"type": "sit_dealer", "payload": {}})
                recv_until(ws_d, lambda s: s["dealer"] is not None)

                # Sit both players and wait for confirmation
                ws_p1.send_json({"type": "sit_player", "payload": {"seat_no": 1}})
                recv_until(ws_p1, lambda s: s["players"][0] is not None)

                ws_p2.send_json({"type": "sit_player", "payload": {"seat_no": 6}})
                recv_until(ws_p2, lambda s: s["players"][5] is not None)

                # Dealer manually starts round
                ws_d.send_json({"type": "start_round", "payload": {}})
                st_p1 = recv_until(ws_p1, lambda s: s["phase"] == "BETTING")
                assert st_p1["rules"]["min_ante"] == 20
                assert len(st_p1["rules"]["paytable"]) == 10

                # Both players place ante
                ws_p1.send_json({"type": "place_ante", "payload": {"amount": 20}})
                ws_p2.send_json({"type": "place_ante", "payload": {"amount": 50}})

                act_p1 = recv_until(ws_p1, lambda s: s["phase"] == "ACTION")
                act_d = recv_until(ws_d, lambda s: s["phase"] == "ACTION")
                # Verify card masking over actual WebSocket wire
                assert act_p1["my_hand_hint"] is not None
                assert all(c is not None for c in act_p1["players"][0]["cards"])
                assert act_p1["players"][5]["cards"] == [None, None, None, None, None]
                assert act_d["dealer"]["cards"][1:] == [None, None, None, None]

                # P1 calls, P2 folds
                ws_p1.send_json({"type": "player_action", "payload": {"action": "call"}})
                ws_p2.send_json({"type": "player_action", "payload": {"action": "fold"}})

                sd_p1 = recv_until(ws_p1, lambda s: s["phase"] == "SHOWDOWN")
                assert sd_p1["last_settlement"] is not None
                assert all(c is not None for c in sd_p1["dealer"]["cards"])

            # Verify history endpoint returns the settled round
            hist = client.get(
                "/api/history/rounds",
                headers={"Authorization": f"Bearer {token_p1}"},
            )
            assert hist.status_code == 200
            assert len(hist.json()) == 1
            assert hist.json()[0]["room_name"] == "WS实测桌"
    finally:
        room_manager.shutdown_all()
        room_manager.session_factory = orig_factory
        db_module.engine = orig_engine
        db_module.AsyncSessionLocal = orig_session_local
        app.dependency_overrides.clear()


def test_websocket_single_player_ai_modes(tmp_path: Path) -> None:
    """Test single-player modes over WebSocket: human player vs AI dealer/bot, and human dealer vs AI bot."""
    db_path = tmp_path / "ws_ai_e2e.db"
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
    app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(app) as client:
            r_u = client.post(
                "/api/auth/register",
                json={"username": "solo_player", "nickname": "单人玩家", "password": "password123"},
            )
            assert r_u.status_code == 201
            token = r_u.json()["access_token"]

            rm = client.post(
                "/api/rooms",
                json={"name": "单人AI桌", "min_ante": 20, "max_ante": 200, "dealer_min_chips": 2000},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert rm.status_code == 201
            room_id = rm.json()["id"]

            def recv_until(ws, predicate):
                for _ in range(40):
                    msg = ws.receive_json()
                    if msg.get("type") == "room_state" and predicate(msg["payload"]):
                        return msg["payload"]
                raise AssertionError("Did not receive matching room_state")

            with client.websocket_connect(
                f"/ws/rooms/{room_id}",
                subprotocols=["caribbean-poker", f"bearer.{token}"],
            ) as ws:
                snap = ws.receive_json()
                assert snap["type"] == "room_state"

                table = room_manager.get_table(room_id)
                assert table is not None
                table.auto_start_delay = 0.05  # type: ignore[assignment]
                table.showdown_delay = 0.05  # type: ignore[assignment]
                table.bot_delay_range = (0.02, 0.05)

                # Mode 1: Human player (seat 1) + AI player (seat 2) vs AI dealer
                ws.send_json({"type": "sit_player", "payload": {"seat_no": 1}})
                recv_until(ws, lambda s: s["players"][0] is not None)

                ws.send_json({"type": "add_bot_player", "payload": {"seat_no": 2}})
                st_bot_p = recv_until(
                    ws,
                    lambda s: s["players"][1] is not None and s["players"][1]["is_bot"] is True,
                )
                assert st_bot_p["players"][1]["nickname"] == "AI 阿豪(2号)"
                assert st_bot_p["players"][1]["bot_persona"] == "aggressive"
                assert st_bot_p["players"][1]["bot_persona_label"] == "激进"

                ws.send_json({"type": "summon_bot_dealer", "payload": {}})
                st_bet = recv_until(ws, lambda s: s["phase"] == "BETTING")
                assert st_bet["dealer"] is not None and st_bet["dealer"]["is_bot"] is True

                ws.send_json({"type": "place_ante", "payload": {"amount": 20}})
                st_act = recv_until(ws, lambda s: s["phase"] == "ACTION")
                assert st_act["dealer"]["cards"][1:] == [None, None, None, None]
                assert st_act["players"][1]["cards"] == [None, None, None, None, None]
                assert all(c is not None for c in st_act["players"][0]["cards"])

                ws.send_json({"type": "player_action", "payload": {"action": "call"}})
                st_sd = recv_until(ws, lambda s: s["phase"] == "SHOWDOWN")
                assert st_sd["last_settlement"] is not None
                assert len(st_sd["last_settlement"]["players"]) == 2

                # Wait for auto-reset to WAITING, then dismiss AI dealer & remove AI player
                recv_until(ws, lambda s: s["phase"] == "WAITING")
                ws.send_json({"type": "remove_bot_player", "payload": {"seat_no": 2}})
                recv_until(ws, lambda s: s["players"][1] is None)
                ws.send_json({"type": "dismiss_bot_dealer", "payload": {}})
                recv_until(ws, lambda s: s["dealer"] is None)

                # Leave player seat and switch to Mode 2: Human dealer vs AI player
                ws.send_json({"type": "leave_seat", "payload": {}})
                recv_until(ws, lambda s: s["players"][0] is None)

                ws.send_json({"type": "sit_dealer", "payload": {}})
                recv_until(ws, lambda s: s["dealer"] is not None and s["dealer"]["is_bot"] is False)

                ws.send_json({"type": "add_bot_player", "payload": {"seat_no": 3}})
                recv_until(
                    ws,
                    lambda s: s["players"][2] is not None and s["players"][2]["is_bot"] is True,
                )

                ws.send_json({"type": "start_round", "payload": {}})
                recv_until(ws, lambda s: s["phase"] == "BETTING")
                st_sd2 = recv_until(ws, lambda s: s["phase"] == "SHOWDOWN")
                assert st_sd2["last_settlement"] is not None
                assert len(st_sd2["last_settlement"]["players"]) == 1

                recv_until(ws, lambda s: s["phase"] == "WAITING")
                ws.send_json({"type": "leave_seat", "payload": {}})
                st_empty = recv_until(ws, lambda s: s["dealer"] is None and s["players"][2] is None)
                assert st_empty["dealer"] is None

            hist = client.get(
                "/api/history/rounds",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert hist.status_code == 200
            assert len(hist.json()) == 2
    finally:
        room_manager.shutdown_all()
        room_manager.session_factory = orig_factory
        db_module.engine = orig_engine
        db_module.AsyncSessionLocal = orig_session_local
        app.dependency_overrides.clear()
