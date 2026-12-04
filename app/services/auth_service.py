import secrets

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.game import ChipLog
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, UpgradeGuestRequest
from app.security import (
    create_access_token,
    hash_password,
    login_attempt_tracker,
    verify_dummy_password,
    verify_password,
)
from app.services.bot_service import is_bot_username

GUEST_USERNAME_PREFIX = "guest_"


def is_guest_username(username: str) -> bool:
    return username.strip().lower().startswith(GUEST_USERNAME_PREFIX)


async def register_user(db: AsyncSession, req: RegisterRequest) -> tuple[User, str]:
    username = req.username.strip()
    nickname = req.nickname.strip()

    if is_bot_username(username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="用户名不能以保留前缀 bot_ 开头",
        )
    if is_guest_username(username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="用户名不能以保留前缀 guest_ 开头",
        )

    existing = await db.scalar(select(User).where(User.username == username))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="用户名已被注册",
        )

    user = User(
        username=username,
        nickname=nickname,
        password_hash=hash_password(req.password),
        chips=settings.INITIAL_CHIPS,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="用户名已被注册",
        )

    db.add(
        ChipLog(
            user_id=user.id,
            round_id=None,
            change_amount=settings.INITIAL_CHIPS,
            balance_after=user.chips,
            biz_type="REGISTER_BONUS",
            remark="新用户注册赠送初始筹码",
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="用户名已被注册",
        )
    await db.refresh(user)

    token = create_access_token(user.id, user.username, token_version=user.token_version)
    return user, token


async def authenticate_user(db: AsyncSession, req: LoginRequest) -> tuple[User, str]:
    username = req.username.strip()
    if is_bot_username(username):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="系统人机账号禁止登录",
        )

    lockout_remaining = login_attempt_tracker.get_lockout_remaining(username)
    if lockout_remaining > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"登录失败次数过多，账号已临时锁定，请 {lockout_remaining} 秒后再试",
            headers={"Retry-After": str(lockout_remaining)},
        )

    user = await db.scalar(select(User).where(User.username == username))
    if user is None:
        verify_dummy_password(req.password)
        locked_for = login_attempt_tracker.record_failure(username)
        if locked_for > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"登录失败次数过多，账号已临时锁定，请 {locked_for} 秒后再试",
                headers={"Retry-After": str(locked_for)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    if not verify_password(req.password, user.password_hash):
        locked_for = login_attempt_tracker.record_failure(username)
        if locked_for > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"登录失败次数过多，账号已临时锁定，请 {locked_for} 秒后再试",
                headers={"Retry-After": str(locked_for)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    if user.is_banned:
        reason_suffix = f"：{user.banned_reason}" if user.banned_reason else ""
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"账号已被封禁{reason_suffix}",
        )

    login_attempt_tracker.record_success(username)
    token = create_access_token(user.id, user.username, token_version=user.token_version)
    return user, token


async def create_guest_user(db: AsyncSession) -> tuple[User, str]:
    if not settings.GUEST_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="游客试玩功能暂未开启",
        )

    initial_chips = max(0, int(settings.GUEST_INITIAL_CHIPS))
    for _ in range(5):
        rand_hex = secrets.token_hex(4)
        username = f"{GUEST_USERNAME_PREFIX}{rand_hex}"
        suffix = str(secrets.randbelow(9000) + 1000)
        nickname = f"游客_{suffix}"
        random_secret = f"Gst_{secrets.token_urlsafe(24)}"
        user = User(
            username=username,
            nickname=nickname,
            password_hash=hash_password(random_secret),
            chips=initial_chips,
        )
        db.add(user)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            continue

        if initial_chips > 0:
            db.add(
                ChipLog(
                    user_id=user.id,
                    round_id=None,
                    change_amount=initial_chips,
                    balance_after=user.chips,
                    biz_type="GUEST_INIT",
                    remark="游客试玩赠送初始筹码",
                )
            )
        await db.commit()
        await db.refresh(user)
        token = create_access_token(user.id, user.username, token_version=user.token_version)
        return user, token

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="创建游客账号失败，请重试",
    )


async def upgrade_guest_user(
    db: AsyncSession,
    user_id: int,
    req: UpgradeGuestRequest,
) -> tuple[User, str]:
    """
    Upgrade a sandbox guest into a brand-new formal account with standard INITIAL_CHIPS (10,000)
    and completely clean career history (zero trial chip/win-rate carryover), retiring the old guest.
    """
    new_username = req.username.strip()
    new_nickname = req.nickname.strip()

    if is_bot_username(new_username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="用户名不能以保留前缀 bot_ 开头",
        )
    if is_guest_username(new_username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="正式账号用户名不能以 guest_ 开头",
        )

    stmt = select(User).where(User.id == user_id).with_for_update()
    guest_user = await db.scalar(stmt)
    if guest_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    if not is_guest_username(guest_user.username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="当前账号已经是正式账号，无需重复绑定",
        )

    conflict = await db.scalar(select(User.id).where(User.username == new_username))
    if conflict is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该用户名已被注册，请换一个",
        )

    formal_user = User(
        username=new_username,
        nickname=new_nickname,
        password_hash=hash_password(req.password),
        chips=settings.INITIAL_CHIPS,
    )
    db.add(formal_user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该用户名已被注册，请换一个",
        )

    db.add(
        ChipLog(
            user_id=formal_user.id,
            round_id=None,
            change_amount=settings.INITIAL_CHIPS,
            balance_after=formal_user.chips,
            biz_type="REGISTER_BONUS",
            remark="游客升级正式账号 · 发放标准初始筹码（试玩筹码不带入正式服）",
        )
    )

    # Permanently retire the sandbox guest so it cannot be reused or replayed
    guest_user.is_banned = True
    guest_user.banned_reason = f"已升级为正式账号 {new_username}"
    guest_user.token_version += 1

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该用户名已被注册，请换一个",
        )
    await db.refresh(formal_user)
    token = create_access_token(
        formal_user.id,
        formal_user.username,
        token_version=formal_user.token_version,
    )
    return formal_user, token
