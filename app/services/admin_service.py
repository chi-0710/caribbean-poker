import logging
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, desc, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.game.room_manager import AdminConflictError, AdminNotFoundError, room_manager
from app.models.admin import AdminAuditLog, AdminUser
from app.models.game import ChipLog, GameRound, RoundPlayer
from app.models.room import Room
from app.models.user import User, utc_now
from app.schemas.admin import (
    AdminAbortRoundRequest,
    AdminAbortRoundResponse,
    AdminActionResponse,
    AdminAdjustChipsRequest,
    AdminAdjustChipsResponse,
    AdminAuditLogItem,
    AdminAuditLogListResponse,
    AdminBanUserRequest,
    AdminBanUserResponse,
    AdminChangePasswordRequest,
    AdminChipLogItem,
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
    AdminRoundItem,
    AdminRoundListResponse,
    AdminRoundPlayerOut,
    AdminTableSnapshot,
    AdminUnbanUserRequest,
    AdminUserDetail,
    AdminUserItem,
    AdminUserListResponse,
    AdminUserStats,
    DashboardOverview,
    DashboardRoomOnlineItem,
)
from app.security import (
    admin_login_attempt_tracker,
    create_admin_access_token,
    hash_password,
    revoke_admin_access_token,
    verify_dummy_password,
    verify_password,
)
from app.services.bot_service import is_bot_username
from app.services.ledger_service import (
    InsufficientChipsError,
    UserNotFoundError,
    admin_adjust_chips,
)

logger = logging.getLogger(__name__)

_SENSITIVE_AUDIT_KEYS = ("password", "secret", "token")
_TABLE_INSPECT_AUDIT_COOLDOWN_SECONDS = 60.0
_table_inspect_audit_ts: dict[tuple[int, int], float] = {}


def reset_table_inspect_audit_cache() -> None:
    _table_inspect_audit_ts.clear()


def _should_audit_table_inspect(admin_id: int, room_id: int) -> bool:
    now = time.monotonic()
    key = (admin_id, room_id)
    last_ts = _table_inspect_audit_ts.get(key)
    if last_ts is not None and (now - last_ts) < _TABLE_INSPECT_AUDIT_COOLDOWN_SECONDS:
        return False
    if len(_table_inspect_audit_ts) > 2000:
        cutoff = now - _TABLE_INSPECT_AUDIT_COOLDOWN_SECONDS
        stale = [k for k, ts in _table_inspect_audit_ts.items() if ts < cutoff]
        for k in stale:
            _table_inspect_audit_ts.pop(k, None)
    _table_inspect_audit_ts[key] = now
    return True


def _sanitize_audit_detail(detail: dict[str, Any] | None) -> dict[str, Any] | None:
    if detail is None:
        return None
    sanitized: dict[str, Any] = {}
    for key, value in detail.items():
        lower_key = str(key).lower()
        if any(s in lower_key for s in _SENSITIVE_AUDIT_KEYS):
            continue
        if isinstance(value, dict):
            sanitized[key] = _sanitize_audit_detail(value)
        else:
            sanitized[key] = value
    return sanitized


def _human_user_filter():
    return ~func.lower(User.username).startswith("bot_")


def _formal_user_filter():
    return and_(
        ~func.lower(User.username).startswith("bot_"),
        ~func.lower(User.username).startswith("guest_"),
    )


def _today_utc_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


# ---------- Bootstrap & Audit Logging ----------


async def ensure_bootstrap_admin(db: AsyncSession) -> AdminUser | None:
    """
    Idempotently initialize the bootstrap superadmin from settings.
    - Existing admin is NOT overwritten unless ADMIN_BOOTSTRAP_FORCE_RESET=True.
    - When ADMIN_BOOTSTRAP_FORCE_RESET=True, updates password & increments token_version.
    - Validates bootstrap password length (8..72 bytes) whenever creating or resetting.
    """
    if not settings.ADMIN_ENABLED:
        return None

    username = settings.ADMIN_BOOTSTRAP_USERNAME.strip()
    password = settings.ADMIN_BOOTSTRAP_PASSWORD
    display_name = settings.ADMIN_BOOTSTRAP_DISPLAY_NAME.strip() or "系统管理员"

    if not username:
        return None

    existing = await db.scalar(
        select(AdminUser).where(AdminUser.username == username).with_for_update()
    )
    if existing is not None and not settings.ADMIN_BOOTSTRAP_FORCE_RESET:
        return existing

    if not password:
        if existing is None:
            logger.warning(
                "ADMIN_BOOTSTRAP_PASSWORD is empty; skipping bootstrap admin '%s' creation.",
                username,
            )
        return existing

    if len(password) < 8 or len(password.encode("utf-8")) > 72:
        raise ValueError("ADMIN_BOOTSTRAP_PASSWORD 长度必须在 8 位字符到 72 字节之间")

    if existing is None:
        admin = AdminUser(
            username=username,
            display_name=display_name,
            password_hash=hash_password(password),
            role="superadmin",
            is_active=True,
            token_version=1,
        )
        db.add(admin)
        try:
            await db.commit()
            await db.refresh(admin)
            logger.info("Bootstrapped initial superadmin '%s'.", username)
            return admin
        except IntegrityError:
            await db.rollback()
            return await db.scalar(select(AdminUser).where(AdminUser.username == username))

    # ADMIN_BOOTSTRAP_FORCE_RESET is True
    existing.password_hash = hash_password(password)
    existing.display_name = display_name
    existing.role = "superadmin"
    existing.is_active = True
    existing.token_version += 1
    await db.commit()
    await db.refresh(existing)
    logger.info("Force-reset bootstrap superadmin '%s' (tv=%s).", username, existing.token_version)
    return existing


async def record_audit_log(
    db: AsyncSession,
    *,
    admin: AdminUser | None = None,
    admin_id: int | None = None,
    admin_username: str | None = None,
    action: str,
    target_type: str,
    target_id: str | int | None = None,
    detail: dict[str, Any] | None = None,
    ip_address: str = "unknown",
    commit: bool = True,
) -> AdminAuditLog:
    resolved_admin_id = admin.id if admin is not None else admin_id
    resolved_username = (
        admin.username if admin is not None else (admin_username or "system")
    )
    log_entry = AdminAuditLog(
        admin_id=resolved_admin_id,
        admin_username=resolved_username[:50],
        action=action[:64],
        target_type=target_type[:32],
        target_id=str(target_id)[:64] if target_id is not None else None,
        detail=_sanitize_audit_detail(detail),
        ip_address=(ip_address or "unknown")[:64],
    )
    db.add(log_entry)
    if commit:
        await db.commit()
        await db.refresh(log_entry)
    return log_entry


# ---------- 1. Admin Auth & Account ----------


async def authenticate_admin(
    db: AsyncSession,
    req: AdminLoginRequest,
    ip_address: str,
) -> AdminLoginResponse:
    username = req.username.strip()

    lockout_remaining = admin_login_attempt_tracker.get_lockout_remaining(username)
    if lockout_remaining > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"管理员登录失败次数过多，已临时锁定，请 {lockout_remaining} 秒后再试",
            headers={"Retry-After": str(lockout_remaining)},
        )

    admin = await db.scalar(select(AdminUser).where(AdminUser.username == username))
    if admin is None:
        verify_dummy_password(req.password)
        locked_for = admin_login_attempt_tracker.record_failure(username)
        await record_audit_log(
            db,
            admin_id=None,
            admin_username=username,
            action="ADMIN_LOGIN_FAILED",
            target_type="admin",
            target_id=None,
            detail={"reason": "invalid_credentials"},
            ip_address=ip_address,
            commit=True,
        )
        if locked_for > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"管理员登录失败次数过多，已临时锁定，请 {locked_for} 秒后再试",
                headers={"Retry-After": str(locked_for)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理员用户名或密码错误",
        )

    if not verify_password(req.password, admin.password_hash):
        locked_for = admin_login_attempt_tracker.record_failure(username)
        await record_audit_log(
            db,
            admin=admin,
            action="ADMIN_LOGIN_FAILED",
            target_type="admin",
            target_id=admin.id,
            detail={"reason": "invalid_credentials"},
            ip_address=ip_address,
            commit=True,
        )
        if locked_for > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"管理员登录失败次数过多，已临时锁定，请 {locked_for} 秒后再试",
                headers={"Retry-After": str(locked_for)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理员用户名或密码错误",
        )

    if not admin.is_active:
        await record_audit_log(
            db,
            admin=admin,
            action="ADMIN_LOGIN_BLOCKED",
            target_type="admin",
            target_id=admin.id,
            detail={"reason": "inactive"},
            ip_address=ip_address,
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="管理员账号已被停用",
        )

    admin_login_attempt_tracker.record_success(username)
    admin.last_login_at = utc_now()
    await record_audit_log(
        db,
        admin=admin,
        action="ADMIN_LOGIN",
        target_type="admin",
        target_id=admin.id,
        detail={"role": admin.role},
        ip_address=ip_address,
        commit=False,
    )
    await db.commit()
    await db.refresh(admin)

    token = create_admin_access_token(
        admin_id=admin.id,
        username=admin.username,
        role=admin.role,
        token_version=admin.token_version,
    )
    return AdminLoginResponse(
        access_token=token,
        expires_in=settings.ADMIN_TOKEN_EXPIRE_MINUTES * 60,
        admin=AdminProfile.model_validate(admin),
    )


async def logout_admin(
    db: AsyncSession,
    admin: AdminUser,
    raw_token: str | None,
    ip_address: str,
) -> AdminActionResponse:
    if raw_token:
        revoke_admin_access_token(raw_token)
    await record_audit_log(
        db,
        admin=admin,
        action="ADMIN_LOGOUT",
        target_type="admin",
        target_id=admin.id,
        detail=None,
        ip_address=ip_address,
        commit=True,
    )
    return AdminActionResponse(message="管理员已退出登录")


async def change_admin_password(
    db: AsyncSession,
    admin: AdminUser,
    req: AdminChangePasswordRequest,
    raw_token: str | None,
    ip_address: str,
) -> AdminActionResponse:
    if not verify_password(req.current_password, admin.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="当前密码不正确",
        )

    admin.password_hash = hash_password(req.new_password)
    admin.token_version += 1
    await record_audit_log(
        db,
        admin=admin,
        action="ADMIN_CHANGE_PASSWORD",
        target_type="admin",
        target_id=admin.id,
        detail={"new_token_version": admin.token_version},
        ip_address=ip_address,
        commit=False,
    )
    await db.commit()
    if raw_token:
        revoke_admin_access_token(raw_token)
    return AdminActionResponse(message="管理员密码已修改，请重新登录")


# ---------- 2. Dashboard Overview ----------


async def get_dashboard_overview(db: AsyncSession) -> DashboardOverview:
    today_start = _today_utc_start()
    formal_filter = _formal_user_filter()

    total_users = int(await db.scalar(select(func.count(User.id)).where(formal_filter)) or 0)
    banned_users = int(
        await db.scalar(
            select(func.count(User.id)).where(formal_filter, User.is_banned.is_(True))
        )
        or 0
    )
    today_new_users = int(
        await db.scalar(
            select(func.count(User.id)).where(formal_filter, User.created_at >= today_start)
        )
        or 0
    )
    total_chips = int(
        await db.scalar(select(func.coalesce(func.sum(User.chips), 0)).where(formal_filter))
        or 0
    )

    active_rooms = (
        await db.scalars(
            select(Room).where(Room.status == "active").order_by(Room.id.asc())
        )
    ).all()

    total_rounds_count = int(
        await db.scalar(
            select(func.count(GameRound.id)).where(GameRound.status == "settled")
        )
        or 0
    )
    today_rounds_count = int(
        await db.scalar(
            select(func.count(GameRound.id)).where(
                GameRound.status == "settled",
                GameRound.settled_at >= today_start,
            )
        )
        or 0
    )
    today_dealer_net_profit = int(
        await db.scalar(
            select(func.coalesce(func.sum(GameRound.dealer_net_profit), 0)).where(
                GameRound.status == "settled",
                GameRound.settled_at >= today_start,
            )
        )
        or 0
    )

    ws_stats = room_manager.broadcaster.get_global_stats()
    live_stats = room_manager.get_all_live_stats()
    ws_rooms = ws_stats.get("rooms", {})

    live_rooms: list[DashboardRoomOnlineItem] = []
    playing_tables_count = 0
    for room in active_rooms:
        t_stat = live_stats.get(room.id, {})
        w_stat = ws_rooms.get(room.id, {})
        phase = str(t_stat.get("phase", "WAITING"))
        if phase != "WAITING":
            playing_tables_count += 1
        live_rooms.append(
            DashboardRoomOnlineItem(
                room_id=room.id,
                room_name=room.name,
                phase=phase,
                has_dealer=bool(t_stat.get("has_dealer", False)),
                dealer_nickname=t_stat.get("dealer_nickname"),
                player_count=int(t_stat.get("player_count", 0)),
                max_players=6,
                online_connections=int(w_stat.get("connections", 0)),
                online_users=int(w_stat.get("online_users", 0)),
            )
        )

    return DashboardOverview(
        total_users=total_users,
        banned_users=banned_users,
        today_new_users=today_new_users,
        total_chips_in_circulation=total_chips,
        online_connections=int(ws_stats.get("total_connections", 0)),
        online_users_count=int(ws_stats.get("online_users_count", 0)),
        active_rooms_count=len(active_rooms),
        playing_tables_count=playing_tables_count,
        today_rounds_count=today_rounds_count,
        total_rounds_count=total_rounds_count,
        today_dealer_net_profit=today_dealer_net_profit,
        live_rooms=live_rooms,
        server_time=utc_now(),
    )


