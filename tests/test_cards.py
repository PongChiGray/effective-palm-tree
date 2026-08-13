from fgo_assistant.cards import choose_cards
from fgo_assistant.types import CardColor, CardDetection, CardRequest


def cards(*colors: CardColor) -> list[CardDetection]:
    return [
        CardDetection(index=index, color=color, confidence=0.95)
        for index, color in enumerate(colors)
    ]


def test_buster_chain_prioritizes_buster_cards() -> None:
    picked = choose_cards(
        cards(
            CardColor.ARTS, CardColor.BUSTER, CardColor.BUSTER, CardColor.QUICK, CardColor.BUSTER
        ),
        CardRequest(mode="buster", count=3),
    )
    assert picked == [1, 2, 4]


def test_mighty_chain_uses_all_three_colors() -> None:
    source = cards(
        CardColor.ARTS, CardColor.BUSTER, CardColor.QUICK, CardColor.BUSTER, CardColor.QUICK
    )
    picked = choose_cards(source, CardRequest(mode="mighty", count=3))
    assert {source[index].color for index in picked} == {
        CardColor.ARTS,
        CardColor.BUSTER,
        CardColor.QUICK,
    }
