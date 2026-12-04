import secrets
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Path, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, room_unlock_attempt_tracker
from app.config import settings
from app.database import get_db
from app.game.engine.rules_config import MAX_PLAYER_SEATS, MIN_BALANCE_MULTIPLIER_FOR_ANTE
from app.game.room_manager import (
    AdminConflictError,
    AdminNotFoundError,
    RoomCloseConflictError,
    room_manager,
)
from app.game.table_engine import _UNSET
from app.models.room import Room
from app.models.user import User
from app.schemas.room import (
    PracticeRoomRequest,
    QuickJoinResponse,
    RoomCreateRequest,
    RoomOwnerKickRequest,
    RoomSummary,
    RoomUnlockRequest,
    RoomUnlockResponse,
    RoomUpdateRequest,
)
from app.security import (
    create_room_access_token,
    decode_room_access_token,
    hash_password,
    verify_password,
)
from app.services.auth_service import is_guest_username
from app.services.lobby_service import (
    create_room,
    get_room_by_id,
    is_guest_owned_room,
    list_rooms,
)

router = APIRouter(prefix="/api/rooms", tags=["rooms"])

_EMPTY_LIVE_SUMMARY: dict[str, Any] = {
    "has_dealer": False,
    "dealer_nickname": None,
    "player_count": 0,
    "phase": "WAITING",
}


def has_room_access(room: Room, user_id: int, room_token: str | None = None) -> bool:
    if room.password_hash is None:
        return True
    if room.created_by is not None and room.created_by == user_id:
        return True
    if not room_token:
        return False
    payload = decode_room_access_token(
        room_token.strip(),
        expected_user_id=user_id,
        expected_room_id=room.id,
        expected_password_version=room.password_version,
    )
    return payload is not None


def _build_room_summary(
    room: Room,
    stat: dict[str, Any],
    has_access: bool = True,
) -> RoomSummary:
    return RoomSummary(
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
        is_private=room.password_hash is not None,
        created_by=room.created_by,
        has_access=has_access,
        has_dealer=stat["has_dealer"],
        dealer_nickname=stat["dealer_nickname"],
        player_count=stat["player_count"],
        max_players=6,
        phase=stat["phase"],
    )


def _find_suggested_seat(room_id: int) -> tuple[int | None, bool]:
    """Return (seat_no, is_bot_bump) for the first open or immediately bumpable AI seat."""
    tbl = room_manager.get_table(room_id)
    if tbl is None:
        return 1, False
    for seat_no in range(1, MAX_PLAYER_SEATS + 1):
        if tbl.players[seat_no] is None:
            return seat_no, False
    for seat_no in range(1, MAX_PLAYER_SEATS + 1):
        if tbl._can_bump_bot_player_locked(seat_no):
            return seat_no, True
    return None, False


@router.get("", response_model=list[RoomSummary])
async def api_list_rooms(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[RoomSummary]:
    return await list_rooms(db, room_manager.get_all_live_stats(), current_user_id=current_user.id)


@router.post("", response_model=RoomSummary, status_code=status.HTTP_201_CREATED)
async def api_create_room(
    req: RoomCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RoomSummary:
    if is_guest_username(current_user.username):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="游客试玩账号仅支持使用「AI 单人练习桌」，请升级为正式账号后再自建房间",
        )
    room = await create_room(db, req, current_user.id)
    table = await room_manager.get_or_create_table(room)
    return _build_room_summary(room, table.get_live_summary(), has_access=True)


@router.post("/quick-join", response_model=QuickJoinResponse)
async def api_quick_join_room(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> QuickJoinResponse:
    if is_guest_username(current_user.username):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="游客试玩账号仅限游玩「AI 单人练习桌」，请升级为正式账号后加入公开竞技房",
        )
    # 1. If already seated in an active room, return directly to prevent cross-room conflicts
    seated_room_id = room_manager.find_user_seated_room(current_user.id)
    if seated_room_id is not None:
        existing_room = await get_room_by_id(db, seated_room_id)
        if existing_room is not None:
            return QuickJoinResponse(
                room_id=existing_room.id,
                room_name=existing_room.name,
                auto_sit=False,
                suggested_seat_no=None,
                reason="你当前已在该房间入座，已为你直达原牌桌",
            )

    public_rooms = (
        await db.scalars(
            select(Room)
            .where(Room.status == "active", Room.password_hash.is_(None))
            .order_by(Room.id.asc())
        )
    ).all()
    if not public_rooms:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="当前暂无可加入的公开房间",
        )

    best_candidate: tuple[tuple[int, int, int, int, int], Room, int | None, bool] | None = None
    for rm in public_rooms:
        min_needed = rm.min_ante * MIN_BALANCE_MULTIPLIER_FOR_ANTE
        affordable = current_user.chips >= min_needed
        seat_no, is_bump = _find_suggested_seat(rm.id)
        has_seat = seat_no is not None
        tbl = room_manager.get_table(rm.id)
        phase = tbl.phase if tbl is not None else "WAITING"
        has_human = bool(tbl is not None and tbl._has_human_seated_locked())

        # Higher score wins: affordable & open seat > WAITING > active humans > closer stake tier
        tier_fit = 1 if (affordable and current_user.chips >= rm.min_ante * 20) else 0
        score = (
            1 if (affordable and has_seat) else 0,
            1 if not is_bump else 0,
            1 if phase == "WAITING" else 0,
            1 if has_human else 0,
            tier_fit * 10 - rm.min_ante // 10,
        )
        if best_candidate is None or score > best_candidate[0]:
            best_candidate = (score, rm, seat_no, affordable and has_seat)

    assert best_candidate is not None
    _, chosen_room, chosen_seat, can_auto_sit = best_candidate
    await room_manager.get_or_create_table(chosen_room)

    reason = (
        f"已为你匹配最佳公开牌桌「{chosen_room.name}」"
        if can_auto_sit
        else f"已进入「{chosen_room.name}」（当前观战，可领取低保或等待空位）"
    )
    return QuickJoinResponse(
        room_id=chosen_room.id,
        room_name=chosen_room.name,
        auto_sit=can_auto_sit,
        suggested_seat_no=chosen_seat if can_auto_sit else None,
        reason=reason,
    )


