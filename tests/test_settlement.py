from app.game.engine.settlement import PlayerHandInput, settle_round


def test_dealer_not_qualified_pays_ante_only_and_pushes_bet() -> None:
    # Dealer has A-Q high (not qualified)
    dealer_cards = ["AS", "QD", "8C", "5H", "2S"]
    # Player has Royal Flush (would pay 100:1 if dealer qualified, but dealer not qualified!)
    p1 = PlayerHandInput(
        user_id=2,
        seat_no=1,
        cards=["AH", "KH", "QH", "JH", "TH"],
        ante=100,
        bet=200,
        action="call",
    )
    res = settle_round(1, dealer_cards, dealer_chips_before=5000, player_inputs=[p1])
    assert res.dealer_qualified is False
    assert res.dealer_capped is False
    assert res.players[0].result_code == "dealer_not_qualified"
    assert res.players[0].expected_profit == 100
    assert res.players[0].actual_profit == 100
    assert res.players[0].total_return == 400  # 300 principal + 100 ante win
    assert res.players[0].net_profit == 100
    assert res.dealer_net_profit == -100
    assert res.dealer_chips_after == 4900


def test_dealer_qualified_multi_branch_settlement() -> None:
    # Dealer has Pair of Tens (qualified)
    dealer_cards = ["TS", "TD", "8C", "5H", "2S"]
    players = [
        # Seat 1: Fold -> loses ante 100
        PlayerHandInput(11, 1, ["9H", "7D", "4C", "3S", "2D"], ante=100, bet=0, action="fold"),
        # Seat 2: Flush -> beats Pair of Tens! Profit = 100 + 200*5 = 1100
        PlayerHandInput(12, 2, ["AC", "KC", "9C", "6C", "3C"], ante=100, bet=200, action="call"),
        # Seat 3: Pair of 9s -> loses to Pair of Tens! Loses 300
        PlayerHandInput(13, 3, ["9S", "9D", "AH", "KH", "4S"], ante=100, bet=200, action="call"),
        # Seat 4: Exact tie (Pair of Tens, 8-5-2) -> Push!
        PlayerHandInput(14, 4, ["TH", "TC", "8D", "5S", "2H"], ante=100, bet=200, action="call"),
    ]
    res = settle_round(1, dealer_cards, dealer_chips_before=5000, player_inputs=players)
    assert res.dealer_qualified is True
    assert res.dealer_capped is False
    assert res.collected_from_losers == 400  # 100 fold + 300 loser

    by_seat = {p.seat_no: p for p in res.players}
    assert by_seat[1].net_profit == -100
    assert by_seat[2].net_profit == 1100
    assert by_seat[2].total_return == 1400
    assert by_seat[3].net_profit == -300
    assert by_seat[4].result_code == "push"
    assert by_seat[4].net_profit == 0
    assert by_seat[4].total_return == 300

    assert res.dealer_net_profit == 400 - 1100
    assert res.dealer_chips_after == 4300


def test_dealer_bankruptcy_collect_first_and_pro_rata_cap() -> None:
    """
    Dealer starts with 1000 chips and has A-K high (qualified).
    - Seat 1 loses (calls with lower hand): pays +300 into dealer pool -> pool = 1300.
    - Seat 2 wins with Four of a Kind (ante=100, bet=200): expected profit = 100 + 200*20 = 4100.
    - Seat 3 wins with Full House (ante=100, bet=200): expected profit = 100 + 200*7 = 1500.
    Total expected profit = 5600 > pool 1300 -> Dealer caps at 0!
    """
    dealer_cards = ["AS", "KD", "8C", "5H", "2S"]
    players = [
        PlayerHandInput(11, 1, ["AH", "QD", "7C", "4S", "3D"], ante=100, bet=200, action="call"),
        PlayerHandInput(12, 2, ["9S", "9H", "9D", "9C", "4H"], ante=100, bet=200, action="call"),
        PlayerHandInput(13, 3, ["JS", "JH", "JD", "6C", "6S"], ante=100, bet=200, action="call"),
    ]
    res = settle_round(1, dealer_cards, dealer_chips_before=1000, player_inputs=players)
    assert res.dealer_qualified is True
    assert res.dealer_capped is True
    assert res.cap_reason == "bankroll"
    assert res.hand_capped is False
    assert res.bankroll_capped is True
    assert res.collected_from_losers == 300
    assert res.dealer_payout_pool == 1300
    assert res.total_expected_profit == 5600
    assert res.total_paid_profit == 1300
    assert res.dealer_chips_after == 0
    assert res.dealer_net_profit == -1000

    by_seat = {p.seat_no: p for p in res.players}
    # Loser loses 300
    assert by_seat[1].return_principal == 0
    assert by_seat[1].net_profit == -300
    # Winners get full principal (300) + pro-rata share of 1300
    # floor(1300 * 4100 / 5600) = 951, floor(1300 * 1500 / 5600) = 348, remainder = 1 -> goes to seat 2
    assert by_seat[2].return_principal == 300
    assert by_seat[2].actual_profit == 952
    assert by_seat[2].total_return == 1252
    assert by_seat[3].return_principal == 300
    assert by_seat[3].actual_profit == 348
    assert by_seat[3].total_return == 648
    # Conservation invariant
    assert res.dealer_net_profit + sum(p.net_profit for p in res.players) == 0


def test_per_hand_cap_applies_independently_to_each_winner() -> None:
    """
    Per-hand payout cap (US/European casino style):
    Dealer has 10000 chips, per-hand cap = 1000.
    - Seat 1 loses 300 (collected by dealer)
    - Seat 2 wins Four of a Kind (raw expected profit 4100 -> capped at 1000)
    - Seat 3 wins Full House (raw expected profit 1500 -> capped at 1000)
    Each winner gets full principal (300) + 1000 profit; dealer net profit = +300 - 2000 = -1700.
    """
    dealer_cards = ["AS", "KD", "8C", "5H", "2S"]
    players = [
        PlayerHandInput(11, 1, ["AH", "QD", "7C", "4S", "3D"], ante=100, bet=200, action="call"),
        PlayerHandInput(12, 2, ["9S", "9H", "9D", "9C", "4H"], ante=100, bet=200, action="call"),
        PlayerHandInput(13, 3, ["JS", "JH", "JD", "6C", "6S"], ante=100, bet=200, action="call"),
    ]
    res = settle_round(
        1,
        dealer_cards,
        dealer_chips_before=10000,
        player_inputs=players,
        max_loss_per_round=1000,
    )
    assert res.dealer_capped is True
    assert res.cap_reason == "hand_limit"
    assert res.hand_capped is True
    assert res.bankroll_capped is False
    assert res.dealer_payout_pool == 10300
    assert res.total_expected_profit == 5600
    assert res.total_paid_profit == 2000
    assert res.dealer_net_profit == -1700
    assert res.dealer_chips_after == 8300
    by_seat = {p.seat_no: p for p in res.players}
    assert by_seat[2].expected_profit == 4100
    assert by_seat[2].actual_profit == 1000
    assert by_seat[2].total_return == 1300
    assert by_seat[3].expected_profit == 1500
    assert by_seat[3].actual_profit == 1000
    assert by_seat[3].total_return == 1300
    assert res.dealer_net_profit + sum(p.net_profit for p in res.players) == 0


def test_per_hand_cap_six_winners_dealer_pays_six_times_cap() -> None:
    """When all 6 players hit big hands, each is capped at 1000 so dealer pays 6 * 1000 = 6000."""
    dealer_cards = ["AS", "KD", "8C", "5H", "2S"]
    players = [
        PlayerHandInput(10 + s, s, ["9S", "9H", "9D", "9C", "4H"], ante=100, bet=200, action="call")
        for s in range(1, 7)
    ]
    res = settle_round(
        1,
        dealer_cards,
        dealer_chips_before=10000,
        player_inputs=players,
        max_loss_per_round=1000,
    )
    assert res.dealer_capped is True
    assert res.cap_reason == "hand_limit"
    assert res.total_paid_profit == 6000
    assert res.dealer_net_profit == -6000
    assert res.dealer_chips_after == 4000
    assert all(p.actual_profit == 1000 for p in res.players)
    assert res.dealer_net_profit + sum(p.net_profit for p in res.players) == 0


def test_per_hand_cap_combined_with_dealer_bankroll_cap() -> None:
    """When sum of per-hand capped profits still exceeds dealer pool, bankroll pro-rata cap kicks in."""
    dealer_cards = ["AS", "KD", "8C", "5H", "2S"]
    players = [
        PlayerHandInput(12, 1, ["9S", "9H", "9D", "9C", "4H"], ante=100, bet=200, action="call"),
        PlayerHandInput(13, 2, ["JS", "JH", "JD", "6C", "6S"], ante=100, bet=200, action="call"),
    ]
    # Both capped at 1000 each -> total after hand cap = 2000, but dealer only has 1500
    res = settle_round(
        1,
        dealer_cards,
        dealer_chips_before=1500,
        player_inputs=players,
        max_loss_per_round=1000,
    )
    assert res.dealer_capped is True
    assert res.cap_reason == "bankroll"
    assert res.hand_capped is True
    assert res.bankroll_capped is True
    assert res.dealer_payout_pool == 1500
    assert res.dealer_net_profit == -1500
    assert res.dealer_chips_after == 0
    assert res.players[0].actual_profit == 750
    assert res.players[1].actual_profit == 750
    assert res.dealer_net_profit + sum(p.net_profit for p in res.players) == 0


def test_room_max_loss_per_round_not_triggered_when_within_limit() -> None:
    dealer_cards = ["TS", "TD", "8C", "5H", "2S"]
    players = [
        PlayerHandInput(12, 1, ["AC", "KC", "9C", "6C", "3C"], ante=100, bet=200, action="call"),
    ]
    res = settle_round(
        1,
        dealer_cards,
        dealer_chips_before=5000,
        player_inputs=players,
        max_loss_per_round=2000,
    )
    assert res.dealer_capped is False
    assert res.cap_reason is None
    assert res.hand_capped is False
    assert res.bankroll_capped is False
    assert res.dealer_payout_pool == 5000
    assert res.players[0].return_principal == 300
    assert res.dealer_net_profit == -1100
    assert res.dealer_chips_after == 3900
    assert res.dealer_net_profit + sum(p.net_profit for p in res.players) == 0

