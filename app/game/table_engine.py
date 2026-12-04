import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.game.broadcaster import Broadcaster
from app.game.engine.bot_strategy import (
    choose_bot_ante,
    decide_basic_strategy,
    get_bot_persona,
    get_bot_persona_for_seat,
)
from app.game.engine.cards import Deck
from app.game.engine.evaluator import evaluate_hand, is_dealer_qualified
from app.game.engine.rules_config import (
    CALL_BET_MULTIPLIER,
    MAX_PLAYER_SEATS,
    MIN_BALANCE_MULTIPLIER_FOR_ANTE,
    TABLE_REACTIONS,
    build_quick_chips,
    build_rules_payload,
)
from app.game.engine.settlement import PlayerHandInput, RoundSettlement
from app.models.user import User
from app.services.bot_service import ensure_bot_chips, get_or_create_bot_user
from app.services.ledger_service import (
    InsufficientChipsError,
    deduct_ante_with_round,
    deduct_wager,
    persist_and_settle_round,
    refund_wagers,
)

logger = logging.getLogger(__name__)


class AdminConflictError(Exception):
    """Raised when an admin operation conflicts with an active round or closed room."""


class AdminNotFoundError(Exception):
    """Raised when an admin operation targets a user/entity not present in the room."""


@dataclass
class DealerSeatState:
    user_id: int
    username: str
    nickname: str
    chips: int
    is_ready: bool = True
    is_bot: bool = False
    leave_after_round: bool = False
    online: bool = True
    ws_bound: bool = False
    cards: list[str] = field(default_factory=list)


@dataclass
class PlayerSeatState:
    seat_no: int
    user_id: int
    username: str
    nickname: str
    chips: int
    is_ready: bool = True
    is_bot: bool = False
    bot_persona: str | None = None
    bot_persona_label: str | None = None
    in_round: bool = False
    leave_after_round: bool = False
    online: bool = True
    ws_bound: bool = False
    afk_pending_unready: bool = False
    ante: int = 0
    bet: int = 0
    action: str | None = None  # None | "call" | "fold" | "timeout_fold"
    cards: list[str] = field(default_factory=list)


_UNSET = object()