# ---------- 3. User Management & Chip Adjustment ----------


def _build_user_item(user: User, online_user_ids: set[int]) -> AdminUserItem:
    return AdminUserItem(
        id=user.id,
        username=user.username,
        nickname=user.nickname,
        chips=user.chips,
        is_bot=is_bot_username(user.username),
        is_banned=user.is_banned,
        banned_reason=user.banned_reason,
        banned_at=user.banned_at,
        token_version=user.token_version,
        is_online=user.id in online_user_ids,
        seated_room_id=room_manager.find_user_seated_room(user.id),
        created_at=user.created_at,
    )


async def list_users(
    db: AsyncSession,
    *,
    q: str | None = None,
    is_banned: bool | None = None,
    include_bots: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> AdminUserListResponse:
    filters = []
    if not include_bots:
        filters.append(_human_user_filter())
    if is_banned is not None:
        filters.append(User.is_banned.is_(is_banned))
    if q and q.strip():
        kw = q.strip()
        like_pat = f"%{kw.lower()}%"
        conds = [
            func.lower(User.username).like(like_pat),
            func.lower(User.nickname).like(like_pat),
        ]
        if kw.isdigit():
            conds.append(User.id == int(kw))
        filters.append(or_(*conds))

    total = int(
        await db.scalar(select(func.count(User.id)).where(*filters)) or 0
    )
    users = (
        await db.scalars(
            select(User)
            .where(*filters)
            .order_by(desc(User.id))
            .offset(offset)
            .limit(limit)
        )
    ).all()

    online_ids = set(room_manager.broadcaster.get_global_stats().get("online_user_ids", []))
    items = [_build_user_item(u, online_ids) for u in users]
    return AdminUserListResponse(items=items, total=total, limit=limit, offset=offset)


async def get_user_detail(db: AsyncSession, user_id: int) -> AdminUserDetail:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    rounds_as_dealer = int(
        await db.scalar(
            select(func.count(GameRound.id)).where(
                GameRound.dealer_user_id == user_id,
                GameRound.status == "settled",
            )
        )
        or 0
    )
    dealer_profit = int(
        await db.scalar(
            select(func.coalesce(func.sum(GameRound.dealer_net_profit), 0)).where(
                GameRound.dealer_user_id == user_id,
                GameRound.status == "settled",
            )
        )
        or 0
    )
    rounds_as_player = int(
        await db.scalar(
            select(func.count(RoundPlayer.id))
            .join(GameRound, GameRound.id == RoundPlayer.round_id)
            .where(
                RoundPlayer.user_id == user_id,
                GameRound.status == "settled",
            )
        )
        or 0
    )
    player_profit = int(
        await db.scalar(
            select(func.coalesce(func.sum(RoundPlayer.net_profit), 0))
            .join(GameRound, GameRound.id == RoundPlayer.round_id)
            .where(
                RoundPlayer.user_id == user_id,
                GameRound.status == "settled",
            )
        )
        or 0
    )
    total_admin_adjust = int(
        await db.scalar(
            select(func.coalesce(func.sum(ChipLog.change_amount), 0)).where(
                ChipLog.user_id == user_id,
                ChipLog.biz_type == "ADMIN_ADJUST",
            )
        )
        or 0
    )

    recent_logs = (
        await db.scalars(
            select(ChipLog)
            .where(ChipLog.user_id == user_id)
            .order_by(desc(ChipLog.id))
            .limit(20)
        )
    ).all()

    online_ids = set(room_manager.broadcaster.get_global_stats().get("online_user_ids", []))
    base = _build_user_item(user, online_ids)
    return AdminUserDetail(
        **base.model_dump(),
        stats=AdminUserStats(
            rounds_played=rounds_as_dealer + rounds_as_player,
            rounds_as_dealer=rounds_as_dealer,
            rounds_as_player=rounds_as_player,
            total_net_profit=dealer_profit + player_profit,
            total_admin_adjust=total_admin_adjust,
        ),
        recent_chip_logs=[
            AdminChipLogItem(
                id=log.id,
                user_id=log.user_id,
                username=user.username,
                nickname=user.nickname,
                round_id=log.round_id,
                change_amount=log.change_amount,
                balance_after=log.balance_after,
                biz_type=log.biz_type,
                remark=log.remark,
                created_at=log.created_at,
            )
            for log in recent_logs
        ],
    )


async def ban_user(
    db: AsyncSession,
    admin: AdminUser,
    user_id: int,
    req: AdminBanUserRequest,
    ip_address: str,
) -> AdminBanUserResponse:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    if is_bot_username(user.username):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="系统人机账号不可封禁")

    user.is_banned = True
    user.banned_reason = req.reason
    user.banned_at = utc_now()
    user.token_version += 1

    await record_audit_log(
        db,
        admin=admin,
        action="USER_BAN",
        target_type="user",
        target_id=user.id,
        detail={
            "username": user.username,
            "reason": req.reason,
            "token_version": user.token_version,
        },
        ip_address=ip_address,
        commit=False,
    )
    await db.commit()
    await db.refresh(user)

    table_res = await room_manager.admin_handle_user_banned(
        user.id,
        reason=f"账号已被管理员封禁：{req.reason}",
    )
    online_ids = set(room_manager.broadcaster.get_global_stats().get("online_user_ids", []))
    return AdminBanUserResponse(
        user=_build_user_item(user, online_ids),
        table_action=str(table_res.get("action", "none")),
        disconnected_connections=int(table_res.get("disconnected_connections", 0)),
    )


