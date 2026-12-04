from datetime import datetime

from fastapi import APIRouter, Body, Depends, Path, Query, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin_deps import (
    admin_bearer_scheme,
    extract_admin_client_ip,
    get_current_admin,
    rate_limit_admin_auth,
    rate_limit_admin_captcha,
)
from app.captcha import captcha_store, verify_captcha_or_raise
from app.config import settings
from app.database import get_db
from app.models.admin import AdminUser
from app.schemas.auth import CaptchaResponse
from app.schemas.admin import (
    AdminAbortRoundRequest,
    AdminAbortRoundResponse,
    AdminActionResponse,
    AdminAdjustChipsRequest,
    AdminAdjustChipsResponse,
    AdminAuditLogListResponse,
    AdminBanUserRequest,
    AdminBanUserResponse,
    AdminChangePasswordRequest,
    AdminChipLogListResponse,
    AdminForceCloseRoomRequest,
    AdminForceCloseRoomResponse,
    AdminKickUserRequest,
    AdminKickUserResponse,
    AdminLoginRequest,
    AdminLoginResponse,
    AdminProfile,
    AdminReopenRoomRequest,
    AdminResetUserPasswordRequest,
    AdminRoomCreateRequest,
    AdminRoomItem,
    AdminRoomListResponse,
    AdminRoomUpdateRequest,
    AdminRoundDetail,
    AdminRoundListResponse,
    AdminTableSnapshot,
    AdminUnbanUserRequest,
    AdminUserDetail,
    AdminUserItem,
    AdminUserListResponse,
    DashboardOverview,
)
from app.services.admin_service import (
    abort_table_round,
    adjust_user_chips,
    authenticate_admin,
    ban_user,
    change_admin_password,
    create_admin_room,
    force_close_admin_room,
    get_admin_round_detail,
    get_dashboard_overview,
    get_live_table,
    get_user_detail,
    kick_table_user,
    list_admin_audit_logs,
    list_admin_chip_logs,
    list_admin_rooms,
    list_admin_rounds,
    list_live_tables,
    list_users,
    reopen_admin_room,
    logout_admin,
    reset_user_password,
    unban_user,
    update_admin_room,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])


# ---------- Health ----------


@router.get("/health")
async def admin_health_check() -> dict[str, str]:
    return {"status": "ok", "app": settings.APP_NAME, "role": "admin"}


# ---------- Auth ----------


@router.get(
    "/auth/captcha",
    response_model=CaptchaResponse,
    dependencies=[Depends(rate_limit_admin_captcha)],
)
async def api_admin_get_captcha(response: Response) -> CaptchaResponse:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    challenge = captcha_store.create_challenge("admin_login", theme="admin")
    return CaptchaResponse.model_validate(challenge)