class TableEngine:
    """Authoritative in-memory state machine for a single 1-dealer + 6-player table."""

    def __init__(
        self,
        room_id: int,
        room_name: str,
        min_ante: int,
        max_ante: int,
        dealer_min_chips: int,
        broadcaster: Broadcaster,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        max_loss_per_round: int | None = None,
        betting_timeout: int | None = None,
        action_timeout: int | None = None,
        showdown_delay: int | None = None,
        auto_start_delay: int | None = None,
        disconnect_grace_seconds: int | None = None,
        afk_ready_timeout: int | float | None = None,
        bot_delay_range: tuple[float, float] = (0.8, 2.2),
        user_seat_checker: Callable[[int, int], int | None] | None = None,
        user_seat_info_getter: Callable[[int, int], dict[str, Any] | None] | None = None,
        global_seat_lock: asyncio.Lock | None = None,
        created_by: int | None = None,
    ) -> None:
        self.room_id = room_id
        self.room_name = room_name
        self.min_ante = min_ante
        self.max_ante = max_ante
        self.dealer_min_chips = dealer_min_chips
        self.max_loss_per_round = max_loss_per_round
        self.broadcaster = broadcaster
        self.session_factory = session_factory
        self.created_by = created_by
        self.closed: bool = False
        self._empty_table_host_id: int | None = None

        self.betting_timeout = (
            settings.BETTING_TIMEOUT_SECONDS if betting_timeout is None else betting_timeout
        )
        self.action_timeout = (
            settings.ACTION_TIMEOUT_SECONDS if action_timeout is None else action_timeout
        )
        self.showdown_delay = (
            settings.SHOWDOWN_DELAY_SECONDS if showdown_delay is None else showdown_delay
        )
        self.auto_start_delay = (
            settings.AUTO_START_DELAY_SECONDS if auto_start_delay is None else auto_start_delay
        )
        self.disconnect_grace = (
            settings.DISCONNECT_GRACE_SECONDS
            if disconnect_grace_seconds is None
            else disconnect_grace_seconds
        )
        self.afk_ready_timeout = (
            settings.AFK_READY_TIMEOUT_SECONDS
            if afk_ready_timeout is None
            else afk_ready_timeout
        )
        self.bot_delay_range = bot_delay_range
        self._user_seat_checker = user_seat_checker
        self._user_seat_info_getter = user_seat_info_getter
        self._global_seat_lock = global_seat_lock

        self.lock = asyncio.Lock()
        self._broadcast_lock = asyncio.Lock()
        self.phase: str = "WAITING"  # WAITING | BETTING | ACTION | SHOWDOWN
        self.round_seq: int = 0
        self.current_round_id: int | None = None
        self.deadline_ts: float | None = None
        self.last_active_ts: float = time.time()
        self.notice: str = "等待庄家与闲家入座（1庄 + 1~6闲即可开局，也可召唤 AI 坐庄）"

        self.dealer: DealerSeatState | None = None
        self.players: dict[int, PlayerSeatState | None] = {
            seat: None for seat in range(1, MAX_PLAYER_SEATS + 1)
        }
        self.last_settlement: dict[str, Any] | None = None
        self._phase_timer: asyncio.Task[None] | None = None
        self._disconnect_timers: dict[int, asyncio.Task[None]] = {}
        self._afk_ready_timers: dict[int, asyncio.Task[None]] = {}
        self._bot_tasks: set[asyncio.Task[None]] = set()
        self._reaction_cooldowns: dict[int, float] = {}
        self._reaction_seq: int = 0
        self.reaction_cooldown_seconds: float = 2.0

    def get_live_summary(self) -> dict[str, Any]:
        player_count = sum(1 for p in self.players.values() if p is not None)
        return {
            "has_dealer": self.dealer is not None,
            "dealer_nickname": self.dealer.nickname if self.dealer else None,
            "player_count": player_count,
            "phase": self.phase,
        }

    def has_user(self, user_id: int) -> bool:
        role, _ = self._find_user_role(user_id)
        return role is not None

    def is_user_in_active_round(self, user_id: int) -> bool:
        role, seat_no = self._find_user_role(user_id)
        if role is None or self.phase == "WAITING":
            return False
        if role == "dealer":
            return True
        if role == "player" and seat_no is not None:
            player = self.players.get(seat_no)
            return bool(player is not None and player.in_round)
        return False

    def is_idle(self, max_idle_seconds: float, now: float | None = None) -> bool:
        if self.phase != "WAITING" or self.dealer is not None:
            return False
        if any(p is not None for p in self.players.values()):
            return False
        if self.broadcaster.is_room_connected(self.room_id) or self._disconnect_timers:
            return False
        ref_now = time.time() if now is None else now
        return (ref_now - self.last_active_ts) >= max_idle_seconds

    @staticmethod
    def _current_task_or_none() -> asyncio.Task[Any] | None:
        try:
            return asyncio.current_task()
        except RuntimeError:
            return None

    def _cancel_task_if_needed(self, task: asyncio.Task[None] | None) -> None:
        if task is not None and not task.done() and task is not self._current_task_or_none():
            task.cancel()

    def _cancel_timer(self) -> None:
        self._cancel_task_if_needed(self._phase_timer)
        self._phase_timer = None
        self.deadline_ts = None

    def _cancel_disconnect_timer(self, user_id: int) -> None:
        self._cancel_task_if_needed(self._disconnect_timers.pop(user_id, None))

    def _cancel_afk_ready_timer(self, user_id: int) -> None:
        self._cancel_task_if_needed(self._afk_ready_timers.pop(user_id, None))

    def _cancel_all_afk_ready_timers(self) -> None:
        for uid in list(self._afk_ready_timers.keys()):
            self._cancel_afk_ready_timer(uid)

    def _schedule_afk_ready_timer_locked(self, user_id: int) -> None:
        self._cancel_afk_ready_timer(user_id)
        if self.phase != "WAITING" or self.afk_ready_timeout <= 0:
            return
        delay = float(self.afk_ready_timeout)

        async def _afk_runner() -> None:
            try:
                await asyncio.sleep(delay)
                await self._on_afk_ready_timeout(user_id)
            except asyncio.CancelledError:
                return

        self._afk_ready_timers[user_id] = asyncio.create_task(_afk_runner())

    def _sync_all_afk_ready_timers_locked(self) -> None:
        self._cancel_all_afk_ready_timers()
        if self.phase != "WAITING" or self.afk_ready_timeout <= 0:
            return
        if (
            self.dealer is not None
            and not self.dealer.is_bot
            and self.dealer.is_ready
            and self._is_seat_online_locked(self.dealer)
        ):
            self._schedule_afk_ready_timer_locked(self.dealer.user_id)
        for p in self.players.values():
            if (
                p is not None
                and not p.is_bot
                and p.is_ready
                and self._is_seat_online_locked(p)
            ):
                self._schedule_afk_ready_timer_locked(p.user_id)

    async def _on_afk_ready_timeout(self, user_id: int) -> None:
        batch: dict[int, dict[str, Any]] | None = None
        async with self.lock:
            self._afk_ready_timers.pop(user_id, None)
            if self.phase != "WAITING":
                return
            role, seat_no = self._find_user_role(user_id)
            if role == "dealer" and self.dealer is not None and not self.dealer.is_bot:
                if not self.dealer.is_ready:
                    return
                self.dealer.is_ready = False
                self.notice = f"庄家 {self.dealer.nickname} 长时间未操作（AFK），已自动取消准备"
                self._maybe_schedule_auto_start(preserve_notice=True)
                batch = self._prepare_state_batch_locked()
            elif role == "player" and seat_no is not None and self.players[seat_no] is not None:
                player = self.players[seat_no]
                assert player is not None
                if player.is_bot or not player.is_ready:
                    return
                player.is_ready = False
                self.notice = f"{player.nickname} 长时间未操作（AFK），已自动取消准备"
                self._maybe_schedule_auto_start(preserve_notice=True)
                batch = self._prepare_state_batch_locked()
        if batch is not None:
            await self._send_prepared_broadcast(batch)

    def _cancel_bot_tasks(self) -> None:
        for t in list(self._bot_tasks):
            self._cancel_task_if_needed(t)
        self._bot_tasks.clear()

    def _cancel_all_timers(self) -> None:
        self._cancel_timer()
        for uid in list(self._disconnect_timers.keys()):
            self._cancel_disconnect_timer(uid)
        self._cancel_all_afk_ready_timers()
        self._cancel_bot_tasks()

    def _has_human_seated_locked(self) -> bool:
        if self.dealer is not None and not self.dealer.is_bot:
            return True
        return any(p is not None and not p.is_bot for p in self.players.values())

    def _can_control_bots_locked(self, user_id: int) -> bool:
        """
        Bot management authorization:
        1. Any seated human (dealer or player) at this table.
        2. The room owner (created_by), even before taking a seat.
        3. In system/default rooms (created_by is None) with no seated humans yet,
           the first connected preparer on the empty table (preserves single-player UX
           while blocking other unseated spectators from interfering).
        """
        role, seat_no = self._find_user_role(user_id)
        if role == "dealer" and self.dealer is not None and not self.dealer.is_bot:
            return True
        if role == "player" and seat_no is not None:
            player = self.players.get(seat_no)
            if player is not None and not player.is_bot:
                return True

        if self.created_by is not None and user_id == self.created_by:
            return True

        if self.created_by is None and not self._has_human_seated_locked():
            if self._empty_table_host_id is not None and not self.broadcaster.is_user_connected(
                self.room_id, self._empty_table_host_id
            ):
                self._empty_table_host_id = None
            if self._empty_table_host_id is None:
                connected = self.broadcaster.get_room_user_ids(self.room_id)
                if not connected or user_id in connected:
                    self._empty_table_host_id = user_id
                    return True
            elif self._empty_table_host_id == user_id:
                return True

        return False

    def _clear_bots_locked(self) -> bool:
        removed = False
        self._cancel_bot_tasks()
        if self.dealer is not None and self.dealer.is_bot:
            self.dealer = None
            removed = True
        for seat_no in range(1, MAX_PLAYER_SEATS + 1):
            p = self.players[seat_no]
            if p is not None and p.is_bot:
                self.players[seat_no] = None
                removed = True
        if removed:
            self._cancel_timer()
        return removed

    @asynccontextmanager
    async def _seat_guard(self):
        if self._global_seat_lock is not None:
            async with self._global_seat_lock:
                async with self.lock:
                    yield
        else:
            async with self.lock:
                yield

    def _find_user_role(self, user_id: int) -> tuple[str | None, int | None]:
        if self.dealer is not None and self.dealer.user_id == user_id:
            return "dealer", 0
        for seat_no, p in self.players.items():
            if p is not None and p.user_id == user_id:
                return "player", seat_no
        return None, None

    def _min_player_chips_required(self) -> int:
        return self.min_ante * MIN_BALANCE_MULTIPLIER_FOR_ANTE

    def _bot_dealer_chip_thresholds(self) -> tuple[int, int]:
        """Return (min_chips, target_chips) for the AI dealer bankroll."""
        if self.max_loss_per_round is None:
            target = max(self.dealer_min_chips * 10, self.max_ante * 250)
            min_threshold = max(self.dealer_min_chips * 5, self.max_ante * 205)
        else:
            target = max(
                self.dealer_min_chips * 5,
                self.max_loss_per_round * 6,
                self.max_ante * 50,
            )
            min_threshold = max(
                self.dealer_min_chips * 3,
                self.max_loss_per_round * 6,
                self.max_ante * 25,
            )
        return min(min_threshold, target), target

    async def _ensure_bot_dealer_chips(self, db: AsyncSession) -> int:
        if self.dealer is None or not self.dealer.is_bot:
            raise RuntimeError("Bot dealer must be seated before ensuring bot dealer chips")
        bot_min, bot_target = self._bot_dealer_chip_thresholds()
        return await ensure_bot_chips(
            db,
            user_id=self.dealer.user_id,
            min_chips=bot_min,
            target_chips=bot_target,
        )

    def _is_seat_online_locked(self, seat: DealerSeatState | PlayerSeatState) -> bool:
        if seat.is_bot:
            return True
        if not seat.online:
            return False
        if seat.user_id in self._disconnect_timers:
            return False
        if self.broadcaster.is_user_connected(self.room_id, seat.user_id):
            return True
        # Preserve compatibility with unit tests driving TableEngine directly without WS sockets:
        # if this seat was never bound to a WS connection, trust seat.online;
        # once bound to WS, require an active broadcaster connection.
        return not seat.ws_bound

    def _unready_ineligible_seats_locked(self) -> list[str]:
        notices: list[str] = []
        if self.dealer is not None and not self.dealer.is_bot:
            if not self._is_seat_online_locked(self.dealer):
                if self.dealer.is_ready:
                    self.dealer.is_ready = False
                self._cancel_afk_ready_timer(self.dealer.user_id)
                notices.append(f"庄家 {self.dealer.nickname} 当前离线，已取消准备")
        min_player_chips = self._min_player_chips_required()
        for seat_no in range(1, MAX_PLAYER_SEATS + 1):
            p = self.players[seat_no]
            if p is None or p.is_bot:
                continue
            if not self._is_seat_online_locked(p):
                if p.is_ready:
                    p.is_ready = False
                p.afk_pending_unready = False
                self._cancel_afk_ready_timer(p.user_id)
                notices.append(f"{p.nickname} 当前离线，已取消准备")
            elif p.chips < min_player_chips:
                if p.is_ready:
                    p.is_ready = False
                p.afk_pending_unready = False
                self._cancel_afk_ready_timer(p.user_id)
                notices.append(
                    f"{p.nickname} 余额 {p.chips} 不足 {min_player_chips}（需预留 2× 跟注储备金，共 3× 最低底注），已取消准备"
                )
            elif p.afk_pending_unready:
                p.is_ready = False
                p.afk_pending_unready = False
                self._cancel_afk_ready_timer(p.user_id)
                notices.append(f"{p.nickname} 上局操作超时（AFK），已自动取消准备")
        return notices

    def _can_start_round(self) -> bool:
        if self.phase != "WAITING" or self.dealer is None:
            return False
        if not self.dealer.is_bot and not self._is_seat_online_locked(self.dealer):
            return False
        if self.dealer.chips < self.dealer_min_chips:
            return False
        min_player_chips = self._min_player_chips_required()
        ready_players = [
            p
            for p in self.players.values()
            if p is not None
            and p.is_ready
            and self._is_seat_online_locked(p)
            and p.chips >= min_player_chips
        ]
        if not ready_players:
            return False
        # Require at least one eligible online human participant
        # (either an online human dealer meeting dealer_min_chips,
        # or at least one online ready human player meeting 3x min_ante).
        return (not self.dealer.is_bot) or any(not p.is_bot for p in ready_players)

    def _schedule_timer(self, delay: float, callback_coro_factory) -> None:
        self._cancel_timer()
        if delay <= 0:
            return
        self.deadline_ts = time.time() + delay

        async def _runner() -> None:
            try:
                await asyncio.sleep(delay)
                await callback_coro_factory()
            except asyncio.CancelledError:
                return

        self._phase_timer = asyncio.create_task(_runner())

    def _maybe_schedule_auto_start(self, *, preserve_notice: bool = False) -> None:
        if self.phase != "WAITING":
            return
        if self._can_start_round() and self.dealer and self.dealer.is_ready:
            if self.auto_start_delay > 0:
                if preserve_notice and self.notice and self.notice != "准备下一局":
                    self.notice = f"{self.notice}；{self.auto_start_delay} 秒后自动开始发牌..."
                else:
                    self.notice = f"人数已满足，{self.auto_start_delay} 秒后自动开始发牌..."
                self._schedule_timer(self.auto_start_delay, self._on_auto_start_timeout)
        else:
            self._cancel_timer()

    async def _on_auto_start_timeout(self) -> None:
        batch: dict[int, dict[str, Any]] | None = None
        async with self.lock:
            if self._can_start_round() and self.dealer is not None and self.dealer.is_ready:
                batch = await self._enter_betting_locked()
        if batch is not None:
            await self._send_prepared_broadcast(batch)

    def _prepare_state_batch_locked(self) -> dict[int, dict[str, Any]]:
        user_ids = self.broadcaster.get_room_user_ids(self.room_id)
        if not user_ids:
            return {}
        return {
            uid: {
                "type": "room_state",
                "payload": self.serialize_for_user(uid),
            }
            for uid in user_ids
        }

    def _prepare_round_settled_batch_locked(self) -> dict[int, dict[str, Any]]:
        user_ids = self.broadcaster.get_room_user_ids(self.room_id)
        if not user_ids or self.last_settlement is None:
            return {}
        return {
            uid: {
                "type": "round_settled",
                "payload": self._serialize_settlement_for_user(uid),
            }
            for uid in user_ids
        }

    async def _send_prepared_broadcast(
        self,
        batch: dict[int, dict[str, Any]],
        extra_all: dict[str, Any] | dict[int, dict[str, Any]] | None = None,
    ) -> None:
        if not batch and not extra_all:
            return
        async with self._broadcast_lock:
            if batch:
                await self.broadcaster.send_batch(self.room_id, batch)
            if extra_all:
                if "type" in extra_all:
                    await self.broadcaster.broadcast_all(self.room_id, extra_all)  # type: ignore[arg-type]
                else:
                    await self.broadcaster.send_batch(self.room_id, extra_all)  # type: ignore[arg-type]

    async def broadcast_state(self) -> None:
        async with self.lock:
            batch = self._prepare_state_batch_locked()
        await self._send_prepared_broadcast(batch)

    async def send_state_to_user(self, user_id: int) -> None:
        async with self.lock:
            msg = {
                "type": "room_state",
                "payload": self.serialize_for_user(user_id),
            }
        await self.broadcaster.send_to_user(self.room_id, user_id, msg)

    async def _send_error(
        self,
        user_id: int,
        code: str,
        message: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {"code": code, "message": message}
        if extra:
            payload.update(extra)
        await self.broadcaster.send_to_user(
            self.room_id,
            user_id,
            {"type": "error", "payload": payload},
        )

    async def _load_user(self, user_id: int) -> User | None:
        async with self.session_factory() as db:
            return await db.get(User, user_id)

    async def handle_user_connected(self, user_id: int) -> None:
        batch: dict[int, dict[str, Any]] | None = None
        async with self.lock:
            self.last_active_ts = time.time()
            self._cancel_disconnect_timer(user_id)
            role, seat_no = self._find_user_role(user_id)
            if role == "dealer" and self.dealer is not None:
                was_offline = not self.dealer.online
                if not self.dealer.is_bot:
                    self.dealer.online = True
                    self.dealer.ws_bound = True
                    if was_offline and self.phase == "WAITING" and "已断线" in self.notice:
                        self.notice = f"庄家 {self.dealer.nickname} 已重连回到牌桌"
                batch = self._prepare_state_batch_locked()
            elif role == "player" and seat_no is not None and self.players[seat_no] is not None:
                player = self.players[seat_no]
                assert player is not None
                was_offline = not player.online
                if not player.is_bot:
                    player.online = True
                    player.ws_bound = True
                    if was_offline and self.phase == "WAITING" and "已断线" in self.notice:
                        self.notice = f"{player.nickname} 已重连回到牌桌，请点击准备"
                batch = self._prepare_state_batch_locked()
        if batch is not None:
            await self._send_prepared_broadcast(batch)

    async def handle_user_disconnected(self, user_id: int) -> None:
        batch: dict[int, dict[str, Any]] | None = None
        async with self.lock:
            self.last_active_ts = time.time()
            if self.broadcaster.is_user_connected(self.room_id, user_id):
                return
            if self._empty_table_host_id == user_id:
                self._empty_table_host_id = None
            role, seat_no = self._find_user_role(user_id)
            if role is None:
                return
            if role == "dealer" and self.dealer is not None and not self.dealer.is_bot:
                self.dealer.online = False
                self.dealer.ws_bound = True
                self._cancel_afk_ready_timer(user_id)
                if self.phase == "WAITING":
                    self.dealer.is_ready = False
                    self.notice = (
                        f"庄家 {self.dealer.nickname} 已断线，已取消准备"
                        f"（保留座位 {self.disconnect_grace} 秒等待重连）"
                    )
                    self._maybe_schedule_auto_start()
            elif role == "player" and seat_no is not None:
                player = self.players[seat_no]
                if player is not None and not player.is_bot:
                    player.online = False
                    player.ws_bound = True
                    self._cancel_afk_ready_timer(user_id)
                    if self.phase == "WAITING":
                        player.is_ready = False
                        self.notice = (
                            f"{player.nickname} 已断线，已取消准备"
                            f"（保留座位 {self.disconnect_grace} 秒等待重连）"
                        )
                        self._maybe_schedule_auto_start()
            if self.disconnect_grace > 0:
                self._cancel_disconnect_timer(user_id)

                async def _grace_runner() -> None:
                    try:
                        await asyncio.sleep(self.disconnect_grace)
                        await self._on_disconnect_timeout(user_id)
                    except asyncio.CancelledError:
                        return

                self._disconnect_timers[user_id] = asyncio.create_task(_grace_runner())
            batch = self._prepare_state_batch_locked()
        if batch is not None:
            await self._send_prepared_broadcast(batch)

    async def _on_disconnect_timeout(self, user_id: int) -> None:
        batch: dict[int, dict[str, Any]] | None = None
        extra_all: dict[str, Any] | dict[int, dict[str, Any]] | None = None
        async with self.lock:
            self._disconnect_timers.pop(user_id, None)
            if self.broadcaster.is_user_connected(self.room_id, user_id):
                return
            err, batch, extra_all = await self._apply_leave_locked(user_id, timeout_evict=True)
            _ = err
        if batch is not None or extra_all is not None:
            await self._send_prepared_broadcast(batch or {}, extra_all)

    async def cleanup_bots_if_no_humans(self) -> None:
        batch: dict[int, dict[str, Any]] | None = None
        async with self.lock:
            if (
                self.phase == "WAITING"
                and not self._has_human_seated_locked()
                and not self.broadcaster.is_room_connected(self.room_id)
            ):
                if self._clear_bots_locked():
                    self.notice = "房间已空闲，人机已自动退场"
                    batch = self._prepare_state_batch_locked()
        if batch:
            await self._send_prepared_broadcast(batch)

    def _bot_delay(self, scale: float = 1.0) -> float:
        lo, hi = self.bot_delay_range
        if hi <= lo:
            return max(0.0, lo * scale)
        return random.uniform(max(0.0, lo * scale), max(0.0, hi * scale))

    async def handle_send_reaction(self, user_id: int, reaction_id: str) -> None:
        cleaned = reaction_id.strip().lower()
        reaction = TABLE_REACTIONS.get(cleaned)
        if reaction is None:
            await self._send_error(user_id, "INVALID_REACTION", "不支持的表情或快捷短语")
            return

        now = time.monotonic()
        role: str | None = None
        seat_no: int | None = None
        nickname: str | None = None
        is_bot = False

        async with self.lock:
            if self.closed:
                await self._send_error(user_id, "ROOM_CLOSED", "房间已关闭")
                return
            last_ts = self._reaction_cooldowns.get(user_id)
            if last_ts is not None and (now - last_ts) < self.reaction_cooldown_seconds:
                await self._send_error(user_id, "REACTION_COOLDOWN", "表情发送太快了，请稍候再试")
                return
            self._reaction_cooldowns[user_id] = now
            if len(self._reaction_cooldowns) > 200:
                cutoff = now - 60.0
                self._reaction_cooldowns = {
                    uid: ts for uid, ts in self._reaction_cooldowns.items() if ts >= cutoff
                }
            role, seat_no = self._find_user_role(user_id)
            if role == "dealer" and self.dealer is not None:
                nickname = self.dealer.nickname
                is_bot = self.dealer.is_bot
            elif role == "player" and seat_no is not None and self.players[seat_no] is not None:
                p = self.players[seat_no]
                assert p is not None
                nickname = p.nickname
                is_bot = p.is_bot
            self._reaction_seq += 1
            seq = self._reaction_seq

        if nickname is None:
            user = await self._load_user(user_id)
            nickname = user.nickname if user is not None else f"玩家#{user_id}"

        await self.broadcaster.broadcast_all(
            self.room_id,
            {
                "type": "table_reaction",
                "payload": {
                    "id": seq,
                    "user_id": user_id,
                    "nickname": nickname,
                    "role": role,
                    "seat_no": seat_no,
                    "is_bot": is_bot,
                    "reaction_id": reaction["id"],
                    "emoji": reaction["emoji"],
                    "text": reaction["text"],
                    "ts": time.time(),
                },
            },
        )

    def _schedule_bot_showdown_reactions_locked(self, settlement: RoundSettlement) -> None:
        if self.showdown_delay <= 1:
            return
        candidates: list[tuple[int, str, str, int, str]] = []
        for ps in settlement.players:
            seat = self.players.get(ps.seat_no)
            if seat is None or not seat.is_bot:
                continue
            persona = get_bot_persona(seat.bot_persona)
            if ps.result_code == "player_win" and ps.net_profit > 0:
                rid = random.choice(persona.win_reactions)
                candidates.append((seat.user_id, seat.nickname, "player", seat.seat_no, rid))
            elif ps.result_code == "dealer_not_qualified":
                rid = random.choice(persona.not_qualified_reactions)
                candidates.append((seat.user_id, seat.nickname, "player", seat.seat_no, rid))
            elif ps.result_code == "dealer_win":
                rid = random.choice(persona.lose_reactions)
                candidates.append((seat.user_id, seat.nickname, "player", seat.seat_no, rid))

        if self.dealer is not None and self.dealer.is_bot:
            if settlement.dealer_net_profit > 0:
                candidates.append(
                    (self.dealer.user_id, self.dealer.nickname, "dealer", 0, random.choice(("cool", "money")))
                )
            elif not settlement.dealer_qualified:
                candidates.append(
                    (self.dealer.user_id, self.dealer.nickname, "dealer", 0, "sweat")
                )
            elif settlement.dealer_net_profit < 0:
                candidates.append(
                    (self.dealer.user_id, self.dealer.nickname, "dealer", 0, random.choice(("cheer", "nice_hand")))
                )

        if not candidates or random.random() > 0.55:
            return

        chosen = random.choice(candidates)
        expected_round_seq = self.round_seq

        async def _emit_bot_reaction() -> None:
            try:
                await asyncio.sleep(random.uniform(1.4, 2.8))
            except asyncio.CancelledError:
                return
            uid, nick, role, seat_no, rid = chosen
            reaction = TABLE_REACTIONS.get(rid)
            if reaction is None:
                return
            async with self.lock:
                if self.phase != "SHOWDOWN" or self.round_seq != expected_round_seq:
                    return
                self._reaction_seq += 1
                seq = self._reaction_seq
            await self.broadcaster.broadcast_all(
                self.room_id,
                {
                    "type": "table_reaction",
                    "payload": {
                        "id": seq,
                        "user_id": uid,
                        "nickname": nick,
                        "role": role,
                        "seat_no": seat_no,
                        "is_bot": True,
                        "reaction_id": reaction["id"],
                        "emoji": reaction["emoji"],
                        "text": reaction["text"],
                        "ts": time.time(),
                    },
                },
            )

        self._spawn_bot_task(_emit_bot_reaction())

    def _spawn_bot_task(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._bot_tasks.add(task)
        task.add_done_callback(self._bot_tasks.discard)

    def _schedule_bot_betting_locked(self) -> None:
        expected_round = self.round_seq
        for seat_no in range(1, MAX_PLAYER_SEATS + 1):
            p = self.players[seat_no]
            if p is not None and p.is_bot and p.in_round and p.ante == 0:
                self._spawn_bot_task(self._bot_place_ante_task(p.user_id, expected_round))

    def _schedule_bot_actions_locked(self) -> None:
        expected_round = self.round_seq
        for seat_no in range(1, MAX_PLAYER_SEATS + 1):
            p = self.players[seat_no]
            if p is not None and p.is_bot and p.in_round and p.ante > 0 and p.action is None:
                self._spawn_bot_task(self._bot_decide_action_task(p.user_id, expected_round))

    async def _bot_place_ante_task(self, bot_user_id: int, expected_round_seq: int) -> None:
        delay_scale = 1.0
        for p in self.players.values():
            if p is not None and p.user_id == bot_user_id:
                delay_scale = get_bot_persona(p.bot_persona).delay_scale
                break
        try:
            await asyncio.sleep(self._bot_delay(delay_scale))
        except asyncio.CancelledError:
            return

        batch: dict[int, dict[str, Any]] | None = None
        async with self.lock:
            if (
                self.phase != "BETTING"
                or self.round_seq != expected_round_seq
                or self.dealer is None
            ):
                return
            role, seat_no = self._find_user_role(bot_user_id)
            if role != "player" or seat_no is None:
                return
            player = self.players[seat_no]
            if player is None or not player.is_bot or not player.in_round or player.ante > 0:
                return
            quick = build_quick_chips(self.min_ante, self.max_ante)
            amount = choose_bot_ante(
                chips=player.chips,
                min_ante=self.min_ante,
                max_ante=self.max_ante,
                quick_chips=quick,
                min_balance_multiplier=MIN_BALANCE_MULTIPLIER_FOR_ANTE,
                persona=player.bot_persona,
            )
            if amount is None:
                return
            err, batch = await self._perform_place_ante_locked(player, amount)
            if err is not None:
                return
        if batch:
            await self._send_prepared_broadcast(batch)

    async def _bot_decide_action_task(self, bot_user_id: int, expected_round_seq: int) -> None:
        delay_scale = 1.0
        for p in self.players.values():
            if p is not None and p.user_id == bot_user_id:
                delay_scale = get_bot_persona(p.bot_persona).delay_scale
                break
        try:
            await asyncio.sleep(self._bot_delay(delay_scale))
        except asyncio.CancelledError:
            return

        batch: dict[int, dict[str, Any]] | None = None
        extra_all: dict[str, Any] | dict[int, dict[str, Any]] | None = None
        async with self.lock:
            if (
                self.phase != "ACTION"
                or self.round_seq != expected_round_seq
                or self.dealer is None
                or not self.dealer.cards
            ):
                return
            role, seat_no = self._find_user_role(bot_user_id)
            if role != "player" or seat_no is None:
                return
            player = self.players[seat_no]
            if (
                player is None
                or not player.is_bot
                or not player.in_round
                or player.ante <= 0
                or player.action is not None
                or len(player.cards) != 5
            ):
                return
            action = decide_basic_strategy(
                player.cards,
                self.dealer.cards[0],
                persona=player.bot_persona,
            )
            if action == "call" and player.chips < player.ante * CALL_BET_MULTIPLIER:
                action = "fold"
            err, batch, extra_all = await self._perform_player_action_locked(player, action)
            if err is not None:
                return
        if batch or extra_all is not None:
            await self._send_prepared_broadcast(batch or {}, extra_all)

    def can_user_leave_immediately_locked(self, user_id: int) -> bool:
        """Whether user can leave their current seat immediately without disrupting an active round."""
        role, seat_no = self._find_user_role(user_id)
        if role is None:
            return True
        if role == "dealer":
            return self.phase == "WAITING"
        if role == "player" and seat_no is not None:
            player = self.players[seat_no]
            if player is None:
                return True
            return (
                self.phase == "WAITING"
                or not player.in_round
                or (self.phase == "BETTING" and player.ante == 0)
            )
        return True

    def _check_other_room_seat_locked(self, user_id: int) -> int | None:
        if self._user_seat_checker is None:
            return None
        return self._user_seat_checker(user_id, self.room_id)

    def _build_other_room_error_extra(
        self,
        user_id: int,
        other_room_id: int,
        *,
        target_action: str,
        target_seat_no: int | None = None,
    ) -> tuple[str, dict[str, Any]]:
        info = (
            self._user_seat_info_getter(user_id, self.room_id)
            if self._user_seat_info_getter is not None
            else None
        )
        other_name = str(info["room_name"]) if info else f"房间 #{other_room_id}"
        other_phase = str(info["phase"]) if info else "WAITING"
        can_force_leave = bool(info["can_force_leave"]) if info else False
        msg = (
            f"你已在房间 #{other_room_id}「{other_name}」入座，请先离座"
            if info
            else f"你已在房间 #{other_room_id} 入座，请先离座"
        )
        extra: dict[str, Any] = {
            "other_room_id": other_room_id,
            "other_room_name": other_name,
            "other_room_phase": other_phase,
            "can_force_leave": can_force_leave,
            "target_action": target_action,
            "target_seat_no": target_seat_no,
        }
        return msg, extra

    def _can_bump_bot_dealer_locked(self) -> bool:
        return self.dealer is not None and self.dealer.is_bot and self.phase == "WAITING"

    def _can_bump_bot_player_locked(self, seat_no: int) -> bool:
        existing = self.players.get(seat_no)
        if existing is None or not existing.is_bot:
            return False
        return (
            self.phase == "WAITING"
            or not existing.in_round
            or (self.phase == "BETTING" and existing.ante == 0)
        )

    def _validate_sit_dealer_locked(self, user: User) -> tuple[str, str] | None:
        role, _ = self._find_user_role(user.id)
        if self.closed:
            return ("ROOM_CLOSED", "房间已关闭")
        if user.is_banned:
            return ("USER_BANNED", "账号已被封禁，无法入座")
        if role == "dealer":
            return ("ALREADY_DEALER", "你已经是当前庄家")
        if role == "player" and self.phase != "WAITING":
            return ("INVALID_PHASE", "牌局进行中无法换位上庄，请等待本局结束")
        if self.dealer is not None:
            if self.dealer.is_bot:
                if not self._can_bump_bot_dealer_locked():
                    return (
                        "INVALID_PHASE",
                        "AI 荷官正在本局发牌结算中，请等待本局结束或先预约请离后再抢庄",
                    )
            else:
                return ("DEALER_OCCUPIED", "庄家位已被占用")
        if user.chips < self.dealer_min_chips:
            return (
                "INSUFFICIENT_DEALER_CHIPS",
                f"上庄至少需要 {self.dealer_min_chips} 筹码，你当前余额为 {user.chips}",
            )
        return None

    def _commit_sit_dealer_locked(self, user: User) -> dict[int, dict[str, Any]]:
        self.last_active_ts = time.time()
        replaced_bot_name = (
            self.dealer.nickname if (self.dealer is not None and self.dealer.is_bot) else None
        )
        role, seat_no = self._find_user_role(user.id)
        switched_from_seat: int | None = None
        if role == "player" and seat_no is not None:
            self.players[seat_no] = None
            switched_from_seat = seat_no
        self._empty_table_host_id = None
        is_ws_connected = self.broadcaster.is_user_connected(self.room_id, user.id)
        self.dealer = DealerSeatState(
            user_id=user.id,
            username=user.username,
            nickname=user.nickname,
            chips=user.chips,
            is_ready=True,
            online=True,
            ws_bound=is_ws_connected,
        )
        if replaced_bot_name is not None and switched_from_seat is not None:
            self.notice = (
                f"{user.nickname} 从 {switched_from_seat} 号位换位顶替 {replaced_bot_name} 成为庄家！"
            )
        elif replaced_bot_name is not None:
            self.notice = f"{user.nickname} 顶替 {replaced_bot_name} 成为庄家！"
        elif switched_from_seat is not None:
            self.notice = f"{user.nickname} 从 {switched_from_seat} 号位换位成为庄家！"
        else:
            self.notice = f"{user.nickname} 成为庄家！"
        self._schedule_afk_ready_timer_locked(user.id)
        self._maybe_schedule_auto_start()
        return self._prepare_state_batch_locked()

    def _validate_sit_player_locked(self, user: User, seat_no: int) -> tuple[str, str] | None:
        role, _ = self._find_user_role(user.id)
        if self.closed:
            return ("ROOM_CLOSED", "房间已关闭")
        if user.is_banned:
            return ("USER_BANNED", "账号已被封禁，无法入座")
        if role is not None:
            return ("ALREADY_SEATED", "你已在牌桌其他座位，请先离座")
        existing = self.players[seat_no]
        if existing is not None:
            if existing.is_bot:
                if not self._can_bump_bot_player_locked(seat_no):
                    return (
                        "SEAT_OCCUPIED",
                        f"{seat_no} 号位 AI 牌手正在本局对局中，请选其他空位或等待本局结束后顶替",
                    )
            else:
                return ("SEAT_OCCUPIED", f"{seat_no} 号位已有玩家")
        min_required = self._min_player_chips_required()
        if user.chips < min_required:
            return (
                "INSUFFICIENT_PLAYER_CHIPS",
                f"入座至少需要 {min_required} 筹码（最低底注 {self.min_ante} 需预留 2× 跟注储备金，共需 {MIN_BALANCE_MULTIPLIER_FOR_ANTE}× 最低底注），你当前余额为 {user.chips}",
            )
        return None

    async def _commit_sit_player_locked(
        self,
        user: User,
        seat_no: int,
    ) -> dict[int, dict[str, Any]]:
        self.last_active_ts = time.time()
        existing = self.players[seat_no]
        replaced_bot_name = (
            existing.nickname if (existing is not None and existing.is_bot) else None
        )
        replaced_bot_in_round = bool(existing is not None and existing.is_bot and existing.in_round)
        self._empty_table_host_id = None
        is_ws_connected = self.broadcaster.is_user_connected(self.room_id, user.id)
        self.players[seat_no] = PlayerSeatState(
            seat_no=seat_no,
            user_id=user.id,
            username=user.username,
            nickname=user.nickname,
            chips=user.chips,
            is_ready=True,
            in_round=False,  # Mid-round joiners automatically wait for next round
            online=True,
            ws_bound=is_ws_connected,
        )
        if self.phase == "WAITING":
            if replaced_bot_name is not None:
                self.notice = f"{user.nickname} 顶替 {replaced_bot_name} 入座 {seat_no} 号位"
            else:
                self.notice = f"{user.nickname} 入座 {seat_no} 号位"
            self._schedule_afk_ready_timer_locked(user.id)
            self._maybe_schedule_auto_start()
        else:
            if replaced_bot_name is not None:
                self.notice = f"{user.nickname} 顶替 {replaced_bot_name} 入座 {seat_no} 号位（下局自动参战）"
            else:
                self.notice = f"{user.nickname} 入座 {seat_no} 号位（下局自动参战）"
            if self.phase == "BETTING" and replaced_bot_in_round:
                return await self._check_betting_complete_locked()
        return self._prepare_state_batch_locked()

    async def handle_sit_dealer(self, user_id: int) -> None:
        err: tuple[str, str] | None = None
        err_extra: dict[str, Any] | None = None
        batch: dict[int, dict[str, Any]] = {}
        async with self._seat_guard():
            self.last_active_ts = time.time()
            role, _ = self._find_user_role(user_id)
            if self.closed:
                err = ("ROOM_CLOSED", "房间已关闭")
            elif role == "dealer":
                err = ("ALREADY_DEALER", "你已经是当前庄家")
            elif role == "player" and self.phase != "WAITING":
                err = ("INVALID_PHASE", "牌局进行中无法换位上庄，请等待本局结束")
            elif role is None and (other_room_id := self._check_other_room_seat_locked(user_id)) is not None:
                msg, err_extra = self._build_other_room_error_extra(
                    user_id,
                    other_room_id,
                    target_action="sit_dealer",
                    target_seat_no=None,
                )
                err = ("ALREADY_SEATED_OTHER_ROOM", msg)
            else:
                user = await self._load_user(user_id)
                if user is None:
                    err = ("USER_NOT_FOUND", "用户不存在")
                else:
                    err = self._validate_sit_dealer_locked(user)
                    if err is None:
                        batch = self._commit_sit_dealer_locked(user)

        if err is not None:
            await self._send_error(user_id, err[0], err[1], extra=err_extra)
            return
        await self._send_prepared_broadcast(batch)

    async def handle_sit_player(self, user_id: int, seat_no: int) -> None:
        if seat_no < 1 or seat_no > MAX_PLAYER_SEATS:
            await self._send_error(user_id, "INVALID_SEAT", "座位号必须在 1 到 6 之间")
            return

        err: tuple[str, str] | None = None
        err_extra: dict[str, Any] | None = None
        batch: dict[int, dict[str, Any]] = {}
        async with self._seat_guard():
            self.last_active_ts = time.time()
            role, _ = self._find_user_role(user_id)
            if self.closed:
                err = ("ROOM_CLOSED", "房间已关闭")
            elif role is not None:
                err = ("ALREADY_SEATED", "你已在牌桌其他座位，请先离座")
            elif (other_room_id := self._check_other_room_seat_locked(user_id)) is not None:
                msg, err_extra = self._build_other_room_error_extra(
                    user_id,
                    other_room_id,
                    target_action="sit_player",
                    target_seat_no=seat_no,
                )
                err = ("ALREADY_SEATED_OTHER_ROOM", msg)
            else:
                user = await self._load_user(user_id)
                if user is None:
                    err = ("USER_NOT_FOUND", "用户不存在")
                else:
                    err = self._validate_sit_player_locked(user, seat_no)
                    if err is None:
                        batch = await self._commit_sit_player_locked(user, seat_no)

        if err is not None:
            await self._send_error(user_id, err[0], err[1], extra=err_extra)
            return
        await self._send_prepared_broadcast(batch)

    async def handle_summon_bot_dealer(self, requester_user_id: int) -> None:
        pre_err: tuple[str, str] | None = None
        async with self.lock:
            self.last_active_ts = time.time()
            if self.closed:
                pre_err = ("ROOM_CLOSED", "房间已关闭")
            elif not self._can_control_bots_locked(requester_user_id):
                pre_err = ("FORBIDDEN", "只有已入座的真人玩家或房主可以管理 AI")
            elif self.phase != "WAITING":
                pre_err = ("INVALID_PHASE", "请等待本局结束后再召唤 AI 庄家")
            elif self.dealer is not None:
                pre_err = ("DEALER_OCCUPIED", "庄家位已被占用")
        if pre_err is not None:
            await self._send_error(requester_user_id, pre_err[0], pre_err[1])
            return

        bot_min, bot_target = self._bot_dealer_chip_thresholds()
        async with self.session_factory() as db:
            bot_user = await get_or_create_bot_user(
                db,
                username=f"bot_dealer_{self.room_id}",
                nickname="AI 荷官",
                min_chips=bot_min,
                target_chips=bot_target,
            )

        err: tuple[str, str] | None = None
        batch: dict[int, dict[str, Any]] = {}
        async with self.lock:
            self.last_active_ts = time.time()
            if self.closed:
                err = ("ROOM_CLOSED", "房间已关闭")
            elif not self._can_control_bots_locked(requester_user_id):
                err = ("FORBIDDEN", "只有已入座的真人玩家或房主可以管理 AI")
            elif self.phase != "WAITING":
                err = ("INVALID_PHASE", "请等待本局结束后再召唤 AI 庄家")
            elif self.dealer is not None:
                err = ("DEALER_OCCUPIED", "庄家位已被占用")
            else:
                self.dealer = DealerSeatState(
                    user_id=bot_user.id,
                    username=bot_user.username,
                    nickname=bot_user.nickname,
                    chips=bot_user.chips,
                    is_ready=True,
                    is_bot=True,
                )
                self.notice = f"{bot_user.nickname} 已上庄！入座准备即可开始"
                self._maybe_schedule_auto_start()
                batch = self._prepare_state_batch_locked()

        if err is not None:
            await self._send_error(requester_user_id, err[0], err[1])
            return
        await self._send_prepared_broadcast(batch)

    async def handle_dismiss_bot_dealer(self, requester_user_id: int) -> None:
        err: tuple[str, str] | None = None
        batch: dict[int, dict[str, Any]] = {}
        async with self.lock:
            self.last_active_ts = time.time()
            if self.closed:
                err = ("ROOM_CLOSED", "房间已关闭")
            elif not self._can_control_bots_locked(requester_user_id):
                err = ("FORBIDDEN", "只有已入座的真人玩家或房主可以管理 AI")
            elif self.dealer is None or not self.dealer.is_bot:
                err = ("NOT_BOT_DEALER", "当前庄家不是 AI")
            elif self.phase == "WAITING":
                name = self.dealer.nickname
                self.dealer = None
                self._cancel_timer()
                self.notice = f"{name} 已下庄，现可真人抢庄"
                batch = self._prepare_state_batch_locked()
            else:
                self.dealer.leave_after_round = True
                self.notice = f"{self.dealer.nickname} 将在本局结算后自动下庄"
                batch = self._prepare_state_batch_locked()

        if err is not None:
            await self._send_error(requester_user_id, err[0], err[1])
            return
        await self._send_prepared_broadcast(batch)

    async def handle_add_bot_player(self, requester_user_id: int, seat_no: int) -> None:
        if seat_no < 1 or seat_no > MAX_PLAYER_SEATS:
            await self._send_error(requester_user_id, "INVALID_SEAT", "座位号必须在 1 到 6 之间")
            return

        pre_err: tuple[str, str] | None = None
        async with self.lock:
            self.last_active_ts = time.time()
            if self.closed:
                pre_err = ("ROOM_CLOSED", "房间已关闭")
            elif not self._can_control_bots_locked(requester_user_id):
                pre_err = ("FORBIDDEN", "只有已入座的真人玩家或房主可以管理 AI")
            elif self.players[seat_no] is not None:
                pre_err = ("SEAT_OCCUPIED", f"{seat_no} 号位已有玩家")
        if pre_err is not None:
            await self._send_error(requester_user_id, pre_err[0], pre_err[1])
            return

        persona = get_bot_persona_for_seat(seat_no)
        bot_min = max(self.min_ante * 10, 1000)
        bot_target = max(self.min_ante * 50, 10000)
        async with self.session_factory() as db:
            bot_user = await get_or_create_bot_user(
                db,
                username=f"bot_player_{self.room_id}_{seat_no}",
                nickname=f"{persona.nickname_prefix}({seat_no}号)",
                min_chips=bot_min,
                target_chips=bot_target,
            )

        err: tuple[str, str] | None = None
        batch: dict[int, dict[str, Any]] = {}
        async with self.lock:
            self.last_active_ts = time.time()
            if self.closed:
                err = ("ROOM_CLOSED", "房间已关闭")
            elif not self._can_control_bots_locked(requester_user_id):
                err = ("FORBIDDEN", "只有已入座的真人玩家或房主可以管理 AI")
            elif self.players[seat_no] is not None:
                err = ("SEAT_OCCUPIED", f"{seat_no} 号位已有玩家")
            elif not self._has_human_seated_locked() and self._find_user_role(requester_user_id)[0] is None:
                # Authorized room owner or first preparer configuring AI before sitting down.
                self.players[seat_no] = PlayerSeatState(
                    seat_no=seat_no,
                    user_id=bot_user.id,
                    username=bot_user.username,
                    nickname=f"{persona.nickname_prefix}({seat_no}号)",
                    chips=bot_user.chips,
                    is_ready=True,
                    is_bot=True,
                    bot_persona=persona.key,
                    bot_persona_label=persona.label,
                    in_round=False,
                )
                self.notice = f"{persona.nickname_prefix}({seat_no}号) 已加入 {seat_no} 号位（等待真人入座即可开局）"
                batch = self._prepare_state_batch_locked()
            else:
                self.players[seat_no] = PlayerSeatState(
                    seat_no=seat_no,
                    user_id=bot_user.id,
                    username=bot_user.username,
                    nickname=f"{persona.nickname_prefix}({seat_no}号)",
                    chips=bot_user.chips,
                    is_ready=True,
                    is_bot=True,
                    bot_persona=persona.key,
                    bot_persona_label=persona.label,
                    in_round=False,
                )
                if self.phase == "WAITING":
                    self.notice = f"{persona.nickname_prefix}({seat_no}号) 已加入 {seat_no} 号位"
                    self._maybe_schedule_auto_start()
                else:
                    self.notice = f"{persona.nickname_prefix}({seat_no}号) 已加入 {seat_no} 号位（下局自动参战）"
                batch = self._prepare_state_batch_locked()

        if err is not None:
            await self._send_error(requester_user_id, err[0], err[1])
            return
        await self._send_prepared_broadcast(batch)

    async def handle_remove_bot_player(self, requester_user_id: int, seat_no: int) -> None:
        if seat_no < 1 or seat_no > MAX_PLAYER_SEATS:
            await self._send_error(requester_user_id, "INVALID_SEAT", "座位号必须在 1 到 6 之间")
            return

        err: tuple[str, str] | None = None
        batch: dict[int, dict[str, Any]] | None = None
        extra_all: dict[str, Any] | dict[int, dict[str, Any]] | None = None
        async with self.lock:
            self.last_active_ts = time.time()
            player = self.players[seat_no]
            if self.closed:
                err = ("ROOM_CLOSED", "房间已关闭")
            elif not self._can_control_bots_locked(requester_user_id):
                err = ("FORBIDDEN", "只有已入座的真人玩家或房主可以管理 AI")
            elif player is None or not player.is_bot:
                err = ("NOT_BOT_PLAYER", f"{seat_no} 号位不是 AI 玩家")
            else:
                err, batch, extra_all = await self._apply_leave_locked(player.user_id, timeout_evict=False)

        if err is not None:
            await self._send_error(requester_user_id, err[0], err[1])
            return
        if batch is not None or extra_all is not None:
            await self._send_prepared_broadcast(batch or {}, extra_all)

    async def _apply_leave_locked(
        self,
        user_id: int,
        *,
        timeout_evict: bool = False,
    ) -> tuple[tuple[str, str] | None, dict[int, dict[str, Any]] | None, dict[str, Any] | None]:
        role, seat_no = self._find_user_role(user_id)
        if role is None:
            return ("NOT_SEATED", "你当前未入座"), None, None

        self._cancel_disconnect_timer(user_id)
        self._cancel_afk_ready_timer(user_id)

        if role == "dealer" and self.dealer is not None:
            if self.phase == "WAITING":
                name = self.dealer.nickname
                self.dealer = None
                self._cancel_timer()
                self.notice = (
                    f"庄家 {name} 离线超时已自动下庄，现可抢庄"
                    if timeout_evict
                    else f"庄家 {name} 已下庄，现可抢庄"
                )
                if not self._has_human_seated_locked() and self._clear_bots_locked():
                    self.notice = "真人玩家已全部离开，人机已自动退场"
            else:
                self.dealer.leave_after_round = True
                self.notice = (
                    f"庄家 {self.dealer.nickname} 离线超时，将在本局结算后自动下庄"
                    if timeout_evict
                    else f"庄家 {self.dealer.nickname} 将在本局结算后自动下庄"
                )
            return None, self._prepare_state_batch_locked(), None

        if role == "player" and seat_no is not None:
            player = self.players[seat_no]
            if player is None:
                return None, None, None
            # Can leave immediately if waiting, sitting out, or hasn't placed ante yet
            if self.phase == "WAITING" or not player.in_round or (
                self.phase == "BETTING" and player.ante == 0
            ):
                name = player.nickname
                self.players[seat_no] = None
                self.notice = (
                    f"{name} 离线超时，已自动离开 {seat_no} 号位"
                    if timeout_evict
                    else f"{name} 离开了 {seat_no} 号位"
                )
                if self.phase == "WAITING":
                    if not self._has_human_seated_locked() and self._clear_bots_locked():
                        self.notice = "真人玩家已全部离开，人机已自动退场"
                    else:
                        self._maybe_schedule_auto_start()
                elif self.phase == "BETTING":
                    batch = await self._check_betting_complete_locked()
                    return None, batch, None
            else:
                player.leave_after_round = True
                self.notice = (
                    f"{player.nickname} 离线超时，将在本局结束后离座"
                    if timeout_evict
                    else f"{player.nickname} 将在本局结束后离座"
                )
            return None, self._prepare_state_batch_locked(), None

        return None, None, None

    async def handle_leave_seat(self, user_id: int) -> None:
        async with self.lock:
            self.last_active_ts = time.time()
            err, batch, extra_all = await self._apply_leave_locked(user_id, timeout_evict=False)
        if err is not None:
            await self._send_error(user_id, err[0], err[1])
            return
        if batch is not None or extra_all is not None:
            await self._send_prepared_broadcast(batch or {}, extra_all)

    async def handle_toggle_ready(self, user_id: int) -> None:
        err: tuple[str, str] | None = None
        batch: dict[int, dict[str, Any]] = {}
        async with self.lock:
            self.last_active_ts = time.time()
            if self.phase != "WAITING":
                err = ("INVALID_PHASE", "牌局进行中无法切换准备状态")
            else:
                role, seat_no = self._find_user_role(user_id)
                if role == "dealer" and self.dealer is not None:
                    if not self.dealer.is_ready and self.dealer.chips < self.dealer_min_chips:
                        err = (
                            "INSUFFICIENT_DEALER_CHIPS",
                            f"上庄至少需要 {self.dealer_min_chips} 筹码，你当前余额为 {self.dealer.chips}",
                        )
                    else:
                        self.dealer.is_ready = not self.dealer.is_ready
                        if self.dealer.is_ready:
                            self._schedule_afk_ready_timer_locked(user_id)
                        else:
                            self._cancel_afk_ready_timer(user_id)
                        self._maybe_schedule_auto_start()
                        batch = self._prepare_state_batch_locked()
                elif role == "player" and seat_no is not None and self.players[seat_no] is not None:
                    player = self.players[seat_no]
                    assert player is not None
                    min_required = self._min_player_chips_required()
                    if not player.is_ready and not player.is_bot and player.chips < min_required:
                        err = (
                            "INSUFFICIENT_PLAYER_CHIPS",
                            f"余额不足无法准备：至少需要 {min_required} 筹码（最低底注 {self.min_ante} 需预留 2× 跟注储备金，共需 {MIN_BALANCE_MULTIPLIER_FOR_ANTE}× 最低底注），你当前余额为 {player.chips}",
                        )
                    else:
                        player.is_ready = not player.is_ready
                        player.afk_pending_unready = False
                        if player.is_ready:
                            self._schedule_afk_ready_timer_locked(user_id)
                        else:
                            self._cancel_afk_ready_timer(user_id)
                        self._maybe_schedule_auto_start()
                        batch = self._prepare_state_batch_locked()
                else:
                    err = ("NOT_SEATED", "请先入座")
        if err is not None:
            await self._send_error(user_id, err[0], err[1])
            return
        await self._send_prepared_broadcast(batch)

    async def handle_start_round(self, user_id: int) -> None:
        err: tuple[str, str] | None = None
        batch: dict[int, dict[str, Any]] = {}
        async with self.lock:
            self.last_active_ts = time.time()
            if self.closed:
                err = ("ROOM_CLOSED", "房间已关闭")
            elif self.dealer is None or self.dealer.user_id != user_id:
                err = ("NOT_DEALER", "只有当前庄家可以手动开局")
            elif self.phase != "WAITING":
                err = ("INVALID_PHASE", "当前牌局已在进行中")
            elif not self._can_start_round():
                err = (
                    "CANNOT_START",
                    f"至少需要 1 名在线庄家（达门槛）和 1 名在线且已准备的闲家（余额 ≥ {self._min_player_chips_required()}）才能开局",
                )
            else:
                batch = await self._enter_betting_locked()
        if err is not None:
            await self._send_error(user_id, err[0], err[1])
            return
        await self._send_prepared_broadcast(batch)

    async def _enter_betting_locked(self) -> dict[int, dict[str, Any]]:
        if self.dealer is None:
            raise RuntimeError("Dealer must be seated before entering BETTING")
        self.last_active_ts = time.time()
        self.current_round_id = None
        # Refresh balances from DB at round start (and auto-topup bots)
        async with self.session_factory() as db:
            if self.dealer.is_bot:
                self.dealer.chips = await self._ensure_bot_dealer_chips(db)
            else:
                if not self._is_seat_online_locked(self.dealer):
                    self.dealer.is_ready = False
                    self._cancel_timer()
                    self.phase = "WAITING"
                    self.notice = f"庄家 {self.dealer.nickname} 当前离线，暂无法开局"
                    return self._prepare_state_batch_locked()
                d_user = await db.get(User, self.dealer.user_id)
                if d_user is not None:
                    self.dealer.chips = d_user.chips
            if self.dealer.chips < self.dealer_min_chips:
                name = self.dealer.nickname
                self.dealer = None
                self._cancel_timer()
                self.notice = f"庄家 {name} 筹码不足 {self.dealer_min_chips}，已自动下庄"
                return self._prepare_state_batch_locked()

            min_player_chips = self._min_player_chips_required()
            active_count = 0
            has_human_player_in_round = False
            for seat_no in range(1, MAX_PLAYER_SEATS + 1):
                p = self.players[seat_no]
                if p is None:
                    continue
                if p.is_bot:
                    p.chips = await ensure_bot_chips(
                        db,
                        user_id=p.user_id,
                        min_chips=max(self.min_ante * 10, 1000),
                        target_chips=max(self.min_ante * 50, 10000),
                    )
                else:
                    p_user = await db.get(User, p.user_id)
                    if p_user is not None:
                        p.chips = p_user.chips
                p.ante = 0
                p.bet = 0
                p.action = None
                p.cards = []
                p.afk_pending_unready = False
                if (
                    p.is_ready
                    and self._is_seat_online_locked(p)
                    and p.chips >= min_player_chips
                ):
                    p.in_round = True
                    active_count += 1
                    if not p.is_bot:
                        has_human_player_in_round = True
                else:
                    p.in_round = False
                    if not p.is_bot and p.chips < min_player_chips:
                        p.is_ready = False

        has_human_participant = (not self.dealer.is_bot) or has_human_player_in_round
        if active_count == 0 or not has_human_participant:
            for p in self.players.values():
                if p is not None:
                    p.in_round = False
            self._cancel_timer()
            self.phase = "WAITING"
            self.notice = "暂无筹码充足且在线准备的真人玩家，等待入座/准备"
            self._sync_all_afk_ready_timers_locked()
            return self._prepare_state_batch_locked()

        self._cancel_all_afk_ready_timers()
        self.round_seq += 1
        self.phase = "BETTING"
        self.dealer.cards = []
        self.last_settlement = None
        self.notice = f"第 {self.round_seq} 局开始，请闲家下底注 (Ante)"
        self._schedule_timer(self.betting_timeout, self._on_betting_timeout)
        self._schedule_bot_betting_locked()
        return self._prepare_state_batch_locked()

    async def _perform_place_ante_locked(
        self,
        player: PlayerSeatState,
        amount: int,
    ) -> tuple[tuple[str, str] | None, dict[int, dict[str, Any]]]:
        if self.dealer is None:
            return ("NO_DEALER", "当前无庄家"), {}
        min_required = amount * MIN_BALANCE_MULTIPLIER_FOR_ANTE
        try:
            async with self.session_factory() as db:
                new_balance, round_id = await deduct_ante_with_round(
                    db=db,
                    room_id=self.room_id,
                    dealer_user_id=self.dealer.user_id,
                    round_id=self.current_round_id,
                    user_id=player.user_id,
                    amount=amount,
                    min_balance_required=min_required,
                    remark=f"房间#{self.room_id} 第{self.round_seq}局下底注",
                )
        except InsufficientChipsError as exc:
            return ("INSUFFICIENT_CHIPS", str(exc)), {}

        self.current_round_id = round_id
        player.chips = new_balance
        player.ante = amount
        batch = await self._check_betting_complete_locked()
        return None, batch

    async def handle_place_ante(self, user_id: int, amount: int) -> None:
        err: tuple[str, str] | None = None
        batch: dict[int, dict[str, Any]] = {}
        async with self.lock:
            self.last_active_ts = time.time()
            if self.phase != "BETTING":
                err = ("INVALID_PHASE", "当前不是下注阶段")
            elif self.dealer is None:
                err = ("NO_DEALER", "当前无庄家")
            else:
                role, seat_no = self._find_user_role(user_id)
                if role != "player" or seat_no is None:
                    err = ("NOT_PLAYER", "只有闲家可以下底注")
                else:
                    player = self.players[seat_no]
                    if player is None or not player.in_round:
                        err = ("NOT_IN_ROUND", "你本局观战中，下局自动参战")
                    elif player.ante > 0:
                        err = ("ALREADY_BET", "你已下过底注")
                    elif amount < self.min_ante or amount > self.max_ante:
                        err = (
                            "INVALID_ANTE",
                            f"底注必须在 {self.min_ante} ~ {self.max_ante} 之间",
                        )
                    else:
                        err, batch = await self._perform_place_ante_locked(player, amount)

        if err is not None:
            await self._send_error(user_id, err[0], err[1])
            return
        await self._send_prepared_broadcast(batch)

    def _apply_pending_leaves_locked(self) -> list[str]:
        notices: list[str] = []
        if self.dealer is not None and self.dealer.leave_after_round:
            self._cancel_disconnect_timer(self.dealer.user_id)
            notices.append(f"庄家 {self.dealer.nickname} 已离座下庄")
            self.dealer = None
        for seat_no in range(1, MAX_PLAYER_SEATS + 1):
            p = self.players[seat_no]
            if p is not None and p.leave_after_round:
                self._cancel_disconnect_timer(p.user_id)
                notices.append(f"{p.nickname} 已离开 {seat_no} 号位")
                self.players[seat_no] = None
        if not self._has_human_seated_locked() and self._clear_bots_locked():
            notices.append("真人玩家已全部离开，人机已自动退场")
        return notices

    async def _check_betting_complete_locked(self) -> dict[int, dict[str, Any]]:
        in_round_players = [
            p for p in self.players.values() if p is not None and p.in_round
        ]
        if not in_round_players:
            self._cancel_timer()
            self._cancel_bot_tasks()
            self.current_round_id = None
            self.phase = "WAITING"
            notices = [
                "本局无人下注，已返回等待",
                *self._apply_pending_leaves_locked(),
                *self._unready_ineligible_seats_locked(),
            ]
            self.notice = "；".join(notices)
            self._sync_all_afk_ready_timers_locked()
            self._maybe_schedule_auto_start(preserve_notice=True)
            return self._prepare_state_batch_locked()

        if all(p.ante > 0 for p in in_round_players):
            return await self._deal_and_enter_action_locked()
        return self._prepare_state_batch_locked()

    async def _on_betting_timeout(self) -> None:
        batch: dict[int, dict[str, Any]] | None = None
        async with self.lock:
            if self.phase != "BETTING":
                return
            self.last_active_ts = time.time()
            for p in self.players.values():
                if p is not None and p.in_round and p.ante == 0:
                    p.in_round = False
                    if not p.is_bot:
                        p.is_ready = False
                        p.afk_pending_unready = True

            bet_players = [
                p for p in self.players.values() if p is not None and p.in_round and p.ante > 0
            ]
            if not bet_players:
                self._cancel_timer()
                self._cancel_bot_tasks()
                self.current_round_id = None
                self.phase = "WAITING"
                notices = [
                    "下注超时且无人下注，已返回等待",
                    *self._apply_pending_leaves_locked(),
                    *self._unready_ineligible_seats_locked(),
                ]
                self.notice = "；".join(notices)
                self._sync_all_afk_ready_timers_locked()
                self._maybe_schedule_auto_start(preserve_notice=True)
                batch = self._prepare_state_batch_locked()
            else:
                batch = await self._deal_and_enter_action_locked()
        if batch is not None:
            await self._send_prepared_broadcast(batch)

    async def _deal_and_enter_action_locked(self) -> dict[int, dict[str, Any]]:
        if self.dealer is None:
            raise RuntimeError("Dealer must be seated before dealing cards")
        deck = Deck()
        for seat_no in range(1, MAX_PLAYER_SEATS + 1):
            p = self.players[seat_no]
            if p is not None and p.in_round and p.ante > 0:
                p.cards = deck.deal(5)
        self.dealer.cards = deck.deal(5)

        self.phase = "ACTION"
        self.notice = "发牌完成！请各闲家查看手牌与庄家明牌，选择加注(2×底注)或弃牌"
        self._schedule_timer(self.action_timeout, self._on_action_timeout)
        self._schedule_bot_actions_locked()
        return self._prepare_state_batch_locked()

    async def _perform_player_action_locked(
        self,
        player: PlayerSeatState,
        action: str,
    ) -> tuple[
        tuple[str, str] | None,
        dict[int, dict[str, Any]],
        dict[str, Any] | dict[int, dict[str, Any]] | None,
    ]:
        if action == "fold":
            player.action = "fold"
            player.bet = 0
            batch, extra_all = await self._check_action_complete_locked()
            return None, batch, extra_all

        call_bet = player.ante * CALL_BET_MULTIPLIER
        try:
            async with self.session_factory() as db:
                new_balance = await deduct_wager(
                    db=db,
                    user_id=player.user_id,
                    amount=call_bet,
                    min_balance_required=call_bet,
                    biz_type="CALL_BET",
                    remark=f"房间#{self.room_id} 第{self.round_seq}局跟注加注",
                    round_id=self.current_round_id,
                )
        except InsufficientChipsError as exc:
            return ("INSUFFICIENT_CHIPS", str(exc)), {}, None

        player.chips = new_balance
        player.bet = call_bet
        player.action = "call"
        batch, extra_all = await self._check_action_complete_locked()
        return None, batch, extra_all

    async def handle_player_action(self, user_id: int, action: str) -> None:
        if action not in ("call", "fold"):
            await self._send_error(user_id, "INVALID_ACTION", "操作只能是 call 或 fold")
            return

        err: tuple[str, str] | None = None
        batch: dict[int, dict[str, Any]] = {}
        extra_all: dict[str, Any] | dict[int, dict[str, Any]] | None = None
        async with self.lock:
            self.last_active_ts = time.time()
            if self.phase != "ACTION":
                err = ("INVALID_PHASE", "当前不是决策阶段")
            else:
                role, seat_no = self._find_user_role(user_id)
                if role != "player" or seat_no is None:
                    err = ("NOT_PLAYER", "只有闲家可以操作")
                else:
                    player = self.players[seat_no]
                    if player is None or not player.in_round or player.ante <= 0:
                        err = ("NOT_IN_ROUND", "你未参与本局")
                    elif player.action is not None:
                        err = ("ALREADY_ACTED", "你已完成本局决策")
                    else:
                        err, batch, extra_all = await self._perform_player_action_locked(player, action)

        if err is not None:
            await self._send_error(user_id, err[0], err[1])
            return
        await self._send_prepared_broadcast(batch, extra_all)

    async def _check_action_complete_locked(
        self,
    ) -> tuple[dict[int, dict[str, Any]], dict[str, Any] | dict[int, dict[str, Any]] | None]:
        active = [p for p in self.players.values() if p is not None and p.in_round]
        if all(p.action is not None for p in active):
            return await self._settle_and_enter_showdown_locked()
        return self._prepare_state_batch_locked(), None

    async def _on_action_timeout(self) -> None:
        batch: dict[int, dict[str, Any]] | None = None
        extra_all: dict[str, Any] | dict[int, dict[str, Any]] | None = None
        async with self.lock:
            if self.phase != "ACTION":
                return
            self.last_active_ts = time.time()
            for p in self.players.values():
                if p is not None and p.in_round and p.action is None:
                    p.action = "timeout_fold"
                    p.bet = 0
                    if not p.is_bot:
                        p.afk_pending_unready = True
            batch, extra_all = await self._settle_and_enter_showdown_locked()
        if batch is not None or extra_all is not None:
            await self._send_prepared_broadcast(batch or {}, extra_all)

    def _compute_showdown_duration(self, settlement: RoundSettlement) -> float:
        """
        Compute SHOWDOWN display duration so every called player gets a full 2.5s
        seat-by-seat comparison plus dealer reveal and final summary buffer.
        Preserves explicit short/zero delays (<= 1s) used by automated tests.
        """
        if self.showdown_delay <= 1:
            return float(self.showdown_delay)
        called_count = sum(1 for p in settlement.players if p.action == "call")
        has_folds = any(p.action != "call" for p in settlement.players)
        dynamic_seconds = (
            6.5
            + (0.55 if has_folds else 0.0)
            + called_count * 2.5
            + (0.45 if settlement.dealer_capped else 0.0)
        )
        return max(float(self.showdown_delay), round(dynamic_seconds, 2))

    async def _settle_and_enter_showdown_locked(
        self,
    ) -> tuple[dict[int, dict[str, Any]], dict[str, Any] | dict[int, dict[str, Any]] | None]:
        if self.dealer is None:
            raise RuntimeError("Dealer must be seated before settling round")
        self._cancel_timer()

        player_inputs = [
            PlayerHandInput(
                user_id=p.user_id,
                seat_no=p.seat_no,
                cards=list(p.cards),
                ante=p.ante,
                bet=p.bet,
                action=p.action or "timeout_fold",
            )
            for seat_no in range(1, MAX_PLAYER_SEATS + 1)
            if (p := self.players[seat_no]) is not None and p.in_round
        ]

        try:
            async with self.session_factory() as db:
                game_round, settlement, balances = await persist_and_settle_round(
                    db=db,
                    room_id=self.room_id,
                    dealer_user_id=self.dealer.user_id,
                    dealer_cards=self.dealer.cards,
                    player_inputs=player_inputs,
                    round_id=self.current_round_id,
                    max_loss_per_round=self.max_loss_per_round,
                )
        except Exception:
            logger.exception("Round settlement failed in room %s", self.room_id)
            refunds = {
                p.user_id: p.ante + p.bet
                for p in player_inputs
                if p.ante + p.bet > 0
            }
            refunded_balances: dict[int, int] = {}
            try:
                async with self.session_factory() as db:
                    refunded_balances = await refund_wagers(
                        db=db,
                        refunds=refunds,
                        remark=f"房间#{self.room_id} 第{self.round_seq}局结算异常自动退还下注",
                        round_id=self.current_round_id,
                    )
            except Exception:
                logger.exception("Refund after failed settlement also failed in room %s", self.room_id)

            for p in self.players.values():
                if p is not None and p.user_id in refunded_balances:
                    p.chips = refunded_balances[p.user_id]
            await self._reset_after_showdown_locked()
            self.notice = "本局结算异常，已自动退还下注筹码并重置牌桌"
            self._maybe_schedule_auto_start()
            return self._prepare_state_batch_locked(), {
                "type": "error",
                "payload": {
                    "code": "SETTLEMENT_FAILED",
                    "message": "本局结算异常，已自动退还下注筹码",
                },
            }

        self.current_round_id = None
        # Sync authoritative balances into memory
        if self.dealer.user_id in balances:
            self.dealer.chips = balances[self.dealer.user_id]
        for p in self.players.values():
            if p is not None and p.user_id in balances:
                p.chips = balances[p.user_id]

        self.last_settlement = self._format_settlement(game_round.id, settlement)
        self.phase = "SHOWDOWN"

        if settlement.dealer_capped:
            if settlement.hand_capped and settlement.bankroll_capped and self.max_loss_per_round is not None:
                self.notice = (
                    f"摊牌结算：触发单手封顶（上限 {self.max_loss_per_round:,}）且庄家资金不足触发爆仓封顶！盈利已按比例分配"
                )
            elif settlement.cap_reason == "hand_limit" and self.max_loss_per_round is not None:
                self.notice = (
                    f"摊牌结算：触发房间单手封顶（每名闲家单局盈利上限 {self.max_loss_per_round:,}）"
                )
            else:
                self.notice = "摊牌结算：庄家筹码不足触发爆仓封顶！盈利已按比例分配"
        elif not settlement.dealer_qualified:
            self.notice = f"摊牌结算：庄家牌型「{settlement.dealer_eval.label_zh}」不够格 (< A-K)，闲家底注赢 1:1、加注退还"
        else:
            self.notice = f"摊牌结算：庄家牌型「{settlement.dealer_eval.label_zh}」（够格）"

        showdown_duration = self._compute_showdown_duration(settlement)
        self._schedule_timer(showdown_duration, self._on_showdown_timeout)
        self._schedule_bot_showdown_reactions_locked(settlement)
        batch = self._prepare_state_batch_locked()
        extra_batch = self._prepare_round_settled_batch_locked()
        return batch, extra_batch

    async def _on_showdown_timeout(self) -> None:
        batch: dict[int, dict[str, Any]] | None = None
        async with self.lock:
            if self.phase != "SHOWDOWN":
                return
            self.last_active_ts = time.time()
            batch = await self._reset_after_showdown_locked()
        if batch is not None:
            await self._send_prepared_broadcast(batch)

    async def _reset_after_showdown_locked(
        self,
        *,
        schedule_auto_start: bool = True,
    ) -> dict[int, dict[str, Any]]:
        self._cancel_timer()
        self._cancel_bot_tasks()
        self.current_round_id = None
        notices: list[str] = []

        if self.dealer is not None:
            self.dealer.cards = []
            if self.dealer.leave_after_round:
                self._cancel_disconnect_timer(self.dealer.user_id)
                notices.append(f"庄家 {self.dealer.nickname} 已离座下庄")
                self.dealer = None
            elif not self.dealer.is_bot and self.dealer.chips < self.dealer_min_chips:
                self._cancel_disconnect_timer(self.dealer.user_id)
                notices.append(
                    f"庄家 {self.dealer.nickname} 余额 {self.dealer.chips} 低于上庄门槛 {self.dealer_min_chips}，已自动下庄"
                )
                self.dealer = None

        for seat_no in range(1, MAX_PLAYER_SEATS + 1):
            p = self.players[seat_no]
            if p is None:
                continue
            if p.leave_after_round:
                self._cancel_disconnect_timer(p.user_id)
                notices.append(f"{p.nickname} 已离开 {seat_no} 号位")
                self.players[seat_no] = None
            else:
                p.in_round = False
                p.ante = 0
                p.bet = 0
                p.action = None
                p.cards = []

        self.phase = "WAITING"
        if not self._has_human_seated_locked() and self._clear_bots_locked():
            notices.append("真人玩家已全部离开，人机已自动退场")
        else:
            if self.dealer is not None and self.dealer.is_bot:
                bot_min, _ = self._bot_dealer_chip_thresholds()
                if self.dealer.chips < bot_min:
                    async with self.session_factory() as db:
                        self.dealer.chips = await self._ensure_bot_dealer_chips(db)
            notices.extend(self._unready_ineligible_seats_locked())
        self.notice = "；".join(notices) if notices else "准备下一局"
        self._sync_all_afk_ready_timers_locked()
        if schedule_auto_start:
            self._maybe_schedule_auto_start(preserve_notice=bool(notices))
        return self._prepare_state_batch_locked()

    def _format_settlement(self, round_id: int, s: RoundSettlement) -> dict[str, Any]:
        return {
            "round_id": round_id,
            "dealer_user_id": s.dealer_user_id,
            "dealer_cards": s.dealer_cards,
            "dealer_hand_rank_zh": s.dealer_eval.label_zh,
            "dealer_hand_rank_en": s.dealer_eval.label_en,
            "dealer_qualified": s.dealer_qualified,
            "dealer_capped": s.dealer_capped,
            "cap_reason": s.cap_reason,
            "hand_capped": s.hand_capped,
            "bankroll_capped": s.bankroll_capped,
            "dealer_chips_before": s.dealer_chips_before,
            "collected_from_losers": s.collected_from_losers,
            "dealer_payout_pool": s.dealer_payout_pool,
            "total_expected_profit": s.total_expected_profit,
            "total_paid_profit": s.total_paid_profit,
            "dealer_net_profit": s.dealer_net_profit,
            "dealer_chips_after": s.dealer_chips_after,
            "players": [
                {
                    "user_id": p.user_id,
                    "seat_no": p.seat_no,
                    "cards": p.cards,
                    "ante": p.ante,
                    "bet": p.bet,
                    "action": p.action,
                    "hand_rank_zh": p.hand_rank_zh,
                    "result_code": p.result_code,
                    "return_principal": p.return_principal,
                    "expected_profit": p.expected_profit,
                    "actual_profit": p.actual_profit,
                    "total_return": p.total_return,
                    "net_profit": p.net_profit,
                }
                for p in s.players
            ],
        }

    def _serialize_settlement_for_user(self, viewer_user_id: int) -> dict[str, Any] | None:
        """Mask folded opponents' mucked hole cards & hand rank while preserving viewer's own cards."""
        if self.last_settlement is None:
            return None
        masked_players: list[dict[str, Any]] = []
        for p in self.last_settlement.get("players", []):
            if p.get("action") == "call" or p.get("user_id") == viewer_user_id:
                masked_players.append(dict(p))
            else:
                masked_players.append(
                    {
                        **p,
                        "cards": [],
                        "hand_rank_zh": "已盖牌",
                    }
                )
        return {
            **self.last_settlement,
            "players": masked_players,
        }

    def serialize_for_user(self, viewer_user_id: int) -> dict[str, Any]:
        """Serialize full table state with strict per-viewer card masking."""
        # Dealer cards masking: in ACTION everyone (even dealer) sees only 1 face-up card!
        dealer_data: dict[str, Any] | None = None
        if self.dealer is not None:
            if self.phase == "SHOWDOWN" and len(self.dealer.cards) == 5:
                visible_dealer_cards: list[str | None] = list(self.dealer.cards)
            elif self.phase == "ACTION" and len(self.dealer.cards) == 5:
                visible_dealer_cards = [self.dealer.cards[0], None, None, None, None]
            else:
                visible_dealer_cards = []

            dealer_data = {
                "seat_no": 0,
                "user_id": self.dealer.user_id,
                "username": self.dealer.username,
                "nickname": self.dealer.nickname,
                "chips": self.dealer.chips,
                "is_ready": self.dealer.is_ready,
                "is_bot": self.dealer.is_bot,
                "leave_after_round": self.dealer.leave_after_round,
                "online": True
                if self.dealer.is_bot
                else self.broadcaster.is_user_connected(self.room_id, self.dealer.user_id),
                "cards": visible_dealer_cards,
            }

        players_data: list[dict[str, Any] | None] = []
        my_hand_hint: str | None = None
        for seat_no in range(1, MAX_PLAYER_SEATS + 1):
            p = self.players[seat_no]
            if p is None:
                players_data.append(None)
                continue

            is_self = p.user_id == viewer_user_id
            visible_cards: list[str | None] = []
            if len(p.cards) == 5:
                if is_self:
                    visible_cards = list(p.cards)
                    my_hand_hint = evaluate_hand(p.cards).label_zh
                elif self.phase == "SHOWDOWN" and p.action == "call":
                    visible_cards = list(p.cards)
                else:
                    visible_cards = [None, None, None, None, None]

            players_data.append(
                {
                    "seat_no": p.seat_no,
                    "user_id": p.user_id,
                    "username": p.username,
                    "nickname": p.nickname,
                    "chips": p.chips,
                    "is_ready": p.is_ready,
                    "is_bot": p.is_bot,
                    "bot_persona": p.bot_persona,
                    "bot_persona_label": p.bot_persona_label,
                    "in_round": p.in_round,
                    "leave_after_round": p.leave_after_round,
                    "online": True
                    if p.is_bot
                    else self.broadcaster.is_user_connected(self.room_id, p.user_id),
                    "ante": p.ante,
                    "bet": p.bet,
                    "action": p.action,
                    "cards": visible_cards,
                }
            )

        my_role, my_seat_no = self._find_user_role(viewer_user_id)
        return {
            "room_id": self.room_id,
            "room_name": self.room_name,
            "phase": self.phase,
            "round_seq": self.round_seq,
            "deadline_ts": self.deadline_ts,
            "server_now_ts": time.time(),
            "notice": self.notice,
            "my_role": my_role,
            "my_seat_no": my_seat_no,
            "my_hand_hint": my_hand_hint,
            "created_by": self.created_by,
            "is_room_owner": self.created_by is not None and viewer_user_id == self.created_by,
            "rules": build_rules_payload(
                min_ante=self.min_ante,
                max_ante=self.max_ante,
                dealer_min_chips=self.dealer_min_chips,
                max_loss_per_round=self.max_loss_per_round,
                betting_timeout_seconds=self.betting_timeout,
                action_timeout_seconds=self.action_timeout,
            ),
            "dealer": dealer_data,
            "players": players_data,
            "last_settlement": self._serialize_settlement_for_user(viewer_user_id),
        }

    def get_admin_snapshot(
        self,
        *,
        expose_live_cards: bool | None = None,
    ) -> dict[str, Any]:
        """
        Serialize live table state for the admin console.
        Anti-cheat default (`ADMIN_EXPOSE_LIVE_CARDS=False`): masks face-down hole cards
        and live hand evaluations during unsettled ACTION phase (dealer shows 1 up-card + 4 None,
        players show 5 None). Full cards are revealed after SHOWDOWN or when explicitly opted in.
        """
        allow_expose = (
            settings.ADMIN_EXPOSE_LIVE_CARDS
            if expose_live_cards is None
            else bool(expose_live_cards)
        )
        can_reveal_all = self.phase == "SHOWDOWN" or allow_expose

        dealer_data: dict[str, Any] | None = None
        if self.dealer is not None:
            visible_dealer_cards: list[str | None] = []
            dealer_hand_rank: str | None = None
            dealer_qualified: bool | None = None
            if len(self.dealer.cards) == 5:
                if can_reveal_all:
                    visible_dealer_cards = list(self.dealer.cards)
                    dealer_eval = evaluate_hand(self.dealer.cards)
                    dealer_hand_rank = dealer_eval.label_zh
                    dealer_qualified = is_dealer_qualified(dealer_eval)
                elif self.phase == "ACTION":
                    visible_dealer_cards = [self.dealer.cards[0], None, None, None, None]

            dealer_data = {
                "seat_no": 0,
                "user_id": self.dealer.user_id,
                "username": self.dealer.username,
                "nickname": self.dealer.nickname,
                "chips": self.dealer.chips,
                "is_ready": self.dealer.is_ready,
                "is_bot": self.dealer.is_bot,
                "leave_after_round": self.dealer.leave_after_round,
                "online": True
                if self.dealer.is_bot
                else self.broadcaster.is_user_connected(self.room_id, self.dealer.user_id),
                "cards": visible_dealer_cards,
                "hand_rank": dealer_hand_rank,
                "qualified": dealer_qualified,
            }

        players_data: list[dict[str, Any] | None] = []
        for seat_no in range(1, MAX_PLAYER_SEATS + 1):
            p = self.players[seat_no]
            if p is None:
                players_data.append(None)
                continue

            visible_cards: list[str | None] = []
            player_hand_rank: str | None = None
            if len(p.cards) == 5:
                if can_reveal_all:
                    visible_cards = list(p.cards)
                    player_hand_rank = evaluate_hand(p.cards).label_zh
                elif self.phase == "ACTION":
                    visible_cards = [None, None, None, None, None]

            players_data.append(
                {
                    "seat_no": p.seat_no,
                    "user_id": p.user_id,
                    "username": p.username,
                    "nickname": p.nickname,
                    "chips": p.chips,
                    "is_ready": p.is_ready,
                    "is_bot": p.is_bot,
                    "bot_persona": p.bot_persona,
                    "bot_persona_label": p.bot_persona_label,
                    "in_round": p.in_round,
                    "leave_after_round": p.leave_after_round,
                    "online": True
                    if p.is_bot
                    else self.broadcaster.is_user_connected(self.room_id, p.user_id),
                    "ante": p.ante,
                    "bet": p.bet,
                    "action": p.action,
                    "cards": visible_cards,
                    "hand_rank": player_hand_rank,
                }
            )

        return {
            "room_id": self.room_id,
            "room_name": self.room_name,
            "phase": self.phase,
            "round_seq": self.round_seq,
            "current_round_id": self.current_round_id,
            "deadline_ts": self.deadline_ts,
            "server_now_ts": time.time(),
            "notice": self.notice,
            "closed": self.closed,
            "created_by": self.created_by,
            "min_ante": self.min_ante,
            "max_ante": self.max_ante,
            "dealer_min_chips": self.dealer_min_chips,
            "max_loss_per_round": self.max_loss_per_round,
            "betting_timeout_seconds": int(self.betting_timeout),
            "live_cards_masked": not allow_expose,
            "online_connections": self.broadcaster.get_room_connection_count(self.room_id),
            "online_user_ids": sorted(self.broadcaster.get_room_user_ids(self.room_id)),
            "dealer": dealer_data,
            "players": players_data,
            "last_settlement": self.last_settlement,
        }

    async def _sync_room_config_locked(
        self,
        *,
        name: str | None = None,
        min_ante: int | None = None,
        max_ante: int | None = None,
        dealer_min_chips: int | None = None,
        max_loss_per_round: Any = _UNSET,
        betting_timeout_seconds: int | None = None,
        commit_update: Callable[[], Awaitable[Any]] | None = None,
    ) -> tuple[dict[int, dict[str, Any]], bool, Any]:
        if self.closed:
            raise AdminConflictError("房间已关闭，无法修改配置")

        rules_changed = (
            (min_ante is not None and min_ante != self.min_ante)
            or (max_ante is not None and max_ante != self.max_ante)
            or (dealer_min_chips is not None and dealer_min_chips != self.dealer_min_chips)
            or (max_loss_per_round is not _UNSET and max_loss_per_round != self.max_loss_per_round)
            or (betting_timeout_seconds is not None and betting_timeout_seconds != self.betting_timeout)
        )
        if self.phase != "WAITING" and rules_changed:
            raise AdminConflictError("牌局进行中，无法修改注额、上庄门槛、下注时间或单局止损封顶，请等待本局结束或先中止牌局")

        db_result = None
        if commit_update is not None:
            db_result = await commit_update()

        if name is not None:
            self.room_name = name
        if min_ante is not None:
            self.min_ante = min_ante
        if max_ante is not None:
            self.max_ante = max_ante
        if dealer_min_chips is not None:
            self.dealer_min_chips = dealer_min_chips
        if max_loss_per_round is not _UNSET:
            self.max_loss_per_round = max_loss_per_round
        if betting_timeout_seconds is not None:
            self.betting_timeout = betting_timeout_seconds

        dealer_auto_stood_down = False
        if self.phase == "WAITING":
            min_player_chips = self._min_player_chips_required()
            for p in self.players.values():
                if p is not None and not p.is_bot and p.chips < min_player_chips:
                    p.is_ready = False
            if (
                self.dealer is not None
                and not self.dealer.is_bot
                and self.dealer.chips < self.dealer_min_chips
            ):
                d_name = self.dealer.nickname
                self._cancel_disconnect_timer(self.dealer.user_id)
                self.dealer = None
                self._cancel_timer()
                dealer_auto_stood_down = True
                self.notice = f"房间上庄门槛调整为 {self.dealer_min_chips}，庄家 {d_name} 筹码不足已自动下庄"
                if not self._has_human_seated_locked() and self._clear_bots_locked():
                    self.notice = "真人玩家已全部离开，人机已自动退场"
            else:
                self._maybe_schedule_auto_start()

        self.last_active_ts = time.time()
        batch = self._prepare_state_batch_locked()
        return batch, dealer_auto_stood_down, db_result

    async def sync_room_config(
        self,
        *,
        name: str | None = None,
        min_ante: int | None = None,
        max_ante: int | None = None,
        dealer_min_chips: int | None = None,
        max_loss_per_round: Any = _UNSET,
        betting_timeout_seconds: int | None = None,
        commit_update: Callable[[], Awaitable[Any]] | None = None,
    ) -> dict[str, Any]:
        async with self.lock:
            batch, dealer_auto_stood_down, db_result = await self._sync_room_config_locked(
                name=name,
                min_ante=min_ante,
                max_ante=max_ante,
                dealer_min_chips=dealer_min_chips,
                max_loss_per_round=max_loss_per_round,
                betting_timeout_seconds=betting_timeout_seconds,
                commit_update=commit_update,
            )
        if batch:
            await self._send_prepared_broadcast(batch)
        return {
            "room_id": self.room_id,
            "dealer_auto_stood_down": dealer_auto_stood_down,
            "result": db_result,
        }

    async def _sync_user_relief_chips_locked(
        self,
        user_id: int,
        *,
        apply_db_claim: Callable[[], Awaitable[tuple[int, Any]]],
    ) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
        if self.is_user_in_active_round(user_id):
            raise AdminConflictError("当前正在牌局进行中，请等待本局结算后再领取救济金")

        resolved_chips, extra_result = await apply_db_claim()
        role, seat_no = self._find_user_role(user_id)
        batch: dict[int, dict[str, Any]] = {}
        if role == "dealer" and self.dealer is not None:
            self.dealer.chips = resolved_chips
            batch = self._prepare_state_batch_locked()
        elif role == "player" and seat_no is not None and self.players[seat_no] is not None:
            player = self.players[seat_no]
            assert player is not None
            player.chips = resolved_chips
            batch = self._prepare_state_batch_locked()

        return batch, {
            "room_id": self.room_id,
            "was_seated": role is not None,
            "chips": resolved_chips,
            "result": extra_result,
        }

    async def _admin_sync_user_chips_locked(
        self,
        user_id: int,
        new_chips: int | None = None,
        *,
        apply_db_adjust: Callable[[], Awaitable[tuple[int, Any]]] | None = None,
    ) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
        role, seat_no = self._find_user_role(user_id)
        if role is not None and self.phase != "WAITING":
            raise AdminConflictError("玩家当前正在牌局进行中，暂不可调整筹码")

        extra_result: Any = None
        if apply_db_adjust is not None:
            resolved_chips, extra_result = await apply_db_adjust()
        elif new_chips is not None:
            resolved_chips = new_chips
        else:
            raise ValueError("必须提供 new_chips 或 apply_db_adjust")

        dealer_auto_stood_down = False
        batch: dict[int, dict[str, Any]] = {}
        if role == "dealer" and self.dealer is not None:
            self.dealer.chips = resolved_chips
            if not self.dealer.is_bot and self.dealer.chips < self.dealer_min_chips:
                d_name = self.dealer.nickname
                self._cancel_disconnect_timer(self.dealer.user_id)
                self.dealer = None
                self._cancel_timer()
                dealer_auto_stood_down = True
                self.notice = f"管理员调账后，庄家 {d_name} 筹码不足 {self.dealer_min_chips}，已自动下庄"
                if not self._has_human_seated_locked() and self._clear_bots_locked():
                    self.notice = "真人玩家已全部离开，人机已自动退场"
            else:
                self._maybe_schedule_auto_start()
            batch = self._prepare_state_batch_locked()
        elif role == "player" and seat_no is not None and self.players[seat_no] is not None:
            player = self.players[seat_no]
            assert player is not None
            player.chips = resolved_chips
            if not player.is_bot and player.chips < self._min_player_chips_required():
                player.is_ready = False
            self._maybe_schedule_auto_start()
            batch = self._prepare_state_batch_locked()

        return batch, {
            "room_id": self.room_id,
            "was_seated": role is not None,
            "role": role,
            "seat_no": seat_no,
            "chips": resolved_chips,
            "dealer_auto_stood_down": dealer_auto_stood_down,
            "result": extra_result,
        }

    async def admin_sync_user_chips(
        self,
        user_id: int,
        new_chips: int | None = None,
        *,
        apply_db_adjust: Callable[[], Awaitable[tuple[int, Any]]] | None = None,
    ) -> dict[str, Any]:
        async with self.lock:
            batch, info = await self._admin_sync_user_chips_locked(
                user_id,
                new_chips=new_chips,
                apply_db_adjust=apply_db_adjust,
            )
        if batch:
            await self._send_prepared_broadcast(batch)
        return info

    async def _admin_handle_user_banned_locked(
        self,
        user_id: int,
    ) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
        batch: dict[int, dict[str, Any]] = {}
        action_taken = "none"
        role, seat_no = self._find_user_role(user_id)
        if role is None:
            return batch, {
                "was_seated": False,
                "room_id": self.room_id,
                "role": None,
                "seat_no": None,
                "action": "none",
            }

        self.last_active_ts = time.time()
        self._cancel_disconnect_timer(user_id)
        self._cancel_afk_ready_timer(user_id)

        if role == "dealer" and self.dealer is not None:
            if self.phase == "WAITING":
                name = self.dealer.nickname
                self.dealer = None
                self._cancel_timer()
                self.notice = f"庄家 {name} 已被管理员封禁并移出座位"
                if not self._has_human_seated_locked() and self._clear_bots_locked():
                    self.notice = "真人玩家已全部离开，人机已自动退场"
                action_taken = "removed_immediately"
            else:
                self.dealer.leave_after_round = True
                self.notice = f"庄家 {self.dealer.nickname} 已被封禁，将在本局结算后自动下庄"
                action_taken = "leave_after_round"
            batch = self._prepare_state_batch_locked()
        elif role == "player" and seat_no is not None and self.players[seat_no] is not None:
            player = self.players[seat_no]
            assert player is not None
            if self.phase == "WAITING" or not player.in_round or (
                self.phase == "BETTING" and player.ante == 0
            ):
                name = player.nickname
                self.players[seat_no] = None
                self.notice = f"{name} 已被管理员封禁并移出 {seat_no} 号位"
                if self.phase == "WAITING":
                    if not self._has_human_seated_locked() and self._clear_bots_locked():
                        self.notice = "真人玩家已全部离开，人机已自动退场"
                    else:
                        self._maybe_schedule_auto_start()
                    batch = self._prepare_state_batch_locked()
                elif self.phase == "BETTING":
                    batch = await self._check_betting_complete_locked()
                else:
                    batch = self._prepare_state_batch_locked()
                action_taken = "removed_immediately"
            else:
                player.leave_after_round = True
                self.notice = f"{player.nickname} 已被封禁，将在本局结束后离座"
                batch = self._prepare_state_batch_locked()
                action_taken = "leave_after_round"

        return batch, {
            "was_seated": True,
            "room_id": self.room_id,
            "role": role,
            "seat_no": seat_no,
            "action": action_taken,
        }

    async def admin_handle_user_banned(self, user_id: int) -> dict[str, Any]:
        async with self.lock:
            batch, result = await self._admin_handle_user_banned_locked(user_id)
        if batch:
            await self._send_prepared_broadcast(batch)
        return result

    async def admin_abort_round(self, reason: str = "管理员中止本局") -> dict[str, Any]:
        cleaned_reason = reason.strip() or "管理员中止本局"
        batch: dict[int, dict[str, Any]] = {}
        extra_all: dict[str, Any] | None = None

        async with self.lock:
            if self.closed:
                raise AdminConflictError("房间已关闭")
            if self.phase == "WAITING":
                raise AdminConflictError("当前房间处于等待阶段，没有进行中的牌局")
            if self.phase == "SHOWDOWN":
                raise AdminConflictError("本局已完成结算，正在展示结果，无需中止退注")

            self.last_active_ts = time.time()
            aborted_phase = self.phase
            aborted_round_id = self.current_round_id
            self._cancel_timer()
            self._cancel_bot_tasks()

            refunds: dict[int, int] = {}
            for p in self.players.values():
                if p is not None and (p.ante > 0 or p.bet > 0):
                    refunds[p.user_id] = refunds.get(p.user_id, 0) + (p.ante + p.bet)

            refunded_balances: dict[int, int] = {}
            if refunds or aborted_round_id is not None:
                async with self.session_factory() as db:
                    refunded_balances = await refund_wagers(
                        db=db,
                        refunds=refunds,
                        remark=f"管理员中止房间#{self.room_id} 第{self.round_seq}局退还下注：{cleaned_reason}"[:255],
                        round_id=aborted_round_id,
                    )

            for p in self.players.values():
                if p is not None and p.user_id in refunded_balances:
                    p.chips = refunded_balances[p.user_id]

            await self._reset_after_showdown_locked(schedule_auto_start=False)
            # Keep table paused in WAITING after admin intervention until humans re-ready/start
            if self.dealer is not None and not self.dealer.is_bot:
                self.dealer.is_ready = False
                self._cancel_afk_ready_timer(self.dealer.user_id)
            for p in self.players.values():
                if p is not None and not p.is_bot:
                    p.is_ready = False
                    self._cancel_afk_ready_timer(p.user_id)
            self._cancel_timer()
            self.notice = f"管理员已中止本局并退还下注：{cleaned_reason}（请重新准备后开始下一局）"
            batch = self._prepare_state_batch_locked()
            extra_all = {
                "type": "error",
                "payload": {
                    "code": "ROUND_ABORTED",
                    "message": f"管理员已中止本局，所有下注已退还：{cleaned_reason}",
                },
            }

        await self._send_prepared_broadcast(batch, extra_all)
        return {
            "room_id": self.room_id,
            "aborted_phase": aborted_phase,
            "aborted_round_id": aborted_round_id,
            "refunded_users": refunds,
            "total_refunded": sum(refunds.values()),
        }

    async def setup_practice_bots(self, bot_players: int = 1) -> None:
        """
        Pre-configure an idle WAITING practice room with an AI dealer and 0..3 AI players
        in seats 2..(1 + bot_players), reserving seat 1 for the human player.
        """
        clamped_bots = max(0, min(3, bot_players))
        bot_min_dealer, bot_target_dealer = self._bot_dealer_chip_thresholds()
        bot_min_player = max(self.min_ante * 10, 1000)
        bot_target_player = max(self.min_ante * 50, 10000)

        async with self.session_factory() as db:
            dealer_bot = await get_or_create_bot_user(
                db,
                username=f"bot_dealer_{self.room_id}",
                nickname="AI 荷官",
                min_chips=bot_min_dealer,
                target_chips=bot_target_dealer,
            )
            player_bots: list[tuple[int, User, Any]] = []
            for idx in range(clamped_bots):
                seat_no = idx + 2
                persona = get_bot_persona_for_seat(seat_no)
                p_bot = await get_or_create_bot_user(
                    db,
                    username=f"bot_player_{self.room_id}_{seat_no}",
                    nickname=f"{persona.nickname_prefix}({seat_no}号)",
                    min_chips=bot_min_player,
                    target_chips=bot_target_player,
                )
                player_bots.append((seat_no, p_bot, persona))

        batch: dict[int, dict[str, Any]] = {}
        async with self.lock:
            if self.closed or self.phase != "WAITING":
                return
            self.last_active_ts = time.time()
            if self.dealer is None:
                self.dealer = DealerSeatState(
                    user_id=dealer_bot.id,
                    username=dealer_bot.username,
                    nickname=dealer_bot.nickname,
                    chips=dealer_bot.chips,
                    is_ready=True,
                    is_bot=True,
                )
            # Clear existing bot players in seats 2..6 so requested bot_players count matches cleanly
            for s in range(2, MAX_PLAYER_SEATS + 1):
                existing = self.players[s]
                if existing is not None and existing.is_bot:
                    self.players[s] = None
            for seat_no, p_bot, persona in player_bots:
                if self.players[seat_no] is None:
                    self.players[seat_no] = PlayerSeatState(
                        seat_no=seat_no,
                        user_id=p_bot.id,
                        username=p_bot.username,
                        nickname=f"{persona.nickname_prefix}({seat_no}号)",
                        chips=p_bot.chips,
                        is_ready=True,
                        is_bot=True,
                        bot_persona=persona.key,
                        bot_persona_label=persona.label,
                        in_round=False,
                    )
            self.notice = "AI 荷官已就位，入座即可自动开始单人练习！"
            self._maybe_schedule_auto_start()
            batch = self._prepare_state_batch_locked()
        if batch:
            await self._send_prepared_broadcast(batch)

    async def sync_user_identity(self, user_id: int, username: str, nickname: str) -> None:
        batch: dict[int, dict[str, Any]] = {}
        async with self.lock:
            changed = False
            if self.dealer is not None and self.dealer.user_id == user_id:
                self.dealer.username = username
                self.dealer.nickname = nickname
                changed = True
            for p in self.players.values():
                if p is not None and p.user_id == user_id:
                    p.username = username
                    p.nickname = nickname
                    changed = True
            if changed:
                batch = self._prepare_state_batch_locked()
        if batch:
            await self._send_prepared_broadcast(batch)

    async def admin_kick_user(
        self,
        user_id: int,
        reason: str = "管理员将你移出房间",
        *,
        error_code: str = "ADMIN_KICKED",
        actor_label: str = "管理员",
    ) -> dict[str, Any]:
        cleaned_reason = reason.strip() or f"{actor_label}将你移出房间"
        role: str | None = None
        seat_no: int | None = None

        async with self.lock:
            if self.closed:
                raise AdminConflictError("房间已关闭")

            role, seat_no = self._find_user_role(user_id)
            is_connected = self.broadcaster.is_user_connected(self.room_id, user_id)
            if role is None and not is_connected:
                raise AdminNotFoundError("该用户当前不在此房间中")

            if role is not None and self.phase != "WAITING":
                raise AdminConflictError("牌局进行中，无法踢出已入座玩家，请先等待本局结束")

            self.last_active_ts = time.time()
            self._cancel_disconnect_timer(user_id)
            self._cancel_afk_ready_timer(user_id)
            if self._empty_table_host_id == user_id:
                self._empty_table_host_id = None

            if role == "dealer" and self.dealer is not None:
                name = self.dealer.nickname
                self.dealer = None
                self._cancel_timer()
                self.notice = f"{actor_label}已将庄家 {name} 移出房间"
                if not self._has_human_seated_locked() and self._clear_bots_locked():
                    self.notice = "真人玩家已全部离开，人机已自动退场"
            elif role == "player" and seat_no is not None and self.players[seat_no] is not None:
                name = self.players[seat_no].nickname  # type: ignore[union-attr]
                self.players[seat_no] = None
                self.notice = f"{actor_label}已将 {name} 移出 {seat_no} 号位"
                if not self._has_human_seated_locked() and self._clear_bots_locked():
                    self.notice = "真人玩家已全部离开，人机已自动退场"
                else:
                    self._maybe_schedule_auto_start()

        await self.broadcaster.send_to_user(
            self.room_id,
            user_id,
            {
                "type": "error",
                "payload": {"code": error_code, "message": cleaned_reason},
            },
        )
        disconnected_count = await self.broadcaster.disconnect_user_in_room(
            self.room_id,
            user_id,
            code=4003,
            reason=cleaned_reason,
        )
        await self.broadcast_state()

        return {
            "room_id": self.room_id,
            "user_id": user_id,
            "was_seated": role is not None,
            "role": role,
            "seat_no": seat_no,
            "disconnected_connections": disconnected_count,
        }