async def unban_user(
    db: AsyncSession,
    admin: AdminUser,
    user_id: int,
    req: AdminUnbanUserRequest,
    ip_address: str,
) -> AdminUserItem:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    if is_bot_username(user.username):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="系统人机账号不可操作")

    previous_reason = user.banned_reason
    user.is_banned = False
    user.banned_reason = None
    user.banned_at = None

    await record_audit_log(
        db,
        admin=admin,
        action="USER_UNBAN",
        target_type="user",
        target_id=user.id,
        detail={
            "username": user.username,
            "previous_reason": previous_reason,
            "remark": req.reason,
        },
        ip_address=ip_address,
        commit=False,
    )
    await db.commit()
    await db.refresh(user)

    online_ids = set(room_manager.broadcaster.get_global_stats().get("online_user_ids", []))
    return _build_user_item(user, online_ids)


async def reset_user_password(
    db: AsyncSession,
    admin: AdminUser,
    user_id: int,
    req: AdminResetUserPasswordRequest,
    ip_address: str,
) -> AdminActionResponse:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    if is_bot_username(user.username):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="系统人机账号不可重置密码")

    user.password_hash = hash_password(req.new_password)
    user.token_version += 1

    await record_audit_log(
        db,
        admin=admin,
        action="USER_RESET_PASSWORD",
        target_type="user",
        target_id=user.id,
        detail={
            "username": user.username,
            "token_version": user.token_version,
        },
        ip_address=ip_address,
        commit=False,
    )
    await db.commit()

    await room_manager.broadcaster.disconnect_user_everywhere(
        user.id,
        code=4003,
        reason="管理员已重置密码，请重新登录",
    )
    return AdminActionResponse(message=f"用户 {user.username} 密码已重置，旧登录态已失效")


