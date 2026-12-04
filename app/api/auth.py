from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    bearer_scheme,
    check_guest_create_rate_limit,
    get_current_user,
    rate_limit_auth,
    rate_limit_captcha,
)
from app.captcha import captcha_store, verify_captcha_or_raise
from app.database import get_db
from app.game.room_manager import AdminConflictError, RoomCloseConflictError, room_manager
from app.models.room import Room
from app.models.user import User
from app.schemas.auth import (
    AuthResponse,
    CaptchaResponse,
    GuestLoginRequest,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    ReliefClaimResponse,
    ReliefStatusResponse,
    UpgradeGuestRequest,
    UserProfile,
)
from app.security import revoke_access_token
from app.services.auth_service import (
    authenticate_user,
    create_guest_user,
    register_user,
    upgrade_guest_user,
)
from app.services.ledger_service import (
    ReliefNotEligibleError,
    UserNotFoundError,
    claim_bankruptcy_relief,
    get_relief_status,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get(
    "/captcha",
    response_model=CaptchaResponse,
    dependencies=[Depends(rate_limit_captcha)],
)
async def api_get_captcha(
    response: Response,
    scene: Literal["login", "register", "guest", "upgrade_guest"] = Query("login"),
) -> CaptchaResponse:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    challenge = captcha_store.create_challenge(scene, theme="casino")
    return CaptchaResponse.model_validate(challenge)


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_auth)],
)
async def api_register(req: RegisterRequest, db: AsyncSession = Depends(get_db)) -> AuthResponse:
    verify_captcha_or_raise(req.captcha_id, req.captcha_code, scene="register")
    user, token = await register_user(db, req)
    return AuthResponse(access_token=token, user=UserProfile.model_validate(user))


@router.post(
    "/login",
    response_model=AuthResponse,
    dependencies=[Depends(rate_limit_auth)],
)
async def api_login(req: LoginRequest, db: AsyncSession = Depends(get_db)) -> AuthResponse:
    verify_captcha_or_raise(req.captcha_id, req.captcha_code, scene="login")
    user, token = await authenticate_user(db, req)
    return AuthResponse(access_token=token, user=UserProfile.model_validate(user))


@router.post(
    "/guest",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_auth)],
)
async def api_guest_login(
    request: Request,
    req: GuestLoginRequest | None = Body(default=None),
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    verify_captcha_or_raise(
        req.captcha_id if req is not None else None,
        req.captcha_code if req is not None else None,
        scene="guest",
    )
    check_guest_create_rate_limit(request)
    user, token = await create_guest_user(db)
    return AuthResponse(access_token=token, user=UserProfile.model_validate(user))


@router.post(
    "/upgrade-guest",
    response_model=AuthResponse,
)
async def api_upgrade_guest(
    req: UpgradeGuestRequest,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    if room_manager.is_user_in_active_round(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="当前正在牌局进行中，请等待本局结束后再升级正式账号",
        )
    verify_captcha_or_raise(req.captcha_id, req.captcha_code, scene="upgrade_guest")
    retired_guest_id = current_user.id
    formal_user, new_token = await upgrade_guest_user(db, retired_guest_id, req)
    if credentials is not None:
        revoke_access_token(credentials.credentials)

    # Cleanly vacate & disconnect the retired guest sandbox session and close its idle practice room
    await room_manager.admin_handle_user_banned(
        retired_guest_id,
        reason="游客账号已升级为正式账号",
    )
    guest_rooms = (
        await db.scalars(
            select(Room).where(Room.status == "active", Room.created_by == retired_guest_id)
        )
    ).all()
    for groom in guest_rooms:
        async def _close_sandbox_room(target_room: Room = groom) -> bool:
            target_room.status = "closed"
            await db.commit()
            return True

        try:
            await room_manager.close_room(groom.id, _close_sandbox_room)
        except RoomCloseConflictError:
            pass

    return AuthResponse(access_token=new_token, user=UserProfile.model_validate(formal_user))


@router.post("/logout", response_model=LogoutResponse)
async def api_logout(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    _current_user: User = Depends(get_current_user),
) -> LogoutResponse:
    if credentials is not None:
        revoke_access_token(credentials.credentials)
    return LogoutResponse()


@router.get("/me", response_model=UserProfile)
async def api_me(current_user: User = Depends(get_current_user)) -> UserProfile:
    return UserProfile.model_validate(current_user)


@router.get("/relief/status", response_model=ReliefStatusResponse)
async def api_relief_status(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReliefStatusResponse:
    in_active_round = room_manager.is_user_in_active_round(current_user.id)
    try:
        info = await get_relief_status(
            db,
            current_user.id,
            in_active_round=in_active_round,
        )
    except UserNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return ReliefStatusResponse.model_validate(info)


@router.post("/relief/claim", response_model=ReliefClaimResponse)
async def api_relief_claim(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReliefClaimResponse:
    async def _apply_claim() -> tuple[int, dict[str, object]]:
        res = await claim_bankruptcy_relief(db, current_user.id)
        return int(res["chips"]), res

    try:
        sync_res = await room_manager.sync_user_relief_chips(
            current_user.id,
            apply_db_claim=_apply_claim,
        )
    except AdminConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ReliefNotEligibleError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message)
    except UserNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    return ReliefClaimResponse.model_validate(sync_res["result"])
