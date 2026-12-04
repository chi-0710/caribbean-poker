import secrets

RANKS = ("2", "3", "4", "5", "6", "7", "8", "9", "T", "J", "Q", "K", "A")
SUITS = ("S", "H", "D", "C")
RANK_VALUES: dict[str, int] = {r: idx + 2 for idx, r in enumerate(RANKS)}

_RNG = secrets.SystemRandom()


def parse_card(code: str) -> tuple[int, str]:
    if not isinstance(code, str) or len(code) != 2:
        raise ValueError(f"Invalid card code: {code!r}")
    rank_char, suit_char = code[0].upper(), code[1].upper()
    if rank_char not in RANK_VALUES or suit_char not in SUITS:
        raise ValueError(f"Invalid card code: {code!r}")
    return RANK_VALUES[rank_char], suit_char


class Deck:
    """Standard 52-card deck shuffled with cryptographically strong randomness."""

    def __init__(self, cards: list[str] | None = None) -> None:
        if cards is not None:
            self._cards = [c.upper() for c in cards]
        else:
            self._cards = [f"{r}{s}" for s in SUITS for r in RANKS]
            _RNG.shuffle(self._cards)

    def deal(self, count: int) -> list[str]:
        if count < 0 or count > len(self._cards):
            raise ValueError(f"Cannot deal {count} cards from {len(self._cards)} remaining")
        dealt = self._cards[:count]
        del self._cards[:count]
        return dealt

    @property
    def remaining(self) -> int:
        return len(self._cards)