async def adjust_user_chips(
    db: AsyncSession,
    admin: AdminUser,
    user_id: int,
    req: AdminAdjustChipsRequest,
    ip_address: str,
) -> AdminAdjustChipsResponse:
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    if is_bot_username(target.username):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="系统人机账号无需手动调账")

    if abs(req.delta) > settings.ADMIN_MAX_CHIP_ADJUST:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"单次调账金额绝对值不能超过 {settings.ADMIN_MAX_CHIP_ADJUST}",
        )

    async def _apply_db_adjust() -> tuple[int, tuple[User, ChipLog, int]]:
        chips_before_holder = target.chips
        # Read latest balance inside the row lock inside admin_adjust_chips
        u_after, chip_log = await admin_adjust_chips(
            db,
            user_id=user_id,
            delta=req.delta,
            reason=req.reason,
        )
        chips_before = u_after.chips - req.delta
        _ = chips_before_holder
        return u_after.chips, (u_after, chip_log, chips_before)

    try:
        sync_res = await room_manager.admin_sync_user_chips(
            user_id,
            apply_db_adjust=_apply_db_adjust,
        )
    except AdminConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except UserNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (InsufficientChipsError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    u_after, chip_log, chips_before = sync_res["result"]
    dealer_stood_down = bool(sync_res.get("dealer_auto_stood_down", False))

    await record_audit_log(
        db,
        admin=admin,
        action="USER_ADJUST_CHIPS",
        target_type="user",
        target_id=u_after.id,
        detail={
            "username": u_after.username,
            "chips_before": chips_before,
            "delta": req.delta,
            "chips_after": u_after.chips,
            "chip_log_id": chip_log.id,
            "reason": req.reason,
            "dealer_auto_stood_down": dealer_stood_down,
        },
        ip_address=ip_address,
        commit=True,
    )

    return AdminAdjustChipsResponse(
        user_id=u_after.id,
        username=u_after.username,
        chips_before=chips_before,
        delta=req.delta,
        chips_after=u_after.chips,
        chip_log_id=chip_log.id,
        reason=req.reason,
        dealer_auto_stood_down=dealer_stood_down,
    )


# ---------- 4. Room & Live Table Controls ----------


def _build_room_item(
    room: Room,
    creator_username: str | None,
    live_stat: dict[str, Any],
    ws_room_stat: dict[str, Any],
) -> AdminRoomItem:
    return AdminRoomItem(
        id=room.id,
        name=room.name,
        min_ante=room.min_ante,
        max_ante=room.max_ante,
        dealer_min_chips=room.dealer_min_chips,
        max_loss_per_round=room.max_loss_per_round,
        betting_timeout_seconds=room.betting_timeout_seconds,
        room_type=room.room_type,
        status=room.status,
        is_private=room.password_hash is not None,
        created_by=room.created_by,
        creator_username=creator_username,
        has_dealer=bool(live_stat.get("has_dealer", False)),
        dealer_nickname=live_stat.get("dealer_nickname"),
        player_count=int(live_stat.get("player_count", 0)),
        max_players=6,
        phase=str(live_stat.get("phase", "WAITING")),
        online_connections=int(ws_room_stat.get("connections", 0)),
        created_at=room.created_at,
    )


async def list_admin_rooms(
    db: AsyncSession,
    *,
    status_filter: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> AdminRoomListResponse:
    filters = []
    if status_filter and status_filter.strip():
        filters.append(Room.status == status_filter.strip())
    if q and q.strip():
        kw = q.strip()
        conds = [func.lower(Room.name).like(f"%{kw.lower()}%")]
        if kw.isdigit():
            conds.append(Room.id == int(kw))
        filters.append(or_(*conds))

    total = int(await db.scalar(select(func.count(Room.id)).where(*filters)) or 0)
    rooms = (
        await db.scalars(
            select(Room)
            .where(*filters)
            .order_by(Room.id.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()

    creator_ids = {r.created_by for r in rooms if r.created_by is not None}
    creators_map: dict[int, str] = {}
    if creator_ids:
        creators = (
            await db.scalars(select(User).where(User.id.in_(creator_ids)))
        ).all()
        creators_map = {u.id: u.username for u in creators}

    live_stats = room_manager.get_all_live_stats()
    ws_rooms = room_manager.broadcaster.get_global_stats().get("rooms", {})

    items = [
        _build_room_item(
            room,
            creators_map.get(room.created_by) if room.created_by is not None else None,
            live_stats.get(room.id, {}),
            ws_rooms.get(room.id, {}),
        )
        for room in rooms
    ]
    return AdminRoomListResponse(items=items, total=total, limit=limit, offset=offset)


async def create_admin_room(
    db: AsyncSession,
    admin: AdminUser,
    req: AdminRoomCreateRequest,
    ip_address: str,
) -> AdminRoomItem:
    room = Room(
        name=req.name,
        min_ante=req.min_ante,
        max_ante=req.max_ante,
        dealer_min_chips=req.dealer_min_chips,
        max_loss_per_round=req.max_loss_per_round,
        betting_timeout_seconds=req.betting_timeout_seconds,
        status="active",
        password_hash=hash_password(req.password) if req.password else None,
        password_version=1,
        created_by=None,
    )
    db.add(room)
    await db.flush()

    await record_audit_log(
        db,
        admin=admin,
        action="ROOM_CREATE",
        target_type="room",
        target_id=room.id,
        detail={
            "name": room.name,
            "min_ante": room.min_ante,
            "max_ante": room.max_ante,
            "dealer_min_chips": room.dealer_min_chips,
            "max_loss_per_round": room.max_loss_per_round,
            "betting_timeout_seconds": room.betting_timeout_seconds,
            "is_private": room.password_hash is not None,
        },
        ip_address=ip_address,
        commit=False,
    )
    await db.commit()
    await db.refresh(room)

    return _build_room_item(room, None, {}, {})


async def update_admin_room(
    db: AsyncSession,
    admin: AdminUser,
    room_id: int,
    req: AdminRoomUpdateRequest,
    ip_address: str,
) -> AdminRoomItem:
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")
    if room.status != "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="已关闭的房间无法修改配置")

    new_name = req.name if req.name is not None else room.name
    new_min_ante = req.min_ante if req.min_ante is not None else room.min_ante
    new_max_ante = req.max_ante if req.max_ante is not None else room.max_ante
    new_dealer_min_chips = (
        req.dealer_min_chips if req.dealer_min_chips is not None else room.dealer_min_chips
    )
    if req.clear_max_loss_per_round:
        new_max_loss_per_round: int | None = None
    elif req.max_loss_per_round is not None:
        new_max_loss_per_round = req.max_loss_per_round
    else:
        new_max_loss_per_round = room.max_loss_per_round
    new_betting_timeout = (
        req.betting_timeout_seconds
        if req.betting_timeout_seconds is not None
        else room.betting_timeout_seconds
    )

    if new_max_ante < new_min_ante:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="max_ante 必须大于等于 min_ante",
        )
    if new_dealer_min_chips < new_min_ante * 10:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="dealer_min_chips 至少为 min_ante 的 10 倍",
        )
    if new_max_loss_per_round is not None and new_max_loss_per_round < new_max_ante:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="max_loss_per_round 必须大于等于 max_ante",
        )

    before_snapshot = {
        "name": room.name,
        "min_ante": room.min_ante,
        "max_ante": room.max_ante,
        "dealer_min_chips": room.dealer_min_chips,
        "max_loss_per_round": room.max_loss_per_round,
        "betting_timeout_seconds": room.betting_timeout_seconds,
        "is_private": room.password_hash is not None,
    }

    async def _commit_update() -> Room:
        room.name = new_name
        room.min_ante = new_min_ante
        room.max_ante = new_max_ante
        room.dealer_min_chips = new_dealer_min_chips
        room.max_loss_per_round = new_max_loss_per_round
        room.betting_timeout_seconds = new_betting_timeout
        pw_changed = False
        if req.clear_password:
            room.password_hash = None
            room.password_version += 1
            pw_changed = True
        elif req.password is not None:
            room.password_hash = hash_password(req.password)
            room.password_version += 1
            pw_changed = True

        await record_audit_log(
            db,
            admin=admin,
            action="ROOM_UPDATE",
            target_type="room",
            target_id=room.id,
            detail={
                "before": before_snapshot,
                "after": {
                    "name": room.name,
                    "min_ante": room.min_ante,
                    "max_ante": room.max_ante,
                    "dealer_min_chips": room.dealer_min_chips,
                    "max_loss_per_round": room.max_loss_per_round,
                    "betting_timeout_seconds": room.betting_timeout_seconds,
                    "is_private": room.password_hash is not None,
                },
                "password_updated": pw_changed,
                "password_cleared": req.clear_password,
            },
            ip_address=ip_address,
            commit=False,
        )
        await db.commit()
        await db.refresh(room)
        return room

    try:
        await room_manager.sync_room_config(
            room_id,
            name=new_name,
            min_ante=new_min_ante,
            max_ante=new_max_ante,
            dealer_min_chips=new_dealer_min_chips,
            max_loss_per_round=new_max_loss_per_round,
            betting_timeout_seconds=new_betting_timeout,
            commit_update=_commit_update,
        )
    except AdminConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    creator_username: str | None = None
    if room.created_by is not None:
        creator = await db.get(User, room.created_by)
        creator_username = creator.username if creator is not None else None

    live_stats = room_manager.get_all_live_stats()
    ws_rooms = room_manager.broadcaster.get_global_stats().get("rooms", {})
    return _build_room_item(
        room,
        creator_username,
        live_stats.get(room.id, {}),
        ws_rooms.get(room.id, {}),
    )


async def force_close_admin_room(
    db: AsyncSession,
    admin: AdminUser,
    room_id: int,
    req: AdminForceCloseRoomRequest,
    ip_address: str,
) -> AdminForceCloseRoomResponse:
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")
    if room.status != "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="房间已关闭")

    async def _commit_close() -> bool:
        result = await db.execute(
            update(Room)
            .where(Room.id == room_id, Room.status == "active")
            .values(status="closed")
        )
        if (result.rowcount or 0) == 0:
            await db.rollback()
            return False
        await db.commit()
        return True

    fc_res = await room_manager.force_close_room(
        room_id,
        _commit_close,
        reason=req.reason,
    )
    if not fc_res["closed"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="房间不存在或已关闭")

    await record_audit_log(
        db,
        admin=admin,
        action="ROOM_FORCE_CLOSE",
        target_type="room",
        target_id=room_id,
        detail={
            "room_name": room.name,
            "reason": req.reason,
            "aborted_round_id": fc_res["aborted_round_id"],
            "total_refunded": fc_res["total_refunded"],
            "refunded_users": {str(k): v for k, v in fc_res["refunded_users"].items()},
            "disconnected_connections": fc_res["disconnected_connections"],
        },
        ip_address=ip_address,
        commit=True,
    )

    return AdminForceCloseRoomResponse(**fc_res)


async def reopen_admin_room(
    db: AsyncSession,
    admin: AdminUser,
    room_id: int,
    req: AdminReopenRoomRequest,
    ip_address: str,
) -> AdminRoomItem:
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")
    if room.status == "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="房间已处于开启状态")

    total_active = int(
        (await db.scalar(select(func.count(Room.id)).where(Room.status == "active"))) or 0
    )
    if total_active >= settings.MAX_TOTAL_ACTIVE_ROOMS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="当前活跃房间数已达系统上限，无法重新开启",
        )

    # Clear any stale closed TableEngine reference before activating
    await room_manager.remove_table(room_id)

    result = await db.execute(
        update(Room)
        .where(Room.id == room_id, Room.status != "active")
        .values(status="active")
    )
    if (result.rowcount or 0) == 0:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="房间已处于开启状态")

    reason_text = req.reason or "管理员重新开启房间"
    await record_audit_log(
        db,
        admin=admin,
        action="ROOM_REOPEN",
        target_type="room",
        target_id=room_id,
        detail={
            "room_name": room.name,
            "reason": reason_text,
        },
        ip_address=ip_address,
        commit=False,
    )
    await db.commit()
    await db.refresh(room)
    # Touch fresh in-memory table so a reopened player room gets a fresh 10-minute idle grace window
    await room_manager.get_or_create_table(room)

    creator_username: str | None = None
    if room.created_by is not None:
        creator = await db.get(User, room.created_by)
        creator_username = creator.username if creator is not None else None

    live_stats = room_manager.get_all_live_stats()
    ws_rooms = room_manager.broadcaster.get_global_stats().get("rooms", {})
    return _build_room_item(
        room,
        creator_username,
        live_stats.get(room.id, {}),
        ws_rooms.get(room.id, {}),
    )


def _build_idle_table_snapshot(room: Room) -> AdminTableSnapshot:
    ws_room = room_manager.broadcaster.get_global_stats().get("rooms", {}).get(room.id, {})
    return AdminTableSnapshot(
        room_id=room.id,
        room_name=room.name,
        status=room.status,
        is_private=room.password_hash is not None,
        phase="WAITING",
        round_seq=0,
        current_round_id=None,
        deadline_ts=None,
        server_now_ts=datetime.now(timezone.utc).timestamp(),
        notice="房间空闲，暂无玩家入座",
        closed=room.status != "active",
        created_by=room.created_by,
        min_ante=room.min_ante,
        max_ante=room.max_ante,
        dealer_min_chips=room.dealer_min_chips,
        max_loss_per_round=room.max_loss_per_round,
        betting_timeout_seconds=room.betting_timeout_seconds,
        live_cards_masked=not settings.ADMIN_EXPOSE_LIVE_CARDS,
        online_connections=int(ws_room.get("connections", 0)),
        online_user_ids=list(ws_room.get("user_ids", [])),
        dealer=None,
        players=[None, None, None, None, None, None],
        last_settlement=None,
    )


async def list_live_tables(
    db: AsyncSession,
    *,
    admin: AdminUser | None = None,
    ip_address: str = "unknown",
) -> list[AdminTableSnapshot]:
    rooms = (
        await db.scalars(
            select(Room).where(Room.status == "active").order_by(Room.id.asc())
        )
    ).all()
    snapshots: list[AdminTableSnapshot] = []
    exposed_action_rooms: list[dict[str, Any]] = []
    for room in rooms:
        snap_dict = room_manager.get_admin_snapshot(room.id)
        if snap_dict is not None:
            snap = AdminTableSnapshot(
                **snap_dict,
                status=room.status,
                is_private=room.password_hash is not None,
            )
            if not snap.live_cards_masked and snap.phase == "ACTION":
                exposed_action_rooms.append(
                    {
                        "room_id": snap.room_id,
                        "round_id": snap.current_round_id,
                        "round_seq": snap.round_seq,
                    }
                )
            snapshots.append(snap)
        else:
            snapshots.append(_build_idle_table_snapshot(room))

    if admin is not None and exposed_action_rooms:
        await record_audit_log(
            db,
            admin=admin,
            action="TABLE_VIEW_LIVE_CARDS",
            target_type="table",
            target_id="all",
            detail={
                "exposed_rooms": exposed_action_rooms,
                "live_cards_exposed": True,
            },
            ip_address=ip_address,
            commit=True,
        )
    return snapshots


