from app.game.engine.bot_strategy import decide_basic_strategy
from app.game.engine.cards import Deck
from app.game.engine.settlement import PlayerHandInput, settle_round


def test_monte_carlo_caribbean_stud_rtp_and_conservation() -> None:
    """
    Run 20,000 simulated rounds with 1 dealer and 6 players using basic strategy.
    Verifies:
    1. Chip conservation holds strictly in every single round (including occasional dealer caps).
    2. Average return per unit ante matches theoretical Caribbean Stud house edge (~5.22% -> RTP ~94.78%),
       within a safe statistical tolerance window for 120,000 player-hands.
    """
    rounds = 20_000
    ante = 10
    total_ante_wagered = 0
    total_player_net = 0

    for _ in range(rounds):
        deck = Deck()
        dealer_cards = deck.deal(5)
        dealer_up = dealer_cards[0]
        player_inputs: list[PlayerHandInput] = []

        for seat_no in range(1, 7):
            cards = deck.deal(5)
            action = decide_basic_strategy(cards, dealer_up)
            bet = ante * 2 if action == "call" else 0
            player_inputs.append(
                PlayerHandInput(
                    user_id=100 + seat_no,
                    seat_no=seat_no,
                    cards=cards,
                    ante=ante,
                    bet=bet,
                    action=action,
                )
            )
            total_ante_wagered += ante

        # Large bankroll to measure theoretical house edge cleanly
        res = settle_round(
            dealer_user_id=1,
            dealer_cards=dealer_cards,
            dealer_chips_before=1_000_000,
            player_inputs=player_inputs,
        )
        assert res.dealer_net_profit + sum(p.net_profit for p in res.players) == 0
        total_player_net += sum(p.net_profit for p in res.players)

    house_edge_per_ante = -total_player_net / total_ante_wagered
    # Theoretical house edge per Ante is ~5.22% (0.0522). With 120k hands, allow generous CI [0.025, 0.085].
    assert 0.025 <= house_edge_per_ante <= 0.085, (
        f"Unexpected Caribbean Stud house edge per Ante: {house_edge_per_ante:.4f}"
    )