@router.post("/practice", response_model=QuickJoinResponse)
async def api_start_practice_room(
    req: PracticeRoomRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> QuickJoinResponse:
    if req.level == "standard":
        min_ante, max_ante, dealer_min = 50, 500, 5000
        level_label = "标准"
    else:
        min_ante, max_ante, dealer_min = 10, 100, 2000
        level_label = "新手"

    # Reuse an idle practice room already owned by this user if present
    owned_rooms = (
        await db.scalars(
            select(Room)
            .where(
                Room.status == "active",
                Room.created_by == current_user.id,
            )
            .order_by(Room.id.desc())
        )
    ).all()

    practice_room: Room | None = None
    for rm in owned_rooms:
        if rm.room_type != "practice":
            continue
        tbl = room_manager.get_table(rm.id)
        if tbl is None or (tbl.phase == "WAITING" and not tbl.closed):
            practice_room = rm
            break

    if practice_room is None:
        practice_name = f"{current_user.nickname[:12]}的单人练习桌({level_label})"
        create_req = RoomCreateRequest(
            name=practice_name,
            min_ante=min_ante,
            max_ante=max_ante,
            dealer_min_chips=dealer_min,
            max_loss_per_round=None,
            betting_timeout_seconds=25,
            password=f"pr{secrets.token_hex(6)}",
        )
        practice_room = await create_room(db, create_req, current_user.id, room_type="practice")
    else:
        # Update practice room stakes if idle and level changed
        if (
            practice_room.min_ante != min_ante
            or practice_room.max_ante != max_ante
            or practice_room.dealer_min_chips != dealer_min
        ):
            new_name = f"{current_user.nickname[:12]}的单人练习桌({level_label})"

            async def _update_practice() -> None:
                practice_room.name = new_name
                practice_room.min_ante = min_ante
                practice_room.max_ante = max_ante
                practice_room.dealer_min_chips = dealer_min
                await db.commit()
                await db.refresh(practice_room)

            try:
                await room_manager.sync_room_config(
                    practice_room.id,
                    name=new_name,
                    min_ante=min_ante,
                    max_ante=max_ante,
                    dealer_min_chips=dealer_min,
                    commit_update=_update_practice,
                )
            except AdminConflictError:
                pass

    table = await room_manager.get_or_create_table(practice_room)
    await table.setup_practice_bots(bot_players=req.bot_players)

    min_needed = practice_room.min_ante * MIN_BALANCE_MULTIPLIER_FOR_ANTE
    can_sit = (
        current_user.chips >= min_needed
        and room_manager.find_user_seated_room(current_user.id, exclude_room_id=practice_room.id) is None
    )
    return QuickJoinResponse(
        room_id=practice_room.id,
        room_name=practice_room.name,
        auto_sit=can_sit,
        suggested_seat_no=1 if can_sit else None,
        reason=f"专属 AI 练习桌已就绪（AI 荷官 + {req.bot_players} 位 AI 牌手）",
    )


@router.get("/{room_id}", response_model=RoomSummary)
async def api_get_room(
    room_id: int = Path(..., ge=1),
    x_room_token: str | None = Header(default=None, alias="X-Room-Token"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RoomSummary:
    room = await get_room_by_id(db, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")
    if is_guest_username(current_user.username) and room.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="游客试玩账号仅限进入专属 AI 单人练习桌，升级为正式账号后即可加入全部牌桌",
        )
    if room.created_by != current_user.id and await is_guest_owned_room(db, room):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="该房间为游客专属 AI 练习沙盒，禁止其他玩家加入",
        )
    access = has_room_access(room, current_user.id, x_room_token)
    if access:
        table = await room_manager.get_or_create_table(room)
        stat = table.get_live_summary()
    else:
        existing_table = room_manager.get_table(room.id)
        stat = existing_table.get_live_summary() if existing_table is not None else _EMPTY_LIVE_SUMMARY
    return _build_room_summary(room, stat, has_access=access)


@router.patch("/{room_id}", response_model=RoomSummary)
async def api_owner_update_room(
    req: RoomUpdateRequest,
    room_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RoomSummary:
    if is_guest_username(current_user.username):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="游客练习沙盒房不可修改规则或开放密码，请升级为正式账号后自建房间",
        )
    room = await get_room_by_id(db, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")
    if room.created_by != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只有房主可以修改房间设置")

    new_name = req.name if req.name is not None else room.name
    new_min_ante = req.min_ante if req.min_ante is not None else room.min_ante
    new_max_ante = req.max_ante if req.max_ante is not None else room.max_ante
    new_dealer_min = (
        req.dealer_min_chips if req.dealer_min_chips is not None else room.dealer_min_chips
    )
    new_timeout = (
        req.betting_timeout_seconds
        if req.betting_timeout_seconds is not None
        else room.betting_timeout_seconds
    )
    if req.clear_max_loss_per_round:
        new_max_loss: int | None = None
        sync_max_loss: Any = None
    elif req.max_loss_per_round is not None:
        new_max_loss = req.max_loss_per_round
        sync_max_loss = req.max_loss_per_round
    else:
        new_max_loss = room.max_loss_per_round
        sync_max_loss = _UNSET

    if new_max_ante < new_min_ante:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="最大底注不能小于最小底注")
    if new_dealer_min < new_min_ante * 10:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="上庄门槛至少为最小底注的 10 倍",
        )
    if new_max_loss is not None and new_max_loss < new_max_ante:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="单手封顶金额不能小于最大底注",
        )

    async def _commit_update() -> Room:
        room.name = new_name
        room.min_ante = new_min_ante
        room.max_ante = new_max_ante
        room.dealer_min_chips = new_dealer_min
        room.max_loss_per_round = new_max_loss
        room.betting_timeout_seconds = new_timeout
        if req.password_mode == "set" and req.password:
            room.password_hash = hash_password(req.password)
            room.password_version += 1
        elif req.password_mode == "clear" and room.password_hash is not None:
            room.password_hash = None
            room.password_version += 1
        await db.commit()
        await db.refresh(room)
        return room

    try:
        await room_manager.sync_room_config(
            room.id,
            name=new_name,
            min_ante=new_min_ante,
            max_ante=new_max_ante,
            dealer_min_chips=new_dealer_min,
            max_loss_per_round=sync_max_loss,
            betting_timeout_seconds=new_timeout,
            commit_update=_commit_update,
        )
    except AdminConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    table = room_manager.get_table(room.id)
    stat = table.get_live_summary() if table is not None else _EMPTY_LIVE_SUMMARY
    return _build_room_summary(room, stat, has_access=True)


@router.post("/{room_id}/kick")
async def api_owner_kick_user(
    req: RoomOwnerKickRequest,
    room_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    room = await get_room_by_id(db, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")
    if room.created_by != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只有房主可以移出房间玩家")
    if req.user_id == current_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能移出自己")

    try:
        res = await room_manager.owner_kick_user(
            room_id=room.id,
            user_id=req.user_id,
            reason=req.reason,
        )
    except AdminConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except AdminNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    return {"status": "ok", "message": "已将该玩家移出房间", **res}


@router.post("/{room_id}/unlock", response_model=RoomUnlockResponse)
async def api_unlock_room(
    req: RoomUnlockRequest,
    room_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RoomUnlockResponse:
    room = await get_room_by_id(db, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")
    if is_guest_username(current_user.username) and room.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="游客试玩账号仅限游玩专属 AI 单人练习桌，无法解锁其他玩家房间",
        )
    if room.created_by != current_user.id and await is_guest_owned_room(db, room):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="该房间为游客专属 AI 练习沙盒，禁止其他玩家加入",
        )

    expires_in = settings.ROOM_ACCESS_TOKEN_EXPIRE_MINUTES * 60

    if room.password_hash is None or (
        room.created_by is not None and room.created_by == current_user.id
    ):
        token = create_room_access_token(current_user.id, room.id, room.password_version)
        return RoomUnlockResponse(
            room_id=room.id,
            room_token=token,
            expires_in=expires_in,
        )

    lockout_remaining = room_unlock_attempt_tracker.get_lockout_remaining(
        current_user.id,
        room.id,
    )
    if lockout_remaining > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"密码错误次数过多，请 {lockout_remaining} 秒后再试",
            headers={"Retry-After": str(lockout_remaining)},
        )

    if not verify_password(req.password, room.password_hash):
        locked_for = room_unlock_attempt_tracker.record_failure(current_user.id, room.id)
        if locked_for > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"密码错误次数过多，请 {locked_for} 秒后再试",
                headers={"Retry-After": str(locked_for)},
            )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="房间密码错误",
        )

    room_unlock_attempt_tracker.record_success(current_user.id, room.id)
    token = create_room_access_token(current_user.id, room.id, room.password_version)
    return RoomUnlockResponse(
        room_id=room.id,
        room_token=token,
        expires_in=expires_in,
    )


@router.delete("/{room_id}", status_code=status.HTTP_204_NO_CONTENT)
async def api_delete_room(
    room_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    room = await get_room_by_id(db, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")
    if room.created_by != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只有房主可以关闭该房间")

    async def _commit_close() -> bool:
        result = await db.execute(
            update(Room)
            .where(
                Room.id == room_id,
                Room.status == "active",
                Room.created_by == current_user.id,
            )
            .values(status="closed")
        )
        if (result.rowcount or 0) == 0:
            await db.rollback()
            return False
        await db.commit()
        return True

    try:
        closed = await room_manager.close_room(room_id, _commit_close)
    except RoomCloseConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )

    if not closed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="房间不存在或已关闭",
        )