@router.post(
    "/auth/login",
    response_model=AdminLoginResponse,
    dependencies=[Depends(rate_limit_admin_auth)],
)
async def api_admin_login(
    req: AdminLoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AdminLoginResponse:
    verify_captcha_or_raise(req.captcha_id, req.captcha_code, scene="admin_login")
    return await authenticate_admin(db, req, ip_address=extract_admin_client_ip(request))


@router.post("/auth/logout", response_model=AdminActionResponse)
async def api_admin_logout(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(admin_bearer_scheme),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminActionResponse:
    raw_token = credentials.credentials if credentials is not None else None
    return await logout_admin(
        db,
        current_admin,
        raw_token=raw_token,
        ip_address=extract_admin_client_ip(request),
    )


@router.get("/auth/me", response_model=AdminProfile)
async def api_admin_me(
    current_admin: AdminUser = Depends(get_current_admin),
) -> AdminProfile:
    return AdminProfile.model_validate(current_admin)


@router.post("/auth/change-password", response_model=AdminActionResponse)
async def api_admin_change_password(
    req: AdminChangePasswordRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(admin_bearer_scheme),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminActionResponse:
    raw_token = credentials.credentials if credentials is not None else None
    return await change_admin_password(
        db,
        current_admin,
        req,
        raw_token=raw_token,
        ip_address=extract_admin_client_ip(request),
    )


# ---------- Dashboard ----------


@router.get("/dashboard/overview", response_model=DashboardOverview)
async def api_admin_dashboard_overview(
    _current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> DashboardOverview:
    return await get_dashboard_overview(db)


# ---------- Users ----------


@router.get("/users", response_model=AdminUserListResponse)
async def api_admin_list_users(
    q: str | None = Query(default=None, max_length=100),
    is_banned: bool | None = Query(default=None),
    include_bots: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUserListResponse:
    return await list_users(
        db,
        q=q,
        is_banned=is_banned,
        include_bots=include_bots,
        limit=limit,
        offset=offset,
    )


@router.get("/users/{user_id}", response_model=AdminUserDetail)
async def api_admin_get_user(
    user_id: int = Path(..., ge=1),
    _current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUserDetail:
    return await get_user_detail(db, user_id)


@router.post("/users/{user_id}/ban", response_model=AdminBanUserResponse)
async def api_admin_ban_user(
    req: AdminBanUserRequest,
    request: Request,
    user_id: int = Path(..., ge=1),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminBanUserResponse:
    return await ban_user(
        db,
        current_admin,
        user_id,
        req,
        ip_address=extract_admin_client_ip(request),
    )


@router.post("/users/{user_id}/unban", response_model=AdminUserItem)
async def api_admin_unban_user(
    request: Request,
    user_id: int = Path(..., ge=1),
    req: AdminUnbanUserRequest | None = Body(default=None),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUserItem:
    return await unban_user(
        db,
        current_admin,
        user_id,
        req or AdminUnbanUserRequest(),
        ip_address=extract_admin_client_ip(request),
    )


@router.post("/users/{user_id}/reset-password", response_model=AdminActionResponse)
async def api_admin_reset_user_password(
    req: AdminResetUserPasswordRequest,
    request: Request,
    user_id: int = Path(..., ge=1),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminActionResponse:
    return await reset_user_password(
        db,
        current_admin,
        user_id,
        req,
        ip_address=extract_admin_client_ip(request),
    )


@router.post("/users/{user_id}/adjust-chips", response_model=AdminAdjustChipsResponse)
async def api_admin_adjust_user_chips(
    req: AdminAdjustChipsRequest,
    request: Request,
    user_id: int = Path(..., ge=1),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminAdjustChipsResponse:
    return await adjust_user_chips(
        db,
        current_admin,
        user_id,
        req,
        ip_address=extract_admin_client_ip(request),
    )


# ---------- Rooms ----------


@router.get("/rooms", response_model=AdminRoomListResponse)
async def api_admin_list_rooms(
    status_filter: str | None = Query(default=None, alias="status", max_length=20),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminRoomListResponse:
    return await list_admin_rooms(
        db,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post("/rooms", response_model=AdminRoomItem, status_code=status.HTTP_201_CREATED)
async def api_admin_create_room(
    req: AdminRoomCreateRequest,
    request: Request,
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminRoomItem:
    return await create_admin_room(
        db,
        current_admin,
        req,
        ip_address=extract_admin_client_ip(request),
    )


@router.patch("/rooms/{room_id}", response_model=AdminRoomItem)
async def api_admin_update_room(
    req: AdminRoomUpdateRequest,
    request: Request,
    room_id: int = Path(..., ge=1),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminRoomItem:
    return await update_admin_room(
        db,
        current_admin,
        room_id,
        req,
        ip_address=extract_admin_client_ip(request),
    )


@router.post("/rooms/{room_id}/force-close", response_model=AdminForceCloseRoomResponse)
async def api_admin_force_close_room(
    request: Request,
    room_id: int = Path(..., ge=1),
    req: AdminForceCloseRoomRequest | None = Body(default=None),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminForceCloseRoomResponse:
    return await force_close_admin_room(
        db,
        current_admin,
        room_id,
        req or AdminForceCloseRoomRequest(),
        ip_address=extract_admin_client_ip(request),
    )


@router.post("/rooms/{room_id}/reopen", response_model=AdminRoomItem)
async def api_admin_reopen_room(
    request: Request,
    room_id: int = Path(..., ge=1),
    req: AdminReopenRoomRequest | None = Body(default=None),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminRoomItem:
    return await reopen_admin_room(
        db,
        current_admin,
        room_id,
        req or AdminReopenRoomRequest(),
        ip_address=extract_admin_client_ip(request),
    )


# ---------- Live Tables ----------


@router.get("/tables", response_model=list[AdminTableSnapshot])
async def api_admin_list_tables(
    request: Request,
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> list[AdminTableSnapshot]:
    return await list_live_tables(
        db,
        admin=current_admin,
        ip_address=extract_admin_client_ip(request),
    )


@router.get("/tables/{room_id}", response_model=AdminTableSnapshot)
async def api_admin_get_table(
    request: Request,
    room_id: int = Path(..., ge=1),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminTableSnapshot:
    return await get_live_table(
        db,
        room_id,
        admin=current_admin,
        ip_address=extract_admin_client_ip(request),
    )


@router.post("/tables/{room_id}/abort-round", response_model=AdminAbortRoundResponse)
async def api_admin_abort_round(
    request: Request,
    room_id: int = Path(..., ge=1),
    req: AdminAbortRoundRequest | None = Body(default=None),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminAbortRoundResponse:
    return await abort_table_round(
        db,
        current_admin,
        room_id,
        req or AdminAbortRoundRequest(),
        ip_address=extract_admin_client_ip(request),
    )


@router.post("/tables/{room_id}/kick/{user_id}", response_model=AdminKickUserResponse)
async def api_admin_kick_user(
    request: Request,
    room_id: int = Path(..., ge=1),
    user_id: int = Path(..., ge=1),
    req: AdminKickUserRequest | None = Body(default=None),
    current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminKickUserResponse:
    resolved_req = req or AdminKickUserRequest()
    return await kick_table_user(
        db,
        current_admin,
        room_id,
        user_id,
        resolved_req.reason,
        ip_address=extract_admin_client_ip(request),
    )


# ---------- Rounds ----------


@router.get("/rounds", response_model=AdminRoundListResponse)
async def api_admin_list_rounds(
    room_id: int | None = Query(default=None, ge=1),
    user_id: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status", max_length=20),
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminRoundListResponse:
    return await list_admin_rounds(
        db,
        room_id=room_id,
        user_id=user_id,
        status_filter=status_filter,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )


@router.get("/rounds/{round_id}", response_model=AdminRoundDetail)
async def api_admin_get_round_detail(
    round_id: int = Path(..., ge=1),
    _current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminRoundDetail:
    return await get_admin_round_detail(db, round_id)


# ---------- Chip Logs ----------


@router.get("/chip-logs", response_model=AdminChipLogListResponse)
async def api_admin_list_chip_logs(
    user_id: int | None = Query(default=None, ge=1),
    round_id: int | None = Query(default=None, ge=1),
    biz_type: str | None = Query(default=None, max_length=30),
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminChipLogListResponse:
    return await list_admin_chip_logs(
        db,
        user_id=user_id,
        round_id=round_id,
        biz_type=biz_type,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )


# ---------- Audit Logs ----------


@router.get("/audit-logs", response_model=AdminAuditLogListResponse)
async def api_admin_list_audit_logs(
    admin_username: str | None = Query(default=None, max_length=50),
    action: str | None = Query(default=None, max_length=64),
    target_type: str | None = Query(default=None, max_length=32),
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _current_admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminAuditLogListResponse:
    return await list_admin_audit_logs(
        db,
        admin_username=admin_username,
        action=action,
        target_type=target_type,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )
