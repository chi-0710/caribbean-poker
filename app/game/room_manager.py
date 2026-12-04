import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.database import AsyncSessionLocal
from app.game.broadcaster import Broadcaster, InMemoryBroadcaster
from app.game.table_engine import _UNSET, AdminConflictError, AdminNotFoundError, TableEngine
from app.models.game import GameRound
from app.models.room import Room
from app.services.ledger_service import refund_wagers

logger = logging.getLogger(__name__)


def _to_utc_timestamp(dt: datetime | None) -> float:
    if dt is None:
        return 0.0
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).timestamp()
    return dt.astimezone(timezone.utc).timestamp()


class RoomCloseConflictError(Exception):
    """Raised when a room cannot be closed because players are seated or a round is active."""


class RoomManager:
    """Manages active TableEngine instances and their WebSocket broadcaster."""

    def __init__(
        self,
        broadcaster: Broadcaster | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self.broadcaster: Broadcaster = broadcaster or InMemoryBroadcaster()
        self.session_factory = session_factory or AsyncSessionLocal
        self._tables: dict[int, TableEngine] = {}
        self._lock = asyncio.Lock()
        self._seat_lock = asyncio.Lock()

    def find_user_seated_room(
        self,
        user_id: int,
        exclude_room_id: int | None = None,
    ) -> int | None:
        for rid, tbl in self._tables.items():
            if exclude_room_id is not None and rid == exclude_room_id:
                continue
            if tbl.has_user(user_id):
                return rid
        return None

    def is_user_in_active_round(self, user_id: int) -> bool:
        for tbl in list(self._tables.values()):
            if tbl.is_user_in_active_round(user_id):
                return True
        return False

    async def sync_user_relief_chips(
        self,
        user_id: int,
        apply_db_claim: Callable[[], Awaitable[tuple[int, Any]]],
    ) -> dict[str, Any]:
        """
        Coordinate bankruptcy relief claim with any table where the user is seated.
        Blocks claiming while actively participating in an unsettled round, and syncs
        the updated chip balance to any seated WAITING/spectating seat immediately.
        """
        batch: dict[int, dict[str, Any]] = {}
        table_ref: TableEngine | None = None

        async with self._seat_lock:
            seated_table: TableEngine | None = None
            for tbl in list(self._tables.values()):
                if tbl.has_user(user_id):
                    seated_table = tbl
                    break

            if seated_table is not None:
                async with seated_table.lock:
                    batch, info = await seated_table._sync_user_relief_chips_locked(
                        user_id,
                        apply_db_claim=apply_db_claim,
                    )
                    table_ref = seated_table
            else:
                resolved_chips, extra_result = await apply_db_claim()
                info = {
                    "room_id": None,
                    "was_seated": False,
                    "chips": resolved_chips,
                    "result": extra_result,
                }

        if table_ref is not None and batch:
            await table_ref._send_prepared_broadcast(batch)
        return info

    def get_user_seated_room_info(
        self,
        user_id: int,
        exclude_room_id: int | None = None,
    ) -> dict[str, Any] | None:
        for rid, tbl in self._tables.items():
            if exclude_room_id is not None and rid == exclude_room_id:
                continue
            if tbl.has_user(user_id):
                return {
                    "room_id": rid,
                    "room_name": tbl.room_name,
                    "phase": tbl.phase,
                    "can_force_leave": tbl.can_user_leave_immediately_locked(user_id),
                }
        return None

    async def get_or_create_table(self, room: Room) -> TableEngine:
        async with self._lock:
            table = self._tables.get(room.id)
            if table is None:
                table = TableEngine(
                    room_id=room.id,
                    room_name=room.name,
                    min_ante=room.min_ante,
                    max_ante=room.max_ante,
                    dealer_min_chips=room.dealer_min_chips,
                    max_loss_per_round=room.max_loss_per_round,
                    betting_timeout=room.betting_timeout_seconds,
                    broadcaster=self.broadcaster,
                    session_factory=self.session_factory,
                    user_seat_checker=self.find_user_seated_room,
                    user_seat_info_getter=self.get_user_seated_room_info,
                    global_seat_lock=self._seat_lock,
                    created_by=room.created_by,
                )
                self._tables[room.id] = table
            return table

    async def transfer_seat(
        self,
        user_id: int,
        target_table: TableEngine,
        *,
        target_action: str,
        target_seat_no: int = 0,
    ) -> bool:
        """
        Atomically leave an idle/safe seat in another room and sit down in target_table.
        Lock order: _seat_lock -> min(room_id).lock -> max(room_id).lock (deadlock-free).
        Validates both tables BEFORE mutating either, so failed target validation never leaves
        the user unseated from their original room.
        """
        if target_action == "sit_player" and (target_seat_no < 1 or target_seat_no > 6):
            await target_table._send_error(user_id, "INVALID_SEAT", "座位号必须在 1 到 6 之间")
            return False
        if target_action not in ("sit_dealer", "sit_player"):
            await target_table._send_error(user_id, "INVALID_ACTION", "不支持的换座操作")
            return False

        err: tuple[str, str] | None = None
        err_extra: dict[str, Any] | None = None
        old_table_ref: TableEngine | None = None
        old_batch: dict[int, dict[str, Any]] | None = None
        old_extra: dict[str, Any] | None = None
        new_batch: dict[int, dict[str, Any]] = {}

        async with self._seat_lock:
            old_room_id = self.find_user_seated_room(user_id, exclude_room_id=target_table.room_id)
            old_table = self._tables.get(old_room_id) if old_room_id is not None else None

            if old_table is None:
                # No longer seated in any other room; fall back to normal sit under target lock
                async with target_table.lock:
                    user = await target_table._load_user(user_id)
                    if user is None:
                        err = ("USER_NOT_FOUND", "用户不存在")
                    else:
                        err = (
                            target_table._validate_sit_dealer_locked(user)
                            if target_action == "sit_dealer"
                            else target_table._validate_sit_player_locked(user, target_seat_no)
                        )
                        if err is None:
                            new_batch = (
                                target_table._commit_sit_dealer_locked(user)
                                if target_action == "sit_dealer"
                                else await target_table._commit_sit_player_locked(user, target_seat_no)
                            )
            else:
                first_tbl, second_tbl = (
                    (old_table, target_table)
                    if old_table.room_id < target_table.room_id
                    else (target_table, old_table)
                )
                async with first_tbl.lock:
                    async with second_tbl.lock:
                        still_in_old = old_table.has_user(user_id)
                        if still_in_old and not old_table.can_user_leave_immediately_locked(user_id):
                            err = (
                                "CANNOT_FORCE_LEAVE_OTHER_ROOM",
                                f"你在房间 #{old_table.room_id}「{old_table.room_name}」有进行中的牌局，本局结束后才能换房",
                            )
                            err_extra = {
                                "other_room_id": old_table.room_id,
                                "other_room_name": old_table.room_name,
                                "other_room_phase": old_table.phase,
                                "can_force_leave": False,
                                "target_action": target_action,
                                "target_seat_no": target_seat_no if target_action == "sit_player" else None,
                            }
                        else:
                            user = await target_table._load_user(user_id)
                            if user is None:
                                err = ("USER_NOT_FOUND", "用户不存在")
                            else:
                                err = (
                                    target_table._validate_sit_dealer_locked(user)
                                    if target_action == "sit_dealer"
                                    else target_table._validate_sit_player_locked(user, target_seat_no)
                                )
                                if err is None:
                                    if still_in_old:
                                        old_table.last_active_ts = time.time()
                                        _, old_batch, old_extra = await old_table._apply_leave_locked(
                                            user_id,
                                            timeout_evict=False,
                                        )
                                        old_table_ref = old_table
                                    new_batch = (
                                        target_table._commit_sit_dealer_locked(user)
                                        if target_action == "sit_dealer"
                                        else await target_table._commit_sit_player_locked(user, target_seat_no)
                                    )

        if err is not None:
            await target_table._send_error(user_id, err[0], err[1], extra=err_extra)
            return False

        if old_table_ref is not None and (old_batch or old_extra is not None):
            await old_table_ref._send_prepared_broadcast(old_batch or {}, old_extra)
            await old_table_ref.cleanup_bots_if_no_humans()
        if new_batch:
            await target_table._send_prepared_broadcast(new_batch)
        return True

    def get_table(self, room_id: int) -> TableEngine | None:
        return self._tables.get(room_id)

    def get_admin_snapshot(
        self,
        room_id: int,
        *,
        expose_live_cards: bool | None = None,
    ) -> dict[str, Any] | None:
        table = self._tables.get(room_id)
        if table is None:
            return None
        return table.get_admin_snapshot(expose_live_cards=expose_live_cards)

    async def sync_room_config(
        self,
        room_id: int,
        *,
        name: str | None = None,
        min_ante: int | None = None,
        max_ante: int | None = None,
        dealer_min_chips: int | None = None,
        max_loss_per_round: Any = _UNSET,
        betting_timeout_seconds: int | None = None,
        commit_update: Callable[[], Awaitable[Any]] | None = None,
    ) -> dict[str, Any]:
        """
        Synchronize room configuration atomically while holding room_manager._lock -> table.lock.
        Rejects betting/threshold changes while a round is active.
        """
        batch: dict[int, dict[str, Any]] = {}
        table_ref: TableEngine | None = None
        dealer_auto_stood_down = False
        db_result: Any = None

        async with self._lock:
            table = self._tables.get(room_id)
            if table is not None:
                async with table.lock:
                    batch, dealer_auto_stood_down, db_result = await table._sync_room_config_locked(
                        name=name,
                        min_ante=min_ante,
                        max_ante=max_ante,
                        dealer_min_chips=dealer_min_chips,
                        max_loss_per_round=max_loss_per_round,
                        betting_timeout_seconds=betting_timeout_seconds,
                        commit_update=commit_update,
                    )
                    table_ref = table
            elif commit_update is not None:
                db_result = await commit_update()

        if table_ref is not None and batch:
            await table_ref._send_prepared_broadcast(batch)

        return {
            "room_id": room_id,
            "dealer_auto_stood_down": dealer_auto_stood_down,
            "result": db_result,
        }

    async def admin_sync_user_chips(
        self,
        user_id: int,
        *,
        new_chips: int | None = None,
        apply_db_adjust: Callable[[], Awaitable[tuple[int, Any]]] | None = None,
    ) -> dict[str, Any]:
        """
        Coordinate chip adjustment with any table where the user is currently seated.
        Acquires _seat_lock -> table.lock (matching TableEngine._seat_guard order) to prevent
        race conditions with sitting down or starting a round.
        """
        batch: dict[int, dict[str, Any]] = {}
        table_ref: TableEngine | None = None

        async with self._seat_lock:
            seated_table: TableEngine | None = None
            for tbl in list(self._tables.values()):
                if tbl.has_user(user_id):
                    seated_table = tbl
                    break

            if seated_table is not None:
                async with seated_table.lock:
                    batch, info = await seated_table._admin_sync_user_chips_locked(
                        user_id,
                        new_chips=new_chips,
                        apply_db_adjust=apply_db_adjust,
                    )
                    table_ref = seated_table
            else:
                extra_result: Any = None
                if apply_db_adjust is not None:
                    resolved_chips, extra_result = await apply_db_adjust()
                elif new_chips is not None:
                    resolved_chips = new_chips
                else:
                    raise ValueError("必须提供 new_chips 或 apply_db_adjust")
                info = {
                    "room_id": None,
                    "was_seated": False,
                    "role": None,
                    "seat_no": None,
                    "chips": resolved_chips,
                    "dealer_auto_stood_down": False,
                    "result": extra_result,
                }

        if table_ref is not None and batch:
            await table_ref._send_prepared_broadcast(batch)
        return info

    async def admin_handle_user_banned(
        self,
        user_id: int,
        reason: str = "账号已被管理员封禁",
    ) -> dict[str, Any]:
        """
        Remove a banned user from any WAITING seat immediately or mark leave_after_round=True
        if actively participating in an in-progress round, then sever all their WebSockets.
        Follows _seat_lock -> table.lock lock order to avoid racing with concurrent sit/transfer.
        """
        table_result: dict[str, Any] = {
            "was_seated": False,
            "room_id": None,
            "role": None,
            "seat_no": None,
            "action": "none",
        }
        batch: dict[int, dict[str, Any]] = {}
        table_ref: TableEngine | None = None

        async with self._seat_lock:
            seated_table: TableEngine | None = None
            for tbl in list(self._tables.values()):
                if tbl.has_user(user_id):
                    seated_table = tbl
                    break

            if seated_table is not None:
                async with seated_table.lock:
                    batch, table_result = await seated_table._admin_handle_user_banned_locked(user_id)
                    table_ref = seated_table

        if table_ref is not None and batch:
            await table_ref._send_prepared_broadcast(batch)

        disconnected = await self.broadcaster.disconnect_user_everywhere(
            user_id,
            code=4003,
            reason=reason,
        )
        return {
            **table_result,
            "disconnected_connections": disconnected,
        }

    async def admin_abort_round(
        self,
        room_id: int,
        reason: str = "管理员中止本局",
    ) -> dict[str, Any]:
        table = self._tables.get(room_id)
        if table is None:
            raise AdminConflictError("当前房间没有进行中的牌局")
        return await table.admin_abort_round(reason=reason)

    async def admin_kick_user(
        self,
        room_id: int,
        user_id: int,
        reason: str = "管理员将你移出房间",
        *,
        error_code: str = "ADMIN_KICKED",
        actor_label: str = "管理员",
    ) -> dict[str, Any]:
        table = self._tables.get(room_id)
        if table is not None:
            return await table.admin_kick_user(
                user_id=user_id,
                reason=reason,
                error_code=error_code,
                actor_label=actor_label,
            )

        if not self.broadcaster.is_user_connected(room_id, user_id):
            raise AdminNotFoundError("该用户当前不在此房间中")

        cleaned_reason = reason.strip() or f"{actor_label}将你移出房间"
        await self.broadcaster.send_to_user(
            room_id,
            user_id,
            {
                "type": "error",
                "payload": {"code": error_code, "message": cleaned_reason},
            },
        )
        disconnected = await self.broadcaster.disconnect_user_in_room(
            room_id,
            user_id,
            code=4003,
            reason=cleaned_reason,
        )
        return {
            "room_id": room_id,
            "user_id": user_id,
            "was_seated": False,
            "role": None,
            "seat_no": None,
            "disconnected_connections": disconnected,
        }

    async def owner_kick_user(
        self,
        room_id: int,
        user_id: int,
        reason: str = "房主已将你移出房间",
    ) -> dict[str, Any]:
        return await self.admin_kick_user(
            room_id=room_id,
            user_id=user_id,
            reason=reason,
            error_code="OWNER_KICKED",
            actor_label="房主",
        )

    async def sync_user_identity(self, user_id: int, username: str, nickname: str) -> None:
        for tbl in list(self._tables.values()):
            if tbl.has_user(user_id):
                await tbl.sync_user_identity(user_id, username, nickname)

    async def close_room(
        self,
        room_id: int,
        commit_close: Callable[[], Awaitable[bool]],
    ) -> bool:
        """
        Atomically verify a room is empty & idle, mark its table closed, commit DB state,
        and evict the table while holding room_manager._lock (+ table.lock if loaded).
        Eliminates the TOCTOU window where players could sit down between check and commit.
        """
        closed_in_db = False
        async with self._lock:
            table = self._tables.get(room_id)
            if table is not None:
                async with table.lock:
                    if table.closed:
                        return False
                    has_seated = table.dealer is not None or any(
                        p is not None for p in table.players.values()
                    )
                    if has_seated or table.phase != "WAITING":
                        raise RoomCloseConflictError("房间内仍有玩家或牌局未结束，无法关闭")
                    table.closed = True
                    try:
                        closed_in_db = await commit_close()
                    except Exception:
                        table.closed = False
                        raise
                    if not closed_in_db:
                        table.closed = False
                        return False
                    self._tables.pop(room_id, None)
                    table._cancel_all_timers()
            else:
                closed_in_db = await commit_close()
                if not closed_in_db:
                    return False

        if closed_in_db and self.broadcaster.is_room_connected(room_id):
            await self.broadcaster.broadcast_all(
                room_id,
                {
                    "type": "error",
                    "payload": {
                        "code": "ROOM_CLOSED",
                        "message": "房主已关闭该房间",
                    },
                },
            )
        return closed_in_db

    async def force_close_room(
        self,
        room_id: int,
        commit_close: Callable[[], Awaitable[bool]],
        reason: str = "管理员强制关闭房间",
    ) -> dict[str, Any]:
        """
        Force-close a room strictly following lock order: room_manager._lock -> table.lock.
        If an unsettled round (BETTING/ACTION) is in progress, refunds all wagers first,
        updates DB status, clears in-memory state, broadcasts ROOM_CLOSED, and disconnects
        all WebSockets in the room.
        """
        cleaned_reason = reason.strip() or "管理员强制关闭房间"
        aborted_round_id: int | None = None
        refunded_users: dict[int, int] = {}
        closed_in_db = False

        async with self._lock:
            table = self._tables.get(room_id)
            if table is not None:
                async with table.lock:
                    if table.closed:
                        return {
                            "room_id": room_id,
                            "closed": False,
                            "aborted_round_id": None,
                            "refunded_users": {},
                            "total_refunded": 0,
                            "disconnected_connections": 0,
                        }

                    table._cancel_all_timers()
                    if table.phase in ("BETTING", "ACTION"):
                        refunds: dict[int, int] = {}
                        for p in table.players.values():
                            if p is not None and (p.ante > 0 or p.bet > 0):
                                refunds[p.user_id] = refunds.get(p.user_id, 0) + (p.ante + p.bet)
                        aborted_round_id = table.current_round_id
                        if refunds or aborted_round_id is not None:
                            async with table.session_factory() as db:
                                await refund_wagers(
                                    db=db,
                                    refunds=refunds,
                                    remark=f"管理员强制关闭房间#{room_id}退还下注：{cleaned_reason}"[:255],
                                    round_id=aborted_round_id,
                                )
                            refunded_users = refunds
                        # Clear active round state immediately so wagers can never be double-settled
                        table.current_round_id = None
                        table.phase = "WAITING"
                        if table.dealer is not None:
                            table.dealer.cards = []
                        for p in table.players.values():
                            if p is not None:
                                p.in_round = False
                                p.ante = 0
                                p.bet = 0
                                p.action = None
                                p.cards = []

                    table.closed = True
                    try:
                        closed_in_db = await commit_close()
                    except Exception:
                        table.closed = False
                        raise
                    if not closed_in_db:
                        table.closed = False
                        return {
                            "room_id": room_id,
                            "closed": False,
                            "aborted_round_id": aborted_round_id,
                            "refunded_users": refunded_users,
                            "total_refunded": sum(refunded_users.values()),
                            "disconnected_connections": 0,
                        }

                    table.dealer = None
                    for seat_no in list(table.players.keys()):
                        table.players[seat_no] = None
                    table.phase = "WAITING"
                    table.current_round_id = None
                    table._cancel_all_timers()
                    self._tables.pop(room_id, None)
            else:
                closed_in_db = await commit_close()
                if not closed_in_db:
                    return {
                        "room_id": room_id,
                        "closed": False,
                        "aborted_round_id": None,
                        "refunded_users": {},
                        "total_refunded": 0,
                        "disconnected_connections": 0,
                    }

        disconnected = 0
        if closed_in_db:
            if self.broadcaster.is_room_connected(room_id):
                await self.broadcaster.broadcast_all(
                    room_id,
                    {
                        "type": "error",
                        "payload": {
                            "code": "ROOM_CLOSED",
                            "message": cleaned_reason,
                        },
                    },
                )
            disconnected = await self.broadcaster.disconnect_room(
                room_id,
                code=4004,
                reason=cleaned_reason,
            )

        return {
            "room_id": room_id,
            "closed": closed_in_db,
            "aborted_round_id": aborted_round_id,
            "refunded_users": refunded_users,
            "total_refunded": sum(refunded_users.values()),
            "disconnected_connections": disconnected,
        }

    async def remove_table(self, room_id: int) -> None:
        async with self._lock:
            tbl = self._tables.pop(room_id, None)
            if tbl is not None:
                tbl.closed = True
                tbl._cancel_all_timers()

    async def cleanup_idle_tables(
        self,
        max_idle_seconds: float | None = None,
        *,
        now: float | None = None,
    ) -> int:
        """
        Evict empty in-memory tables idle for >= ttl, and automatically dissolve
        player-created rooms (created_by IS NOT NULL) that have been completely empty
        for >= ttl (default 600s / 10 minutes), including unloaded rooms in DB.
        System/admin permanent rooms (created_by IS NULL) only release memory and stay active.
        """
        ttl = (
            settings.ROOM_IDLE_TTL_SECONDS
            if max_idle_seconds is None
            else max_idle_seconds
        )
        ref_now = time.time() if now is None else now
        removed = 0
        dissolve_ids: set[int] = set()

        async with self._lock:
            for rid, tbl in list(self._tables.items()):
                async with tbl.lock:
                    if not tbl.is_idle(ttl, now=ref_now):
                        continue
                    self._tables.pop(rid, None)
                    tbl._cancel_all_timers()
                    if tbl.created_by is not None:
                        tbl.closed = True
                        dissolve_ids.add(rid)
                    removed += 1

            # Also check active player-created rooms not currently loaded in memory
            active_in_memory = set(self._tables.keys())
            try:
                async with self.session_factory() as db:
                    unloaded_rooms = (
                        await db.scalars(
                            select(Room).where(
                                Room.status == "active",
                                Room.created_by.is_not(None),
                            )
                        )
                    ).all()
                    candidates = [
                        rm
                        for rm in unloaded_rooms
                        if rm.id not in active_in_memory
                        and rm.id not in dissolve_ids
                        and not self.broadcaster.is_room_connected(rm.id)
                    ]
                    if candidates:
                        cand_ids = [rm.id for rm in candidates]
                        latest_rounds = (
                            await db.execute(
                                select(
                                    GameRound.room_id,
                                    func.max(GameRound.settled_at),
                                    func.max(GameRound.started_at),
                                )
                                .where(GameRound.room_id.in_(cand_ids))
                                .group_by(GameRound.room_id)
                            )
                        ).all()
                        last_round_ts: dict[int, float] = {}
                        for r_id, max_settled, max_started in latest_rounds:
                            last_round_ts[r_id] = max(
                                _to_utc_timestamp(max_settled),
                                _to_utc_timestamp(max_started),
                            )
                        for rm in candidates:
                            last_active = max(
                                _to_utc_timestamp(rm.created_at),
                                last_round_ts.get(rm.id, 0.0),
                            )
                            if (ref_now - last_active) >= ttl:
                                dissolve_ids.add(rm.id)
                                removed += 1

                    if dissolve_ids:
                        await db.execute(
                            update(Room)
                            .where(
                                Room.id.in_(dissolve_ids),
                                Room.status == "active",
                                Room.created_by.is_not(None),
                            )
                            .values(status="closed")
                        )
                        await db.commit()
                        logger.info(
                            "Auto-dissolved %d idle player room(s) after >=%ss empty: %s",
                            len(dissolve_ids),
                            ttl,
                            sorted(dissolve_ids),
                        )
            except Exception:
                logger.exception("Error while auto-dissolving idle rooms in DB")

        return removed

    def get_all_live_stats(self) -> dict[int, dict[str, Any]]:
        return {rid: tbl.get_live_summary() for rid, tbl in self._tables.items()}

    def shutdown_all(self) -> None:
        for tbl in self._tables.values():
            tbl._cancel_all_timers()
        self._tables.clear()


room_manager = RoomManager()

__all__ = [
    "AdminConflictError",
    "AdminNotFoundError",
    "RoomCloseConflictError",
    "RoomManager",
    "room_manager",
]
