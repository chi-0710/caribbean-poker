from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.game import ChipLog
from app.models.user import User

BOT_USERNAME_PREFIX = "bot_"
BOT_DISABLED_PASSWORD_HASH = "!BOT_ACCOUNT_NO_LOGIN!"


def is_bot_username(username: str) -> bool:
    return username.strip().lower().startswith(BOT_USERNAME_PREFIX)


async def _lock_single_user(db: AsyncSession, user_id: int) -> User | None:
    stmt = select(User).where(User.id == user_id).with_for_update()
    return await db.scalar(stmt)


async def get_or_create_bot_user(
    db: AsyncSession,
    *,
    username: str,
    nickname: str,
    min_chips: int,
    target_chips: int,
) -> User:
    """Fetch or create a dedicated persistent bot User, topping up chips if needed."""
    user = await db.scalar(select(User).where(User.username == username))
    if user is None:
        user = User(
            username=username,
            nickname=nickname,
            password_hash=BOT_DISABLED_PASSWORD_HASH,
            chips=target_chips,
        )
        db.add(user)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            user = await db.scalar(select(User).where(User.username == username))
            if user is None:
                raise
        else:
            db.add(
                ChipLog(
                    user_id=user.id,
                    round_id=None,
                    change_amount=target_chips,
                    balance_after=user.chips,
                    biz_type="BOT_INIT",
                    remark=f"初始化人机账户 {nickname}",
                )
            )
            await db.commit()
            await db.refresh(user)
            return user

    # Top up existing bot if below threshold
    locked_user = await _lock_single_user(db, user.id)
    assert locked_user is not None
    if locked_user.chips < min_chips and target_chips > locked_user.chips:
        delta = target_chips - locked_user.chips
        locked_user.chips = target_chips
        db.add(
            ChipLog(
                user_id=locked_user.id,
                round_id=None,
                change_amount=delta,
                balance_after=locked_user.chips,
                biz_type="BOT_TOPUP",
                remark=f"人机自动补仓 +{delta}",
            )
        )
        await db.commit()
        await db.refresh(locked_user)
    return locked_user


async def ensure_bot_chips(
    db: AsyncSession,
    *,
    user_id: int,
    min_chips: int,
    target_chips: int,
) -> int:
    """Ensure an already-seated bot has at least min_chips, topping up to target_chips."""
    user = await _lock_single_user(db, user_id)
    if user is None:
        raise ValueError(f"Bot user {user_id} not found")
    if user.chips < min_chips and target_chips > user.chips:
        delta = target_chips - user.chips
        user.chips = target_chips
        db.add(
            ChipLog(
                user_id=user.id,
                round_id=None,
                change_amount=delta,
                balance_after=user.chips,
                biz_type="BOT_TOPUP",
                remark=f"人机自动补仓 +{delta}",
            )
        )
        await db.commit()
    return user.chips