async def get_live_table(
    db: AsyncSession,
    room_id: int,
    *,
    admin: AdminUser | None = None,
    ip_address: str = "unknown",
) -> AdminTableSnapshot:
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")

    snap_dict = room_manager.get_admin_snapshot(room_id)
    if snap_dict is not None:
        snapshot = AdminTableSnapshot(
            **snap_dict,
            status=room.status,
            is_private=room.password_hash is not None,
        )
    else:
        snapshot = _build_idle_table_snapshot(room)

    if admin is not None:
        if not snapshot.live_cards_masked and snapshot.phase == "ACTION":
            # Always audit every unmasked live hole-card inspection without throttling
            await record_audit_log(
                db,
                admin=admin,
                action="TABLE_VIEW_LIVE_CARDS",
                target_type="table",
                target_id=room_id,
                detail={
                    "room_name": room.name,
                    "phase": snapshot.phase,
                    "round_id": snapshot.current_round_id,
                    "round_seq": snapshot.round_seq,
                    "live_cards_exposed": True,
                },
                ip_address=ip_address,
                commit=True,
            )
        elif _should_audit_table_inspect(admin.id, room_id):
            await record_audit_log(
                db,
                admin=admin,
                action="TABLE_INSPECT",
                target_type="table",
                target_id=room_id,
                detail={
                    "room_name": room.name,
                    "phase": snapshot.phase,
                    "round_id": snapshot.current_round_id,
                    "live_cards_masked": snapshot.live_cards_masked,
                },
                ip_address=ip_address,
                commit=True,
            )

    return snapshot


async def abort_table_round(
    db: AsyncSession,
    admin: AdminUser,
    room_id: int,
    req: AdminAbortRoundRequest,
    ip_address: str,
) -> AdminAbortRoundResponse:
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")

    try:
        res = await room_manager.admin_abort_round(room_id, reason=req.reason)
    except AdminConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    await record_audit_log(
        db,
        admin=admin,
        action="TABLE_ABORT_ROUND",
        target_type="room",
        target_id=room_id,
        detail={
            "room_name": room.name,
            "reason": req.reason,
            "aborted_phase": res["aborted_phase"],
            "aborted_round_id": res["aborted_round_id"],
            "total_refunded": res["total_refunded"],
            "refunded_users": {str(k): v for k, v in res["refunded_users"].items()},
        },
        ip_address=ip_address,
        commit=True,
    )
    return AdminAbortRoundResponse(**res)


async def kick_table_user(
    db: AsyncSession,
    admin: AdminUser,
    room_id: int,
    user_id: int,
    reason: str,
    ip_address: str,
) -> AdminKickUserResponse:
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="房间不存在")

    try:
        res = await room_manager.admin_kick_user(
            room_id,
            user_id,
            reason=reason,
        )
    except AdminConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except AdminNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    await record_audit_log(
        db,
        admin=admin,
        action="TABLE_KICK_USER",
        target_type="room",
        target_id=room_id,
        detail={
            "room_name": room.name,
            "user_id": user_id,
            "was_seated": res["was_seated"],
            "role": res["role"],
            "seat_no": res["seat_no"],
            "disconnected_connections": res["disconnected_connections"],
            "reason": reason,
        },
        ip_address=ip_address,
        commit=True,
    )
    return AdminKickUserResponse(**res)


# ---------- 5. Global Rounds, Chip Logs & Audit Logs ----------


def _normalize_query_time(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def list_admin_rounds(
    db: AsyncSession,
    *,
    room_id: int | None = None,
    user_id: int | None = None,
    status_filter: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = 20,
    offset: int = 0,
) -> AdminRoundListResponse:
    filters = []
    if room_id is not None:
        filters.append(GameRound.room_id == room_id)
    if status_filter and status_filter.strip():
        filters.append(GameRound.status == status_filter.strip())
    if user_id is not None:
        subq = select(RoundPlayer.round_id).where(RoundPlayer.user_id == user_id)
        filters.append(or_(GameRound.dealer_user_id == user_id, GameRound.id.in_(subq)))
    norm_start = _normalize_query_time(start_time)
    norm_end = _normalize_query_time(end_time)
    if norm_start is not None:
        filters.append(GameRound.started_at >= norm_start)
    if norm_end is not None:
        filters.append(GameRound.started_at <= norm_end)

    total = int(await db.scalar(select(func.count(GameRound.id)).where(*filters)) or 0)
    rounds = (
        await db.scalars(
            select(GameRound)
            .options(selectinload(GameRound.players))
            .where(*filters)
            .order_by(desc(GameRound.id))
            .offset(offset)
            .limit(limit)
        )
    ).all()

    if not rounds:
        return AdminRoundListResponse(items=[], total=total, limit=limit, offset=offset)

    room_ids = {r.room_id for r in rounds}
    dealer_ids = {r.dealer_user_id for r in rounds}

    rooms_map = {
        rm.id: rm.name
        for rm in (await db.scalars(select(Room).where(Room.id.in_(room_ids)))).all()
    }
    dealers_map = {
        u.id: (u.username, u.nickname)
        for u in (await db.scalars(select(User).where(User.id.in_(dealer_ids)))).all()
    }

    items: list[AdminRoundItem] = []
    for r in rounds:
        d_uname, d_nick = dealers_map.get(
            r.dealer_user_id, (f"user_{r.dealer_user_id}", f"User #{r.dealer_user_id}")
        )
        items.append(
            AdminRoundItem(
                id=r.id,
                room_id=r.room_id,
                room_name=rooms_map.get(r.room_id, f"Room #{r.room_id}"),
                dealer_user_id=r.dealer_user_id,
                dealer_username=d_uname,
                dealer_nickname=d_nick,
                dealer_hand_rank=r.dealer_hand_rank,
                dealer_qualified=r.dealer_qualified,
                dealer_capped=r.dealer_capped,
                dealer_net_profit=r.dealer_net_profit,
                player_count=len(r.players),
                status=r.status,
                started_at=r.started_at,
                settled_at=r.settled_at,
            )
        )
    return AdminRoundListResponse(items=items, total=total, limit=limit, offset=offset)


async def get_admin_round_detail(db: AsyncSession, round_id: int) -> AdminRoundDetail:
    game_round = await db.scalar(
        select(GameRound)
        .options(selectinload(GameRound.players))
        .where(GameRound.id == round_id)
    )
    if game_round is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="对局记录不存在")

    room = await db.get(Room, game_round.room_id)
    room_name = room.name if room is not None else f"Room #{game_round.room_id}"

    chip_logs = (
        await db.scalars(
            select(ChipLog)
            .where(ChipLog.round_id == round_id)
            .order_by(ChipLog.id.asc())
        )
    ).all()

    user_ids = {game_round.dealer_user_id}
    for p in game_round.players:
        user_ids.add(p.user_id)
    for log in chip_logs:
        user_ids.add(log.user_id)

    users_map = {
        u.id: (u.username, u.nickname)
        for u in (await db.scalars(select(User).where(User.id.in_(user_ids)))).all()
    }
    d_uname, d_nick = users_map.get(
        game_round.dealer_user_id,
        (f"user_{game_round.dealer_user_id}", f"User #{game_round.dealer_user_id}"),
    )

    # Anti-cheat defense: never expose cards for an in_progress round
    is_settled = game_round.status == "settled"
    sorted_players = sorted(game_round.players, key=lambda x: x.seat_no)

    return AdminRoundDetail(
        id=game_round.id,
        room_id=game_round.room_id,
        room_name=room_name,
        dealer_user_id=game_round.dealer_user_id,
        dealer_username=d_uname,
        dealer_nickname=d_nick,
        dealer_cards=list(game_round.dealer_cards or []) if is_settled else [],
        dealer_hand_rank=game_round.dealer_hand_rank if is_settled else None,
        dealer_qualified=game_round.dealer_qualified,
        dealer_capped=game_round.dealer_capped,
        dealer_net_profit=game_round.dealer_net_profit,
        player_count=len(sorted_players),
        status=game_round.status,
        started_at=game_round.started_at,
        settled_at=game_round.settled_at,
        players=[
            AdminRoundPlayerOut(
                user_id=p.user_id,
                username=users_map.get(p.user_id, (f"user_{p.user_id}", f"User #{p.user_id}"))[0],
                nickname=users_map.get(p.user_id, (f"user_{p.user_id}", f"User #{p.user_id}"))[1],
                seat_no=p.seat_no,
                cards=list(p.cards or []) if is_settled else [],
                ante_amount=p.ante_amount,
                bet_amount=p.bet_amount,
                action=p.action,
                hand_rank=p.hand_rank if is_settled else None,
                expected_profit=p.expected_profit,
                actual_profit=p.actual_profit,
                net_profit=p.net_profit,
                result_code=p.result_code,
            )
            for p in sorted_players
        ],
        chip_logs=[
            AdminChipLogItem(
                id=log.id,
                user_id=log.user_id,
                username=users_map.get(log.user_id, (f"user_{log.user_id}", f"User #{log.user_id}"))[0],
                nickname=users_map.get(log.user_id, (f"user_{log.user_id}", f"User #{log.user_id}"))[1],
                round_id=log.round_id,
                change_amount=log.change_amount,
                balance_after=log.balance_after,
                biz_type=log.biz_type,
                remark=log.remark,
                created_at=log.created_at,
            )
            for log in chip_logs
        ],
    )


async def list_admin_chip_logs(
    db: AsyncSession,
    *,
    user_id: int | None = None,
    round_id: int | None = None,
    biz_type: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> AdminChipLogListResponse:
    filters = []
    if user_id is not None:
        filters.append(ChipLog.user_id == user_id)
    if round_id is not None:
        filters.append(ChipLog.round_id == round_id)
    if biz_type and biz_type.strip():
        filters.append(func.lower(ChipLog.biz_type) == biz_type.strip().lower())
    norm_start = _normalize_query_time(start_time)
    norm_end = _normalize_query_time(end_time)
    if norm_start is not None:
        filters.append(ChipLog.created_at >= norm_start)
    if norm_end is not None:
        filters.append(ChipLog.created_at <= norm_end)

    total = int(await db.scalar(select(func.count(ChipLog.id)).where(*filters)) or 0)
    logs = (
        await db.scalars(
            select(ChipLog)
            .where(*filters)
            .order_by(desc(ChipLog.id))
            .offset(offset)
            .limit(limit)
        )
    ).all()

    if not logs:
        return AdminChipLogListResponse(items=[], total=total, limit=limit, offset=offset)

    user_ids = {log.user_id for log in logs}
    users_map = {
        u.id: (u.username, u.nickname)
        for u in (await db.scalars(select(User).where(User.id.in_(user_ids)))).all()
    }

    items = [
        AdminChipLogItem(
            id=log.id,
            user_id=log.user_id,
            username=users_map.get(log.user_id, (f"user_{log.user_id}", f"User #{log.user_id}"))[0],
            nickname=users_map.get(log.user_id, (f"user_{log.user_id}", f"User #{log.user_id}"))[1],
            round_id=log.round_id,
            change_amount=log.change_amount,
            balance_after=log.balance_after,
            biz_type=log.biz_type,
            remark=log.remark,
            created_at=log.created_at,
        )
        for log in logs
    ]
    return AdminChipLogListResponse(items=items, total=total, limit=limit, offset=offset)


async def list_admin_audit_logs(
    db: AsyncSession,
    *,
    admin_username: str | None = None,
    action: str | None = None,
    target_type: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> AdminAuditLogListResponse:
    filters = []
    if admin_username and admin_username.strip():
        filters.append(
            func.lower(AdminAuditLog.admin_username).like(
                f"%{admin_username.strip().lower()}%"
            )
        )
    if action and action.strip():
        filters.append(func.lower(AdminAuditLog.action) == action.strip().lower())
    if target_type and target_type.strip():
        filters.append(func.lower(AdminAuditLog.target_type) == target_type.strip().lower())
    norm_start = _normalize_query_time(start_time)
    norm_end = _normalize_query_time(end_time)
    if norm_start is not None:
        filters.append(AdminAuditLog.created_at >= norm_start)
    if norm_end is not None:
        filters.append(AdminAuditLog.created_at <= norm_end)

    total = int(await db.scalar(select(func.count(AdminAuditLog.id)).where(*filters)) or 0)
    logs = (
        await db.scalars(
            select(AdminAuditLog)
            .where(*filters)
            .order_by(desc(AdminAuditLog.id))
            .offset(offset)
            .limit(limit)
        )
    ).all()

    items = [
        AdminAuditLogItem(
            id=log.id,
            admin_id=log.admin_id,
            admin_username=log.admin_username,
            action=log.action,
            target_type=log.target_type,
            target_id=log.target_id,
            detail=log.detail,
            ip_address=log.ip_address,
            created_at=log.created_at,
        )
        for log in logs
    ]
    return AdminAuditLogListResponse(items=items, total=total, limit=limit, offset=offset)
