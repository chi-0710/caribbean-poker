from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from app.game.engine.cards import parse_card
from app.game.engine.rules_config import (
    HAND_CATEGORY_NAMES_EN,
    HAND_CATEGORY_NAMES_ZH,
    HandCategory,
)


@dataclass(frozen=True)
class HandEvaluation:
    category: HandCategory
    tiebreakers: tuple[int, ...]

    @property
    def label_en(self) -> str:
        return HAND_CATEGORY_NAMES_EN[self.category]

    @property
    def label_zh(self) -> str:
        return HAND_CATEGORY_NAMES_ZH[self.category]

    @property
    def sort_key(self) -> tuple[int, tuple[int, ...]]:
        return (int(self.category), self.tiebreakers)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, HandEvaluation):
            return NotImplemented
        return self.sort_key < other.sort_key

    def __le__(self, other: object) -> bool:
        if not isinstance(other, HandEvaluation):
            return NotImplemented
        return self.sort_key <= other.sort_key

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, HandEvaluation):
            return NotImplemented
        return self.sort_key > other.sort_key

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, HandEvaluation):
            return NotImplemented
        return self.sort_key >= other.sort_key


def evaluate_hand(cards: Sequence[str]) -> HandEvaluation:
    """Evaluate a 5-card poker hand into a comparable HandEvaluation."""
    if len(cards) != 5:
        raise ValueError(f"Exactly 5 cards required, got {len(cards)}")

    parsed = [parse_card(c) for c in cards]
    if len(set(parsed)) != 5:
        raise ValueError(f"Duplicate cards detected in hand: {cards}")

    ranks = sorted((r for r, _ in parsed), reverse=True)
    suits = [s for _, s in parsed]
    is_flush = len(set(suits)) == 1

    # Detect straight (including A-2-3-4-5 wheel)
    unique_ranks = sorted(set(ranks), reverse=True)
    is_straight = False
    straight_high = 0
    if len(unique_ranks) == 5:
        if unique_ranks[0] - unique_ranks[4] == 4:
            is_straight = True
            straight_high = unique_ranks[0]
        elif unique_ranks == [14, 5, 4, 3, 2]:
            is_straight = True
            straight_high = 5

    if is_straight and is_flush:
        if straight_high == 14:
            return HandEvaluation(HandCategory.ROYAL_FLUSH, (14,))
        return HandEvaluation(HandCategory.STRAIGHT_FLUSH, (straight_high,))

    counts = Counter(ranks)
    # Sort groups by (count desc, rank desc)
    grouped = sorted(counts.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)
    pattern = tuple(cnt for _, cnt in grouped)
    ordered_ranks = tuple(rank for rank, _ in grouped)

    if pattern == (4, 1):
        return HandEvaluation(HandCategory.FOUR_OF_A_KIND, ordered_ranks)
    if pattern == (3, 2):
        return HandEvaluation(HandCategory.FULL_HOUSE, ordered_ranks)
    if is_flush:
        return HandEvaluation(HandCategory.FLUSH, tuple(ranks))
    if is_straight:
        return HandEvaluation(HandCategory.STRAIGHT, (straight_high,))
    if pattern == (3, 1, 1):
        return HandEvaluation(HandCategory.THREE_OF_A_KIND, ordered_ranks)
    if pattern == (2, 2, 1):
        return HandEvaluation(HandCategory.TWO_PAIR, ordered_ranks)
    if pattern == (2, 1, 1, 1):
        return HandEvaluation(HandCategory.ONE_PAIR, ordered_ranks)
    return HandEvaluation(HandCategory.HIGH_CARD, tuple(ranks))


def is_dealer_qualified(evaluation: HandEvaluation) -> bool:
    """Caribbean Stud dealer qualification: Ace-King high or better."""
    if evaluation.category >= HandCategory.ONE_PAIR:
        return True
    # High card must contain both Ace (14) and King (13)
    return (
        evaluation.category == HandCategory.HIGH_CARD
        and len(evaluation.tiebreakers) >= 2
        and evaluation.tiebreakers[0] == 14
        and evaluation.tiebreakers[1] == 13
    )
