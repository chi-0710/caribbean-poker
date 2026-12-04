import random
from collections.abc import Sequence
from dataclasses import dataclass

from app.game.engine.cards import parse_card
from app.game.engine.evaluator import evaluate_hand
from app.game.engine.rules_config import HandCategory


@dataclass(frozen=True)
class BotPersona:
    key: str
    label: str
    nickname_prefix: str
    bankroll_pct: float
    delay_scale: float
    win_reactions: tuple[str, ...]
    lose_reactions: tuple[str, ...]
    not_qualified_reactions: tuple[str, ...]


BOT_PERSONAS: dict[str, BotPersona] = {
    "tight": BotPersona(
        key="tight",
        label="稳健",
        nickname_prefix="AI 老陈",
        bankroll_pct=0.015,
        delay_scale=1.1,
        win_reactions=("cool", "nice_hand"),
        lose_reactions=("sweat",),
        not_qualified_reactions=("pray", "sweat"),
    ),
    "aggressive": BotPersona(
        key="aggressive",
        label="激进",
        nickname_prefix="AI 阿豪",
        bankroll_pct=0.035,
        delay_scale=0.72,
        win_reactions=("fire", "money", "all_in"),
        lose_reactions=("cry", "sweat"),
        not_qualified_reactions=("sweat", "pray"),
    ),
    "balanced": BotPersona(
        key="balanced",
        label="均衡",
        nickname_prefix="AI 小琳",
        bankroll_pct=0.022,
        delay_scale=0.95,
        win_reactions=("cheer", "clap", "money"),
        lose_reactions=("sweat",),
        not_qualified_reactions=("good_luck", "sweat"),
    ),
    "cautious": BotPersona(
        key="cautious",
        label="谨慎",
        nickname_prefix="AI 老周",
        bankroll_pct=0.01,
        delay_scale=1.2,
        win_reactions=("cool", "cheer"),
        lose_reactions=("cry",),
        not_qualified_reactions=("pray",),
    ),
}

_SEAT_PERSONA_CYCLE: tuple[str, ...] = (
    "balanced",
    "aggressive",
    "tight",
    "cautious",
    "aggressive",
    "balanced",
)


def get_bot_persona_for_seat(seat_no: int) -> BotPersona:
    idx = (max(1, seat_no) - 1) % len(_SEAT_PERSONA_CYCLE)
    return BOT_PERSONAS[_SEAT_PERSONA_CYCLE[idx]]


def get_bot_persona(key: str | None) -> BotPersona:
    if key and key in BOT_PERSONAS:
        return BOT_PERSONAS[key]
    return BOT_PERSONAS["balanced"]


def choose_bot_ante(
    chips: int,
    min_ante: int,
    max_ante: int,
    quick_chips: Sequence[int],
    min_balance_multiplier: int = 3,
    rng: random.Random | None = None,
    persona: str | None = None,
) -> int | None:
    """
    Bankroll-aware ante sizing for AI players with optional lightweight persona tuning:
    - Guarantees chips >= ante * min_balance_multiplier so a 2x call is always affordable.
    - Maps persona target percentage of bankroll onto room quick_chips with light variance.
    """
    max_affordable = min(max_ante, chips // min_balance_multiplier)
    if max_affordable < min_ante:
        return None

    candidates = sorted({c for c in quick_chips if min_ante <= c <= max_affordable})
    if not candidates:
        return min_ante

    profile = get_bot_persona(persona)
    target = max(min_ante, int(chips * profile.bankroll_pct))
    chosen_idx = 0
    for idx, amt in enumerate(candidates):
        if amt <= target:
            chosen_idx = idx
        else:
            break

    r = rng or random
    up_prob = 0.35 if profile.key == "aggressive" else 0.12 if profile.key == "cautious" else 0.25
    down_prob = 0.10 if profile.key == "aggressive" else 0.35 if profile.key == "cautious" else 0.20
    if chosen_idx + 1 < len(candidates) and r.random() < up_prob:
        chosen_idx += 1
    elif chosen_idx > 0 and r.random() < down_prob:
        chosen_idx -= 1

    return candidates[chosen_idx]


def decide_basic_strategy(
    player_cards: Sequence[str],
    dealer_up_card: str,
    *,
    persona: str | None = None,
    rng: random.Random | None = None,
) -> str:
    """
    Near-optimal Caribbean Stud basic strategy (Wizard of Odds rule of thumb),
    with mild persona flavor on marginal Ace-King high hands:
    - Always call with One Pair or higher.
    - Always fold with less than Ace-King high.
    - With Ace-King high (A-K-x-y-z):
      1. Call if dealer up-card is 2..Q and matches one of player's cards.
      2. Call if dealer up-card is A or K and player holds Q or J.
      3. Call if dealer up-card does not match player's cards, player holds Q,
         and dealer up-card is lower than player's 4th highest card.
    """
    evaluation = evaluate_hand(player_cards)
    if evaluation.category >= HandCategory.ONE_PAIR:
        return "call"

    ranks = list(evaluation.tiebreakers)
    if ranks[0] != 14 or ranks[1] != 13:
        return "fold"

    dealer_rank, _ = parse_card(dealer_up_card)
    base_call = False
    if 2 <= dealer_rank <= 12 and dealer_rank in ranks:
        base_call = True
    elif dealer_rank in (13, 14) and (12 in ranks or 11 in ranks):
        base_call = True
    elif 12 in ranks and dealer_rank < ranks[3]:
        base_call = True

    if persona is None:
        return "call" if base_call else "fold"

    r = rng or random
    if persona == "aggressive" and not base_call:
        # Occasionally call marginal A-K-J/T hands for table flavor
        if ranks[2] >= 10 and r.random() < 0.28:
            return "call"
    elif persona == "cautious" and base_call:
        # Occasionally fold weak A-K matched against high dealer card (J/Q/K/A)
        if dealer_rank >= 11 and ranks[2] <= 11 and r.random() < 0.22:
            return "fold"

    return "call" if base_call else "fold"
