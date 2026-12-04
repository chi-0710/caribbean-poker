from enum import IntEnum
from typing import Any


class HandCategory(IntEnum):
    HIGH_CARD = 0
    ONE_PAIR = 1
    TWO_PAIR = 2
    THREE_OF_A_KIND = 3
    STRAIGHT = 4
    FLUSH = 5
    FULL_HOUSE = 6
    FOUR_OF_A_KIND = 7
    STRAIGHT_FLUSH = 8
    ROYAL_FLUSH = 9


HAND_CATEGORY_NAMES_EN: dict[HandCategory, str] = {
    HandCategory.HIGH_CARD: "High Card",
    HandCategory.ONE_PAIR: "One Pair",
    HandCategory.TWO_PAIR: "Two Pair",
    HandCategory.THREE_OF_A_KIND: "Three of a Kind",
    HandCategory.STRAIGHT: "Straight",
    HandCategory.FLUSH: "Flush",
    HandCategory.FULL_HOUSE: "Full House",
    HandCategory.FOUR_OF_A_KIND: "Four of a Kind",
    HandCategory.STRAIGHT_FLUSH: "Straight Flush",
    HandCategory.ROYAL_FLUSH: "Royal Flush",
}

HAND_CATEGORY_NAMES_ZH: dict[HandCategory, str] = {
    HandCategory.HIGH_CARD: "高牌",
    HandCategory.ONE_PAIR: "一对",
    HandCategory.TWO_PAIR: "两对",
    HandCategory.THREE_OF_A_KIND: "三条",
    HandCategory.STRAIGHT: "顺子",
    HandCategory.FLUSH: "同花",
    HandCategory.FULL_HOUSE: "葫芦",
    HandCategory.FOUR_OF_A_KIND: "四条",
    HandCategory.STRAIGHT_FLUSH: "同花顺",
    HandCategory.ROYAL_FLUSH: "皇家同花顺",
}

BET_PAYOUT_MULTIPLIERS: dict[HandCategory, int] = {
    HandCategory.HIGH_CARD: 1,
    HandCategory.ONE_PAIR: 1,
    HandCategory.TWO_PAIR: 2,
    HandCategory.THREE_OF_A_KIND: 3,
    HandCategory.STRAIGHT: 4,
    HandCategory.FLUSH: 5,
    HandCategory.FULL_HOUSE: 7,
    HandCategory.FOUR_OF_A_KIND: 20,
    HandCategory.STRAIGHT_FLUSH: 50,
    HandCategory.ROYAL_FLUSH: 100,
}

CALL_BET_MULTIPLIER = 2
MIN_BALANCE_MULTIPLIER_FOR_ANTE = 3
MAX_PLAYER_SEATS = 6

TABLE_REACTIONS: dict[str, dict[str, str]] = {
    "cheer": {"id": "cheer", "emoji": "👏", "text": "漂亮！", "group": "emoji"},
    "fire": {"id": "fire", "emoji": "🔥", "text": "手气爆棚", "group": "emoji"},
    "cool": {"id": "cool", "emoji": "😎", "text": "稳如泰山", "group": "emoji"},
    "sweat": {"id": "sweat", "emoji": "😅", "text": "惊出一身汗", "group": "emoji"},
    "cry": {"id": "cry", "emoji": "😭", "text": "心态崩了", "group": "emoji"},
    "pray": {"id": "pray", "emoji": "🙏", "text": "拜托够格", "group": "emoji"},
    "money": {"id": "money", "emoji": "💰", "text": "收米咯", "group": "emoji"},
    "clap": {"id": "clap", "emoji": "🎉", "text": "666！", "group": "emoji"},
    "good_luck": {"id": "good_luck", "emoji": "🍀", "text": "祝各位好运", "group": "phrase"},
    "nice_hand": {"id": "nice_hand", "emoji": "👍", "text": "这把好牌！", "group": "phrase"},
    "hurry": {"id": "hurry", "emoji": "⏱️", "text": "快点出牌啦", "group": "phrase"},
    "all_in": {"id": "all_in", "emoji": "⚡", "text": "这把必胜！", "group": "phrase"},
}


def build_reactions_payload() -> list[dict[str, str]]:
    return [dict(item) for item in TABLE_REACTIONS.values()]


def build_quick_chips(min_ante: int, max_ante: int) -> list[int]:
    candidates = [min_ante, min_ante * 2, min_ante * 5, min_ante * 10, max_ante]
    chips = sorted({c for c in candidates if min_ante <= c <= max_ante})
    return chips or [min_ante]


def build_rules_payload(
    min_ante: int,
    max_ante: int,
    dealer_min_chips: int,
    max_loss_per_round: int | None = None,
    betting_timeout_seconds: int = 20,
    action_timeout_seconds: int = 30,
) -> dict[str, Any]:
    """Single source of truth for game rules sent to the Vue 3 frontend."""
    paytable = [
        {
            "category": cat.name,
            "name_en": HAND_CATEGORY_NAMES_EN[cat],
            "name_zh": HAND_CATEGORY_NAMES_ZH[cat],
            "multiplier": BET_PAYOUT_MULTIPLIERS[cat],
        }
        for cat in reversed(list(HandCategory))
    ]
    cap_rule = (
        f"单手封顶：每名闲家单局最高可赢纯利 {max_loss_per_round:,}（多人同赢各自独立封顶，最多 6 倍）；"
        "本金全退，若总应付超出庄家剩余资金则按比例爆仓封顶"
        if max_loss_per_round is not None
        else "先收后赔，本金全退，盈利按庄家剩余资金等比例封顶"
    )
    return {
        "min_ante": min_ante,
        "max_ante": max_ante,
        "dealer_min_chips": dealer_min_chips,
        "max_loss_per_round": max_loss_per_round,
        "call_bet_multiplier": CALL_BET_MULTIPLIER,
        "min_balance_multiplier_for_ante": MIN_BALANCE_MULTIPLIER_FOR_ANTE,
        "max_players": MAX_PLAYER_SEATS,
        "dealer_qualify_rule": "A-K 高牌及以上",
        "dealer_cap_rule": cap_rule,
        "quick_chips": build_quick_chips(min_ante, max_ante),
        "betting_timeout_seconds": betting_timeout_seconds,
        "action_timeout_seconds": action_timeout_seconds,
        "paytable": paytable,
        "reactions": build_reactions_payload(),
    }
