import pytest

from app.game.engine.evaluator import evaluate_hand, is_dealer_qualified
from app.game.engine.rules_config import HandCategory


def test_all_ten_hand_categories_order() -> None:
    hands = [
        (["AS", "JD", "9C", "7H", "2S"], HandCategory.HIGH_CARD),
        (["AS", "AD", "9C", "7H", "2S"], HandCategory.ONE_PAIR),
        (["AS", "AD", "KC", "KH", "2S"], HandCategory.TWO_PAIR),
        (["AS", "AD", "AC", "KH", "2S"], HandCategory.THREE_OF_A_KIND),
        (["AS", "2D", "3C", "4H", "5S"], HandCategory.STRAIGHT),  # Wheel straight
        (["AS", "JS", "9S", "7S", "2S"], HandCategory.FLUSH),
        (["AS", "AD", "AC", "KH", "KS"], HandCategory.FULL_HOUSE),
        (["AS", "AD", "AC", "AH", "2S"], HandCategory.FOUR_OF_A_KIND),
        (["9S", "8S", "7S", "6S", "5S"], HandCategory.STRAIGHT_FLUSH),
        (["AS", "KS", "QS", "JS", "TS"], HandCategory.ROYAL_FLUSH),
    ]

    evals = []
    for cards, expected_cat in hands:
        ev = evaluate_hand(cards)
        assert ev.category == expected_cat
        evals.append(ev)

    for i in range(len(evals) - 1):
        assert evals[i] < evals[i + 1]


def test_wheel_straight_loses_to_six_high_straight() -> None:
    wheel = evaluate_hand(["AS", "2D", "3C", "4H", "5S"])
    six_high = evaluate_hand(["6S", "5D", "4C", "3H", "2S"])
    assert wheel.category == HandCategory.STRAIGHT
    assert six_high.category == HandCategory.STRAIGHT
    assert wheel < six_high


def test_kicker_and_tie_comparison() -> None:
    pair_a_k = evaluate_hand(["AS", "AD", "KC", "8H", "3S"])
    pair_a_q = evaluate_hand(["AH", "AC", "QD", "8S", "3D"])
    assert pair_a_k > pair_a_q

    exact_tie_1 = evaluate_hand(["AS", "KD", "QC", "9H", "4S"])
    exact_tie_2 = evaluate_hand(["AH", "KC", "QD", "9S", "4D"])
    assert exact_tie_1 == exact_tie_2


def test_dealer_qualification_boundaries() -> None:
    # A-Q high does NOT qualify
    assert is_dealer_qualified(evaluate_hand(["AS", "QD", "JC", "9H", "2S"])) is False
    # K-Q high does NOT qualify
    assert is_dealer_qualified(evaluate_hand(["KS", "QD", "JC", "9H", "2S"])) is False
    # A-K-4-3-2 DOES qualify
    assert is_dealer_qualified(evaluate_hand(["AS", "KD", "4C", "3H", "2S"])) is True
    # Lowest pair (2-2) DOES qualify
    assert is_dealer_qualified(evaluate_hand(["2S", "2D", "5C", "4H", "3S"])) is True


def test_invalid_hand_rejected() -> None:
    with pytest.raises(ValueError):
        evaluate_hand(["AS", "KD", "QC", "JH"])
    with pytest.raises(ValueError):
        evaluate_hand(["AS", "AS", "QC", "JH", "TS"])
    with pytest.raises(ValueError):
        evaluate_hand(["1S", "KD", "QC", "JH", "TS"])
