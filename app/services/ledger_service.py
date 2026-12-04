from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.game.engine.settlement import PlayerHandInput, RoundSettlement, settle_round
from app.models.game import ChipLog, GameRound, RoundPlayer
from app.models.user import User
from app.services.auth_service import is_guest_username
from app.services.bot_service import is_bot_username


class InsufficientChipsError(ValueError):
    pass


class UserNotFoundError(LookupError):
    pass


class ReliefNotEligibleError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


async def _lock_users(db: AsyncSession, user_ids: Sequence[int]) -> dict[int, User]:
    unique_ids = sorted(set(user_ids))
    if not unique_ids:
        return {}
    stmt = (
        select(User)
        .where(User.id.in_(unique_ids))
        .order_by(User.id.asc())
        .with_for_update()
    )
    result = await db.scalars(stmt)
    return {u.id: u for u in result.all()}


async def deduct_wager(
    db: AsyncSession,
    user_id: int,
    amount: int,
    min_balance_required: int,
    biz_type: str,
    remark: str,
    round_id: int | None = None,
) -> int:
    if amount <= 0:
        raise ValueError("下注金额必须大于 0")
    users = await _lock_users(db, [user_id])
    user = users.get(user_id)
    if user is None:
        raise ValueError("用户不存在")
    if user.chips < min_balance_required:
        raise InsufficientChipsError(
            f"筹码不足：当前 {user.chips}，至少需要 {min_balance_required}"
        )
    user.chips -= amount
    db.add(
        ChipLog(
            user_id=user.id,
            round_id=round_id,
            change_amount=-amount,
            balance_after=user.chips,
            biz_type=biz_type,
            remark=remark,
        )
    )
    await db.commit()
    return user.chips


async def deduct_ante_with_round(
    db: AsyncSession,
    *,
    room_id: int,
    dealer_user_id: int,
    round_id: int | None,
    user_id: int,
    amount: int,
    min_balance_required: int,
    remark: str,
) -> tuple[int, int]:
    """Ensure an in-progress GameRound exists and atomically deduct the player's ante."""
    if amount <= 0:
        raise ValueError("下注金额必须大于 0")
    users = await _lock_users(db, [user_id])
    user = users.get(user_id)
    if user is None:
        raise ValueError("用户不存在")
    if user.chips < min_balance_required:
        raise InsufficientChipsError(
            f"筹码不足：当前 {user.chips}，至少需要 {min_balance_required}"
        )

    active_round_id = round_id
    if active_round_id is None:
        game_round = GameRound(
            room_id=room_id,
            dealer_user_id=dealer_user_id,
            dealer_cards=[],
            status="in_progress",
            started_at=datetime.now(timezone.utc),
        )
        db.add(game_round)
        await db.flush()
        active_round_id = game_round.id

    user.chips -= amount
    db.add(
        ChipLog(
            user_id=user.id,
            round_id=active_round_id,
            change_amount=-amount,
            balance_after=user.chips,
            biz_type="ANTE_BET",
            remark=remark,
        )
    )
    await db.commit()
    return user.chips, active_round_id


async def refund_wagers(
    db: AsyncSession,
    refunds: dict[int, int],
    remark: str = "牌局异常退还下注",
    round_id: int | None = None,
) -> dict[int, int]:
    balances: dict[int, int] = {}
    if refunds:
        users = await _lock_users(db, list(refunds.keys()))
        for uid in sorted(refunds.keys()):
            amt = refunds[uid]
            user = users.get(uid)
            if user is None or amt <= 0:
                continue
            user.chips += amt
            db.add(
                ChipLog(
                    user_id=user.id,
                    round_id=round_id,
                    change_amount=amt,
                    balance_after=user.chips,
                    biz_type="REFUND",
                    remark=remark,
                )
            )
            balances[uid] = user.chips

    if round_id is not None:
        gr = await db.get(GameRound, round_id)
        if gr is not None and gr.status == "in_progress":
            gr.status = "aborted"
            gr.settled_at = datetime.now(timezone.utc)

    if refunds or round_id is not None:
        await db.commit()
    return balances


