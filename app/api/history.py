from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.room import (
    CareerStatsOut,
    ChipLogOut,
    GameRoundHistoryOut,
    PaginatedChipLogsOut,
    PaginatedRoundHistoryOut,
)
from app.services.lobby_service import (
    get_user_career_stats,
    get_user_chip_logs,
    get_user_chip_logs_paged,
    get_user_round_history,
    get_user_round_history_paged,
)

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("/stats", response_model=CareerStatsOut)
async def api_career_stats(
    trend_limit: int = Query(50, ge=10, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CareerStatsOut:
    return await get_user_career_stats(db, current_user.id, trend_limit=trend_limit)


@router.get("/rounds", response_model=list[GameRoundHistoryOut])
async def api_round_history(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[GameRoundHistoryOut]:
    return await get_user_round_history(db, current_user.id, limit=limit, offset=offset)


@router.get("/rounds/paged", response_model=PaginatedRoundHistoryOut)
async def api_round_history_paged(
    limit: int = Query(15, ge=1, le=100),
    offset: int = Query(0, ge=0),
    role: Literal["all", "dealer", "player"] = Query("all"),
    result: Literal["all", "win", "lose", "push", "fold"] = Query("all"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PaginatedRoundHistoryOut:
    return await get_user_round_history_paged(
        db,
        current_user.id,
        limit=limit,
        offset=offset,
        role=role,
        result=result,
    )


@router.get("/chips", response_model=list[ChipLogOut])
async def api_chip_logs(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ChipLogOut]:
    logs = await get_user_chip_logs(db, current_user.id, limit=limit, offset=offset)
    return [ChipLogOut.model_validate(log) for log in logs]


@router.get("/chips/paged", response_model=PaginatedChipLogsOut)
async def api_chip_logs_paged(
    limit: int = Query(25, ge=1, le=200),
    offset: int = Query(0, ge=0),
    biz_type: str | None = Query(default=None, max_length=32),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PaginatedChipLogsOut:
    return await get_user_chip_logs_paged(
        db,
        current_user.id,
        limit=limit,
        offset=offset,
        biz_type=biz_type,
    )
