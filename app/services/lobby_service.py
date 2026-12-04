from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models.game import ChipLog, GameRound, RoundPlayer
from app.models.room import Room
from app.models.user import User
from app.schemas.room import (
    CareerStatsOut,
    CareerTrendPoint,
    ChipLogOut,
    GameRoundHistoryOut,
    PaginatedChipLogsOut,
    PaginatedRoundHistoryOut,
    RoomCreateRequest,
    RoomSummary,
    RoundPlayerHistoryOut,
)
from app.security import hash_password
from app.services.auth_service import is_guest_username

_HAND_RANK_STRENGTH: dict[str, int] = {
    "高牌": 0,
    "A-K 高牌": 1,
    "一对": 2,
    "两对": 3,
    "三条": 4,
    "顺子": 5,
    "同花": 6,
    "葫芦": 7,
    "四条": 8,
    "同花顺": 9,
    "皇家同花顺": 10,
}


async def ensure_default_rooms(db: AsyncSession) -> None:
    count = await db.scalar(select(Room.id).limit(1))
    if count is not None:
        return
    defaults = [
        Room(
            name="新手体验桌 (10~100)",
            min_ante=10,
            max_ante=100,
            dealer_min_chips=2000,
            status="active",
        ),
        Room(
            name="标准竞技桌 (50~500)",
            min_ante=50,
            max_ante=500,
            dealer_min_chips=5000,
            status="active",
        ),
    ]
    db.add_all(defaults)
    await db.commit()


async def is_guest_owned_room(db: AsyncSession, room: Room) -> bool:
    if room.created_by is None:
        return False
    owner_username = await db.scalar(select(User.username).where(User.id == room.created_by))
    return bool(owner_username and is_guest_username(owner_username))


async def list_rooms(
    db: AsyncSession,
    live_stats: dict[int, dict[str, Any]],
    current_user_id: int | None = None,
) -> list[RoomSummary]:
    result = await db.scalars(select(Room).where(Room.status == "active").order_by(Room.id.asc()))
    rooms = result.all()

    creator_ids = {rm.created_by for rm in rooms if rm.created_by is not None}
    guest_creator_ids: set[int] = set()
    if creator_ids:
        creators = (
            await db.execute(select(User.id, User.username).where(User.id.in_(creator_ids)))
        ).all()
        guest_creator_ids = {uid for uid, uname in creators if is_guest_username(uname)}

    summaries: list[RoomSummary] = []
    for room in rooms:
        # Guest AI sandbox rooms are strictly private to their creator and hidden from everyone else
        if room.created_by in guest_creator_ids and room.created_by != current_user_id:
            continue
        stat = live_stats.get(room.id, {})
        is_private = room.password_hash is not None
        has_dealer = bool(stat.get("has_dealer", False))
        player_count = int(stat.get("player_count", 0))
        phase = str(stat.get("phase", "WAITING"))
        # Hide solo practice rooms from other users and hide idle empty practice rooms from cluttering the lobby
        if room.room_type == "practice":
            if room.created_by != current_user_id:
                continue
            if phase == "WAITING" and not has_dealer and player_count == 0:
                continue
        has_access = (not is_private) or (
            current_user_id is not None and room.created_by == current_user_id
        )
        summaries.append(
            RoomSummary(
                id=room.id,
                name=room.name,
                min_ante=room.min_ante,
                max_ante=room.max_ante,
                dealer_min_chips=room.dealer_min_chips,
                max_loss_per_round=room.max_loss_per_round,
                betting_timeout_seconds=room.betting_timeout_seconds,
                room_type=room.room_type,
                status=room.status,
                created_at=room.created_at,
                is_private=is_private,
                created_by=room.created_by,
                has_access=has_access,
                has_dealer=has_dealer,
                dealer_nickname=stat.get("dealer_nickname"),
                player_count=player_count,
                max_players=6,
                phase=phase,
            )
        )
    return summaries


async def create_room(
    db: AsyncSession,
    req: RoomCreateRequest,
    creator_id: int,
    *,
    room_type: str = "normal",
) -> Room:
    creator = await db.get(User, creator_id)
    max_per_user = (
        settings.GUEST_MAX_ACTIVE_ROOMS
        if (creator is not None and is_guest_username(creator.username))
        else settings.MAX_ACTIVE_ROOMS_PER_USER
    )
    user_active_count = await db.scalar(
        select(func.count(Room.id)).where(
            Room.status == "active",
            Room.created_by == creator_id,
        )
    )
    if (user_active_count or 0) >= max_per_user:
        if creator is not None and is_guest_username(creator.username):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"游客账号最多同时拥有 {max_per_user} 个活跃房间，绑定正式账号可解锁更多额度",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"每位用户最多同时拥有 {max_per_user} 个活跃房间",
        )

    total_active_count = await db.scalar(
        select(func.count(Room.id)).where(Room.status == "active")
    )
    if (total_active_count or 0) >= settings.MAX_TOTAL_ACTIVE_ROOMS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="当前大厅活跃房间数量已达上限，请稍后再试",
        )

    password_hash = hash_password(req.password) if req.password else None
    room = Room(
        name=req.name.strip(),
        min_ante=req.min_ante,
        max_ante=req.max_ante,
        dealer_min_chips=req.dealer_min_chips,
        max_loss_per_round=req.max_loss_per_round,
        betting_timeout_seconds=req.betting_timeout_seconds,
        room_type=room_type,
        status="active",
        password_hash=password_hash,
        password_version=1,
        created_by=creator_id,
    )
    db.add(room)
    await db.commit()
    await db.refresh(room)
    return room


async def get_room_by_id(db: AsyncSession, room_id: int) -> Room | None:
    return await db.scalar(select(Room).where(Room.id == room_id, Room.status == "active"))


def _build_history_player_out(
    p: RoundPlayer,
    viewer_user_id: int,
    nickname: str,
) -> RoundPlayerHistoryOut:
    """Only reveal cards & hand rank for called hands or the viewer's own hand (muck folded opponents)."""
    reveal_cards = p.action == "call" or p.user_id == viewer_user_id
    return RoundPlayerHistoryOut(
        user_id=p.user_id,
        nickname=nickname,
        seat_no=p.seat_no,
        cards=list(p.cards or []) if reveal_cards else [],
        ante_amount=p.ante_amount,
        bet_amount=p.bet_amount,
        action=p.action,
        hand_rank=p.hand_rank if reveal_cards else None,
        expected_profit=p.expected_profit,
        actual_profit=p.actual_profit,
        net_profit=p.net_profit,
        result_code=p.result_code,
    )


async def get_user_round_history(
    db: AsyncSession,
    user_id: int,
    limit: int = 20,
    offset: int = 0,
) -> list[GameRoundHistoryOut]:
    subq = select(RoundPlayer.round_id).where(RoundPlayer.user_id == user_id)
    stmt = (
        select(GameRound)
        .options(selectinload(GameRound.players))
        .where(
            GameRound.status == "settled",
            or_(
                GameRound.dealer_user_id == user_id,
                GameRound.id.in_(subq),
            ),
        )
        .order_by(desc(GameRound.id))
        .offset(offset)
        .limit(limit)
    )
    rounds = (await db.scalars(stmt)).all()
    if not rounds:
        return []

    room_ids = {r.room_id for r in rounds}
    user_ids = {r.dealer_user_id for r in rounds}
    for r in rounds:
        for p in r.players:
            user_ids.add(p.user_id)

    rooms_map = {
        rm.id: rm.name
        for rm in (await db.scalars(select(Room).where(Room.id.in_(room_ids)))).all()
    }
    users_map = {
        u.id: u.nickname
        for u in (await db.scalars(select(User).where(User.id.in_(user_ids)))).all()
    }

    output: list[GameRoundHistoryOut] = []
    for r in rounds:
        sorted_players = sorted(r.players, key=lambda x: x.seat_no)
        output.append(
            GameRoundHistoryOut(
                id=r.id,
                room_id=r.room_id,
                room_name=rooms_map.get(r.room_id, f"Room #{r.room_id}"),
                dealer_user_id=r.dealer_user_id,
                dealer_nickname=users_map.get(r.dealer_user_id, f"User #{r.dealer_user_id}"),
                dealer_cards=r.dealer_cards or [],
                dealer_hand_rank=r.dealer_hand_rank,
                dealer_qualified=r.dealer_qualified,
                dealer_capped=r.dealer_capped,
                dealer_net_profit=r.dealer_net_profit,
                status=r.status,
                started_at=r.started_at,
                settled_at=r.settled_at,
                players=[
                    _build_history_player_out(
                        p,
                        viewer_user_id=user_id,
                        nickname=users_map.get(p.user_id, f"User #{p.user_id}"),
                    )
                    for p in sorted_players
                ],
            )
        )
    return output


async def get_user_chip_logs(
    db: AsyncSession,
    user_id: int,
    limit: int = 50,
    offset: int = 0,
) -> list[ChipLog]:
    stmt = (
        select(ChipLog)
        .where(ChipLog.user_id == user_id)
        .order_by(desc(ChipLog.id))
        .offset(offset)
        .limit(limit)
    )
    return list((await db.scalars(stmt)).all())