async def reconcile_unfinished_rounds(db: AsyncSession) -> int:
    """Refund any un-settled in_progress rounds left behind by an abrupt process stop."""
    in_progress = (
        await db.scalars(
            select(GameRound)
            .where(GameRound.status == "in_progress")
            .order_by(GameRound.id.asc())
        )
    ).all()
    if not in_progress:
        return 0

    reconciled = 0
    for gr in in_progress:
        logs = (
            await db.scalars(
                select(ChipLog).where(
                    ChipLog.round_id == gr.id,
                    ChipLog.biz_type.in_(["ANTE_BET", "CALL_BET", "REFUND"]),
                )
            )
        ).all()
        owed: dict[int, int] = {}
        for log in logs:
            if log.biz_type in ("ANTE_BET", "CALL_BET"):
                owed[log.user_id] = owed.get(log.user_id, 0) + max(0, -log.change_amount)
            elif log.biz_type == "REFUND":
                owed[log.user_id] = owed.get(log.user_id, 0) - max(0, log.change_amount)
        refunds = {uid: amt for uid, amt in owed.items() if amt > 0}
        await refund_wagers(
            db,
            refunds,
            remark=f"服务重启对账退还第#{gr.id}局未结算下注",
            round_id=gr.id,
        )
        reconciled += 1
    return reconciled


async def persist_and_settle_round(
    db: AsyncSession,
    room_id: int,
    dealer_user_id: int,
    dealer_cards: Sequence[str],
    player_inputs: Sequence[PlayerHandInput],
    round_id: int | None = None,
    max_loss_per_round: int | None = None,
) -> tuple[GameRound, RoundSettlement, dict[int, int]]:
    """
    Atomically settle a round inside one DB transaction with ordered row locks.
    Returns (GameRound, RoundSettlement, {user_id: latest_chips}).
    """
    involved_ids = [dealer_user_id, *(p.user_id for p in player_inputs)]
    users = await _lock_users(db, involved_ids)
    dealer = users.get(dealer_user_id)
    if dealer is None:
        raise ValueError("庄家用户不存在")

    settlement = settle_round(
        dealer_user_id=dealer_user_id,
        dealer_cards=dealer_cards,
        dealer_chips_before=dealer.chips,
        player_inputs=player_inputs,
        max_loss_per_round=max_loss_per_round,
    )

    now = datetime.now(timezone.utc)
    game_round = await db.get(GameRound, round_id) if round_id is not None else None
    if game_round is None:
        game_round = GameRound(
            room_id=room_id,
            dealer_user_id=dealer_user_id,
            dealer_cards=settlement.dealer_cards,
            dealer_hand_rank=settlement.dealer_eval.label_zh,
            dealer_qualified=settlement.dealer_qualified,
            dealer_capped=settlement.dealer_capped,
            dealer_net_profit=settlement.dealer_net_profit,
            status="settled",
            started_at=now,
            settled_at=now,
        )
        db.add(game_round)
        await db.flush()
    else:
        game_round.dealer_user_id = dealer_user_id
        game_round.dealer_cards = settlement.dealer_cards
        game_round.dealer_hand_rank = settlement.dealer_eval.label_zh
        game_round.dealer_qualified = settlement.dealer_qualified
        game_round.dealer_capped = settlement.dealer_capped
        game_round.dealer_net_profit = settlement.dealer_net_profit
        game_round.status = "settled"
        game_round.settled_at = now

    for ps in settlement.players:
        db.add(
            RoundPlayer(
                round_id=game_round.id,
                user_id=ps.user_id,
                seat_no=ps.seat_no,
                cards=ps.cards,
                ante_amount=ps.ante,
                bet_amount=ps.bet,
                action=ps.action,
                hand_rank=ps.hand_rank_zh,
                expected_profit=ps.expected_profit,
                actual_profit=ps.actual_profit,
                net_profit=ps.net_profit,
                result_code=ps.result_code,
            )
        )

    # Update dealer balance and ledger
    dealer.chips = settlement.dealer_chips_after
    if settlement.dealer_net_profit != 0:
        if settlement.cap_reason == "hand_limit":
            cap_note = "（触发单手封顶）"
        elif settlement.dealer_capped:
            cap_note = "（触发爆仓封顶）"
        else:
            cap_note = ""
        db.add(
            ChipLog(
                user_id=dealer.id,
                round_id=game_round.id,
                change_amount=settlement.dealer_net_profit,
                balance_after=dealer.chips,
                biz_type="ROUND_SETTLE",
                remark=f"房间#{room_id} 局#{game_round.id} 庄家结算{cap_note}",
            )
        )

    # Credit returning principal + profits to players
    for ps in settlement.players:
        player_user = users.get(ps.user_id)
        if player_user is None:
            continue
        if ps.total_return > 0:
            player_user.chips += ps.total_return
            db.add(
                ChipLog(
                    user_id=player_user.id,
                    round_id=game_round.id,
                    change_amount=ps.total_return,
                    balance_after=player_user.chips,
                    biz_type="ROUND_SETTLE",
                    remark=f"房间#{room_id} 局#{game_round.id} 闲家结算({ps.result_code}) 牌型:{ps.hand_rank_zh}",
                )
            )

    await db.commit()
    balances = {uid: u.chips for uid, u in users.items()}
    return game_round, settlement, balances


