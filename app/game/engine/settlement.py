from collections.abc import Sequence
from dataclasses import dataclass

from app.game.engine.evaluator import HandEvaluation, evaluate_hand, is_dealer_qualified
from app.game.engine.rules_config import BET_PAYOUT_MULTIPLIERS, CALL_BET_MULTIPLIER


@dataclass(frozen=True)
class PlayerHandInput:
    user_id: int
    seat_no: int
    cards: list[str]
    ante: int
    bet: int
    action: str  # "call" | "fold" | "timeout_fold"


@dataclass
class PlayerSettlement:
    user_id: int
    seat_no: int
    cards: list[str]
    ante: int
    bet: int
    action: str
    hand_rank_en: str
    hand_rank_zh: str
    result_code: str  # "fold" | "dealer_not_qualified" | "player_win" | "dealer_win" | "push"
    return_principal: int
    expected_profit: int
    actual_profit: int
    total_return: int
    net_profit: int


@dataclass
class RoundSettlement:
    dealer_user_id: int
    dealer_cards: list[str]
    dealer_eval: HandEvaluation
    dealer_qualified: bool
    dealer_capped: bool
    dealer_chips_before: int
    dealer_chips_after: int
    dealer_net_profit: int
    collected_from_losers: int
    total_expected_profit: int
    total_paid_profit: int
    players: list[PlayerSettlement]
    cap_reason: str | None = None  # None | "hand_limit" | "bankroll"
    hand_capped: bool = False
    bankroll_capped: bool = False

    @property
    def dealer_payout_pool(self) -> int:
        return self.dealer_chips_before + self.collected_from_losers


def settle_round(
    dealer_user_id: int,
    dealer_cards: Sequence[str],
    dealer_chips_before: int,
    player_inputs: Sequence[PlayerHandInput],
    max_loss_per_round: int | None = None,
) -> RoundSettlement:
    """
    Settle a Caribbean Stud round with per-hand payout cap + human dealer bankroll cap protection.

    Rules:
    1. Collect all chips lost by folded/losing players into the dealer's payout pool first.
    2. Winning & pushing players always receive 100% of their wagered principal back.
    3. If `max_loss_per_round` (per-hand payout cap) is configured, each winning hand's
       payable profit is independently capped at `min(expected_profit, max_loss_per_round)`.
       (With up to 6 winners, total payout can reach up to `6 * max_loss_per_round`.)
    4. Dealer pays the per-hand-capped profits out of
       `dealer_pool = dealer_chips_before + collected_from_losers`.
    5. If `dealer_pool < sum(per_hand_capped_profit)`, cap payouts pro-rata across winners
       (floor division, remainder distributed +1 by seat_no ascending). Dealer balance becomes 0.
    6. Conservation invariant: dealer_net_profit + sum(p.net_profit) == 0.
    """
    if dealer_chips_before < 0:
        raise ValueError("dealer_chips_before cannot be negative")
    if max_loss_per_round is not None and max_loss_per_round <= 0:
        raise ValueError("max_loss_per_round must be positive when set")

    dealer_card_list = list(dealer_cards)
    dealer_eval = evaluate_hand(dealer_card_list)
    qualified = is_dealer_qualified(dealer_eval)

    collected_from_losers = 0
    drafts: list[PlayerSettlement] = []

    for p in sorted(player_inputs, key=lambda x: x.seat_no):
        p_cards = list(p.cards)
        p_eval = evaluate_hand(p_cards)

        if p.action in ("fold", "timeout_fold"):
            if p.bet != 0:
                raise ValueError(f"Folded player {p.user_id} cannot have non-zero bet")
            collected_from_losers += p.ante
            drafts.append(
                PlayerSettlement(
                    user_id=p.user_id,
                    seat_no=p.seat_no,
                    cards=p_cards,
                    ante=p.ante,
                    bet=0,
                    action=p.action,
                    hand_rank_en=p_eval.label_en,
                    hand_rank_zh=p_eval.label_zh,
                    result_code="fold",
                    return_principal=0,
                    expected_profit=0,
                    actual_profit=0,
                    total_return=0,
                    net_profit=-p.ante,
                )
            )
            continue

        if p.action != "call":
            raise ValueError(f"Unsupported player action: {p.action!r}")

        expected_bet = p.ante * CALL_BET_MULTIPLIER
        if p.bet != expected_bet:
            raise ValueError(
                f"Called player {p.user_id} bet must be {expected_bet}, got {p.bet}"
            )

        wager = p.ante + p.bet

        if not qualified:
            # Dealer does not qualify (< A-K): Ante pays 1:1, Bet pushes
            drafts.append(
                PlayerSettlement(
                    user_id=p.user_id,
                    seat_no=p.seat_no,
                    cards=p_cards,
                    ante=p.ante,
                    bet=p.bet,
                    action=p.action,
                    hand_rank_en=p_eval.label_en,
                    hand_rank_zh=p_eval.label_zh,
                    result_code="dealer_not_qualified",
                    return_principal=wager,
                    expected_profit=p.ante,
                    actual_profit=0,
                    total_return=0,
                    net_profit=0,
                )
            )
        elif p_eval > dealer_eval:
            multiplier = BET_PAYOUT_MULTIPLIERS[p_eval.category]
            profit = p.ante + p.bet * multiplier
            drafts.append(
                PlayerSettlement(
                    user_id=p.user_id,
                    seat_no=p.seat_no,
                    cards=p_cards,
                    ante=p.ante,
                    bet=p.bet,
                    action=p.action,
                    hand_rank_en=p_eval.label_en,
                    hand_rank_zh=p_eval.label_zh,
                    result_code="player_win",
                    return_principal=wager,
                    expected_profit=profit,
                    actual_profit=0,
                    total_return=0,
                    net_profit=0,
                )
            )
        elif p_eval == dealer_eval:
            drafts.append(
                PlayerSettlement(
                    user_id=p.user_id,
                    seat_no=p.seat_no,
                    cards=p_cards,
                    ante=p.ante,
                    bet=p.bet,
                    action=p.action,
                    hand_rank_en=p_eval.label_en,
                    hand_rank_zh=p_eval.label_zh,
                    result_code="push",
                    return_principal=wager,
                    expected_profit=0,
                    actual_profit=0,
                    total_return=wager,
                    net_profit=0,
                )
            )
        else:
            # Dealer qualified and beats player
            collected_from_losers += wager
            drafts.append(
                PlayerSettlement(
                    user_id=p.user_id,
                    seat_no=p.seat_no,
                    cards=p_cards,
                    ante=p.ante,
                    bet=p.bet,
                    action=p.action,
                    hand_rank_en=p_eval.label_en,
                    hand_rank_zh=p_eval.label_zh,
                    result_code="dealer_win",
                    return_principal=0,
                    expected_profit=0,
                    actual_profit=0,
                    total_return=0,
                    net_profit=-wager,
                )
            )

    # Phase 2: Apply per-hand payout cap first, then human dealer bankroll protection
    winners = [d for d in drafts if d.expected_profit > 0]
    total_expected_profit = sum(w.expected_profit for w in winners)

    per_hand_targets: dict[int, int] = {}
    any_hand_capped = False
    for w in winners:
        if max_loss_per_round is not None and w.expected_profit > max_loss_per_round:
            per_hand_targets[w.seat_no] = max_loss_per_round
            any_hand_capped = True
        else:
            per_hand_targets[w.seat_no] = w.expected_profit

    total_after_hand_cap = sum(per_hand_targets.values())
    dealer_pool = dealer_chips_before + collected_from_losers

    cap_reason: str | None = None
    hand_capped = False
    bankroll_capped = False
    if total_after_hand_cap == 0:
        dealer_capped = False
        total_paid_profit = 0
    elif dealer_pool >= total_after_hand_cap:
        dealer_capped = any_hand_capped
        hand_capped = any_hand_capped
        cap_reason = "hand_limit" if any_hand_capped else None
        for w in winners:
            w.actual_profit = per_hand_targets[w.seat_no]
        total_paid_profit = total_after_hand_cap
    else:
        dealer_capped = True
        hand_capped = any_hand_capped
        bankroll_capped = True
        cap_reason = "bankroll"
        allocated = 0
        for w in winners:
            target = per_hand_targets[w.seat_no]
            share = (dealer_pool * target) // total_after_hand_cap
            w.actual_profit = share
            allocated += share
        remainder = dealer_pool - allocated
        # Distribute remaining chips +1 by seat_no ascending without exceeding per-hand target
        for w in winners:
            if remainder <= 0:
                break
            if w.actual_profit < per_hand_targets[w.seat_no]:
                w.actual_profit += 1
                remainder -= 1
        total_paid_profit = dealer_pool

    for d in drafts:
        d.total_return = d.return_principal + d.actual_profit
        d.net_profit = d.total_return - (d.ante + d.bet)

    dealer_net_profit = collected_from_losers - total_paid_profit
    dealer_chips_after = dealer_chips_before + dealer_net_profit

    # Conservation & per-hand cap invariant checks (explicit RuntimeError so -O cannot strip them)
    if dealer_chips_after < 0:
        raise RuntimeError("Dealer balance must never drop below zero")
    if max_loss_per_round is not None:
        for w in winners:
            if w.actual_profit > max_loss_per_round:
                raise RuntimeError("Player hand payout exceeded per-hand cap")
    if dealer_net_profit + sum(d.net_profit for d in drafts) != 0:
        raise RuntimeError("Chip conservation violated in round settlement")

    return RoundSettlement(
        dealer_user_id=dealer_user_id,
        dealer_cards=dealer_card_list,
        dealer_eval=dealer_eval,
        dealer_qualified=qualified,
        dealer_capped=dealer_capped,
        dealer_chips_before=dealer_chips_before,
        dealer_chips_after=dealer_chips_after,
        dealer_net_profit=dealer_net_profit,
        collected_from_losers=collected_from_losers,
        total_expected_profit=total_expected_profit,
        total_paid_profit=total_paid_profit,
        players=drafts,
        cap_reason=cap_reason,
        hand_capped=hand_capped,
        bankroll_capped=bankroll_capped,
    )