async def get_user_career_stats(
    db: AsyncSession,
    user_id: int,
    *,
    trend_limit: int = 50,
) -> CareerStatsOut:
    """Compute true full-career stats & cumulative P&L trend across all settled rounds."""
    dealer_rows = (
        await db.execute(
            select(
                GameRound.id,
                GameRound.settled_at,
                GameRound.started_at,
                GameRound.dealer_hand_rank,
                GameRound.dealer_net_profit,
            )
            .where(
                GameRound.status == "settled",
                GameRound.dealer_user_id == user_id,
            )
            .order_by(GameRound.id.asc())
        )
    ).all()

    player_rows = (
        await db.execute(
            select(
                GameRound.id,
                GameRound.settled_at,
                GameRound.started_at,
                RoundPlayer.hand_rank,
                RoundPlayer.net_profit,
                RoundPlayer.result_code,
            )
            .join(GameRound, GameRound.id == RoundPlayer.round_id)
            .where(
                GameRound.status == "settled",
                RoundPlayer.user_id == user_id,
            )
            .order_by(GameRound.id.asc())
        )
    ).all()

    # Unified chronological timeline: (round_id, settled_at, role, hand_rank, net_profit, result_code)
    entries: list[tuple[int, Any, str, str | None, int, str]] = []
    for rid, settled_at, started_at, hand_rank, net_profit in dealer_rows:
        rc = "win" if net_profit > 0 else ("lose" if net_profit < 0 else "push")
        entries.append((int(rid), settled_at or started_at, "dealer", hand_rank, int(net_profit), rc))
    for rid, settled_at, started_at, hand_rank, net_profit, result_code in player_rows:
        entries.append(
            (int(rid), settled_at or started_at, "player", hand_rank, int(net_profit), str(result_code))
        )
    entries.sort(key=lambda item: (item[0], 0 if item[2] == "dealer" else 1))

    total_rounds = len(entries)
    rounds_as_dealer = len(dealer_rows)
    rounds_as_player = len(player_rows)
    wins = 0
    losses = 0
    pushes = 0
    folds = 0
    dealer_net_profit = 0
    player_net_profit = 0
    best_single_win = 0
    worst_single_loss = 0
    best_hand_rank: str | None = None
    best_hand_strength = -1
    hand_rank_counts: dict[str, int] = {}

    current_streak = 0
    max_win_streak = 0
    cumulative_profits: list[int] = []
    running_total = 0

    for _rid, _ts, role, hand_rank, net_profit, result_code in entries:
        running_total += net_profit
        cumulative_profits.append(running_total)

        if role == "dealer":
            dealer_net_profit += net_profit
        else:
            player_net_profit += net_profit

        if result_code == "fold":
            folds += 1
            losses += 1
            if net_profit < worst_single_loss:
                worst_single_loss = net_profit
            current_streak = current_streak - 1 if current_streak < 0 else -1
        elif net_profit > 0:
            wins += 1
            if net_profit > best_single_win:
                best_single_win = net_profit
            current_streak = current_streak + 1 if current_streak > 0 else 1
            if current_streak > max_win_streak:
                max_win_streak = current_streak
        elif net_profit < 0:
            losses += 1
            if net_profit < worst_single_loss:
                worst_single_loss = net_profit
            current_streak = current_streak - 1 if current_streak < 0 else -1
        else:
            pushes += 1
            current_streak = 0

        if hand_rank:
            clean_rank = hand_rank.strip()
            hand_rank_counts[clean_rank] = hand_rank_counts.get(clean_rank, 0) + 1
            strength = _HAND_RANK_STRENGTH.get(clean_rank, 0)
            if strength > best_hand_strength:
                best_hand_strength = strength
                best_hand_rank = clean_rank

    win_rate = round((wins / total_rounds) * 100.0, 1) if total_rounds > 0 else 0.0
    total_net_profit = dealer_net_profit + player_net_profit

    slice_start = max(0, total_rounds - trend_limit)
    trend_baseline_profit = cumulative_profits[slice_start - 1] if slice_start > 0 else 0
    trend_points: list[CareerTrendPoint] = []
    for idx in range(slice_start, total_rounds):
        rid, ts, role, hand_rank, net_profit, _rc = entries[idx]
        trend_points.append(
            CareerTrendPoint(
                round_id=rid,
                settled_at=ts,
                role="dealer" if role == "dealer" else "player",
                hand_rank=hand_rank,
                net_profit=net_profit,
                cumulative_profit=cumulative_profits[idx],
            )
        )

    return CareerStatsOut(
        total_rounds=total_rounds,
        rounds_as_dealer=rounds_as_dealer,
        rounds_as_player=rounds_as_player,
        wins=wins,
        losses=losses,
        pushes=pushes,
        folds=folds,
        win_rate=win_rate,
        total_net_profit=total_net_profit,
        dealer_net_profit=dealer_net_profit,
        player_net_profit=player_net_profit,
        best_single_win=best_single_win,
        worst_single_loss=worst_single_loss,
        best_hand_rank=best_hand_rank,
        current_streak=current_streak,
        max_win_streak=max_win_streak,
        hand_rank_counts=hand_rank_counts,
        trend_baseline_profit=trend_baseline_profit,
        trend_points=trend_points,
    )