async def admin_adjust_chips(
    db: AsyncSession,
    user_id: int,
    delta: int,
    reason: str,
    *,
    max_abs_delta: int | None = None,
) -> tuple[User, ChipLog]:
    """
    Atomically adjust a user's chip balance under a SELECT ... FOR UPDATE row lock.
    Validates non-zero delta, single-operation cap, and non-negative resulting balance,
    and writes a biz_type='ADMIN_ADJUST' ledger record.
    """
    if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0:
        raise ValueError("调账金额必须为非零整数")

    cap = settings.ADMIN_MAX_CHIP_ADJUST if max_abs_delta is None else max_abs_delta
    if abs(delta) > cap:
        raise ValueError(f"单次调账金额绝对值不能超过 {cap}")

    cleaned_reason = reason.strip() if isinstance(reason, str) else ""
    if not cleaned_reason:
        raise ValueError("调账原因不能为空")

    users = await _lock_users(db, [user_id])
    user = users.get(user_id)
    if user is None:
        raise UserNotFoundError("用户不存在")

    new_balance = user.chips + delta
    if new_balance < 0:
        raise InsufficientChipsError(
            f"调账后余额不能为负数（当前余额 {user.chips}，变更 {delta}）"
        )

    user.chips = new_balance
    chip_log = ChipLog(
        user_id=user.id,
        round_id=None,
        change_amount=delta,
        balance_after=user.chips,
        biz_type="ADMIN_ADJUST",
        remark=cleaned_reason[:255],
    )
    db.add(chip_log)
    await db.commit()
    await db.refresh(user)
    await db.refresh(chip_log)
    return user, chip_log


def get_relief_day_window(
    now: datetime | None = None,
    *,
    tz_offset_hours: int | None = None,
) -> tuple[datetime, datetime]:
    """Return [day_start_utc, next_reset_utc) for the configured daily relief timezone."""
    offset = settings.RELIEF_TIMEZONE_OFFSET_HOURS if tz_offset_hours is None else tz_offset_hours
    tz = timezone(timedelta(hours=offset))
    ref_utc = (
        datetime.now(timezone.utc)
        if now is None
        else (now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc))
    )
    local_now = ref_utc.astimezone(tz)
    local_day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_start_utc = local_day_start.astimezone(timezone.utc)
    next_reset_utc = (local_day_start + timedelta(days=1)).astimezone(timezone.utc)
    return day_start_utc, next_reset_utc


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def _count_relief_claims_in_window(
    db: AsyncSession,
    user_id: int,
    day_start_utc: datetime,
    next_reset_utc: datetime,
) -> int:
    # Wide lower bound handles both naive-UTC SQLite/MySQL DATETIME values safely
    lower_bound = (day_start_utc - timedelta(days=1)).replace(tzinfo=None)
    rows = (
        await db.scalars(
            select(ChipLog.created_at).where(
                ChipLog.user_id == user_id,
                ChipLog.biz_type == "RELIEF_GRANT",
                ChipLog.created_at >= lower_bound,
            )
        )
    ).all()
    count = 0
    for created_at in rows:
        ts = _normalize_utc(created_at)
        if day_start_utc <= ts < next_reset_utc:
            count += 1
    return count


async def get_relief_status(
    db: AsyncSession,
    user_id: int,
    *,
    in_active_round: bool = False,
    now: datetime | None = None,
) -> dict[str, object]:
    user = await db.get(User, user_id)
    if user is None:
        raise UserNotFoundError("用户不存在")

    enabled = bool(settings.RELIEF_ENABLED)
    threshold = int(settings.RELIEF_THRESHOLD)
    grant_amount = int(settings.RELIEF_AMOUNT)
    daily_limit = int(settings.RELIEF_DAILY_LIMIT)
    day_start_utc, next_reset_utc = get_relief_day_window(now=now)
    claimed_today = await _count_relief_claims_in_window(
        db, user_id, day_start_utc, next_reset_utc
    )
    remaining_today = max(0, daily_limit - claimed_today)

    eligible = True
    reason: str | None = None
    if not enabled:
        eligible = False
        reason = "破产救济金功能暂未开启"
    elif is_bot_username(user.username):
        eligible = False
        reason = "系统人机账号不可领取救济金"
    elif is_guest_username(user.username):
        enabled = False
        eligible = False
        reason = "游客试玩账号不可领取正式救济金，升级为正式账号即可获得 10,000 初始筹码"
    elif in_active_round:
        eligible = False
        reason = "当前正在牌局进行中，请等待本局结算后再领取"
    elif user.chips >= threshold:
        eligible = False
        reason = f"当前余额充足（低于 {threshold:,} 筹码时可领取救济金）"
    elif remaining_today <= 0:
        eligible = False
        reason = f"今日救济金次数已领完（每日上限 {daily_limit} 次）"

    return {
        "enabled": enabled,
        "eligible": eligible,
        "reason": reason,
        "chips": user.chips,
        "threshold": threshold,
        "grant_amount": grant_amount,
        "daily_limit": daily_limit,
        "claimed_today": claimed_today,
        "remaining_today": remaining_today,
        "in_active_round": in_active_round,
        "next_reset_at": next_reset_utc,
    }


async def claim_bankruptcy_relief(
    db: AsyncSession,
    user_id: int,
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """
    Atomically verify eligibility under SELECT ... FOR UPDATE and grant daily bankruptcy relief.
    Records an immutable ChipLog(biz_type='RELIEF_GRANT') row.
    """
    if not settings.RELIEF_ENABLED:
        raise ReliefNotEligibleError("RELIEF_DISABLED", "破产救济金功能暂未开启")

    threshold = int(settings.RELIEF_THRESHOLD)
    grant_amount = int(settings.RELIEF_AMOUNT)
    daily_limit = int(settings.RELIEF_DAILY_LIMIT)
    if grant_amount <= 0 or daily_limit <= 0:
        raise ReliefNotEligibleError("RELIEF_DISABLED", "破产救济金配置无效")

    day_start_utc, next_reset_utc = get_relief_day_window(now=now)

    users = await _lock_users(db, [user_id])
    user = users.get(user_id)
    if user is None:
        raise UserNotFoundError("用户不存在")
    if is_bot_username(user.username):
        raise ReliefNotEligibleError("RELIEF_BOT_FORBIDDEN", "系统人机账号不可领取救济金")
    if is_guest_username(user.username):
        raise ReliefNotEligibleError(
            "GUEST_RELIEF_FORBIDDEN",
            "游客试玩账号不可领取正式救济金，请升级为正式账号获取 10,000 初始筹码",
        )
    if user.chips >= threshold:
        raise ReliefNotEligibleError(
            "RELIEF_CHIPS_SUFFICIENT",
            f"当前余额 {user.chips:,} 尚未触发破产低保（需低于 {threshold:,} 筹码）",
        )

    claimed_today = await _count_relief_claims_in_window(
        db, user_id, day_start_utc, next_reset_utc
    )
    if claimed_today >= daily_limit:
        raise ReliefNotEligibleError(
            "RELIEF_DAILY_LIMIT_REACHED",
            f"今日救济金次数已领完（每日上限 {daily_limit} 次），请明日再领",
        )

    new_claimed = claimed_today + 1
    remaining_today = max(0, daily_limit - new_claimed)
    user.chips += grant_amount
    created_at = _normalize_utc(now) if now is not None else datetime.now(timezone.utc)
    db.add(
        ChipLog(
            user_id=user.id,
            round_id=None,
            change_amount=grant_amount,
            balance_after=user.chips,
            biz_type="RELIEF_GRANT",
            remark=f"破产救济金/每日低保（今日第 {new_claimed}/{daily_limit} 次）",
            created_at=created_at,
        )
    )
    await db.commit()
    await db.refresh(user)

    return {
        "granted_amount": grant_amount,
        "chips": user.chips,
        "claimed_today": new_claimed,
        "remaining_today": remaining_today,
        "daily_limit": daily_limit,
        "next_reset_at": next_reset_utc,
        "message": f"已领取破产救济金 +{grant_amount:,} 筹码（今日第 {new_claimed}/{daily_limit} 次）",
    }