async def get_user_round_history_paged(
    db: AsyncSession,
    user_id: int,
    *,
    limit: int = 15,
    offset: int = 0,
    role: str = "all",
    result: str = "all",
) -> PaginatedRoundHistoryOut:
    """Paginated round history with optional role (dealer/player) and outcome filters."""
    dealer_conds = [GameRound.dealer_user_id == user_id]
    if result == "win":
        dealer_conds.append(GameRound.dealer_net_profit > 0)
    elif result == "lose":
        dealer_conds.append(GameRound.dealer_net_profit < 0)
    elif result == "push":
        dealer_conds.append(GameRound.dealer_net_profit == 0)
    elif result == "fold":
        dealer_conds.append(GameRound.id == -1)  # dealer never folds

    player_conds = [RoundPlayer.user_id == user_id]
    if result == "win":
        player_conds.append(RoundPlayer.net_profit > 0)
    elif result == "lose":
        player_conds.append(RoundPlayer.net_profit < 0)
    elif result == "push":
        player_conds.append(RoundPlayer.result_code == "push")
    elif result == "fold":
        player_conds.append(RoundPlayer.result_code == "fold")

    player_subq = select(RoundPlayer.round_id).where(*player_conds)

    if role == "dealer":
        participation_filter = and_(*dealer_conds)
    elif role == "player":
        participation_filter = GameRound.id.in_(player_subq)
    else:
        participation_filter = or_(and_(*dealer_conds), GameRound.id.in_(player_subq))

    base_where = [GameRound.status == "settled", participation_filter]
    total = int(await db.scalar(select(func.count(GameRound.id)).where(*base_where)) or 0)
    if total == 0 or offset >= total:
        return PaginatedRoundHistoryOut(
            items=[],
            total=total,
            limit=limit,
            offset=offset,
            has_more=False,
        )

    stmt = (
        select(GameRound)
        .options(selectinload(GameRound.players))
        .where(*base_where)
        .order_by(desc(GameRound.id))
        .offset(offset)
        .limit(limit)
    )
    rounds = (await db.scalars(stmt)).all()

    room_ids = {r.room_id for r in rounds}
    user_ids = {r.dealer_user_id for r in rounds}
    for r in rounds:
        for p in r.players:
            user_ids.add(p.user_id)

    rooms_map = {
        rm.id: rm.name
        for rm in (await db.scalars(select(Room).where(Room.id.in_(room_ids)))).all()
    }
    users_map = {
        u.id: u.nickname
        for u in (await db.scalars(select(User).where(User.id.in_(user_ids)))).all()
    }

    items: list[GameRoundHistoryOut] = []
    for r in rounds:
        sorted_players = sorted(r.players, key=lambda x: x.seat_no)
        items.append(
            GameRoundHistoryOut(
                id=r.id,
                room_id=r.room_id,
                room_name=rooms_map.get(r.room_id, f"Room #{r.room_id}"),
                dealer_user_id=r.dealer_user_id,
                dealer_nickname=users_map.get(r.dealer_user_id, f"User #{r.dealer_user_id}"),
                dealer_cards=r.dealer_cards or [],
                dealer_hand_rank=r.dealer_hand_rank,
                dealer_qualified=r.dealer_qualified,
                dealer_capped=r.dealer_capped,
                dealer_net_profit=r.dealer_net_profit,
                status=r.status,
                started_at=r.started_at,
                settled_at=r.settled_at,
                players=[
                    _build_history_player_out(
                        p,
                        viewer_user_id=user_id,
                        nickname=users_map.get(p.user_id, f"User #{p.user_id}"),
                    )
                    for p in sorted_players
                ],
            )
        )

    return PaginatedRoundHistoryOut(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


async def get_user_chip_logs_paged(
    db: AsyncSession,
    user_id: int,
    *,
    limit: int = 25,
    offset: int = 0,
    biz_type: str | None = None,
) -> PaginatedChipLogsOut:
    filters = [ChipLog.user_id == user_id]
    if biz_type and biz_type.strip():
        filters.append(ChipLog.biz_type == biz_type.strip().upper())

    total = int(await db.scalar(select(func.count(ChipLog.id)).where(*filters)) or 0)
    if total == 0 or offset >= total:
        return PaginatedChipLogsOut(
            items=[],
            total=total,
            limit=limit,
            offset=offset,
            has_more=False,
        )

    logs = (
        await db.scalars(
            select(ChipLog)
            .where(*filters)
            .order_by(desc(ChipLog.id))
            .offset(offset)
            .limit(limit)
        )
    ).all()
    items = [ChipLogOut.model_validate(log) for log in logs]
    return PaginatedChipLogsOut(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )
