from __future__ import annotations

from itertools import combinations, permutations

from .types import CardColor, CardDetection, CardRequest


def choose_cards(cards: list[CardDetection], request: CardRequest) -> list[int]:
    """Choose an ordered, transparent best-effort command-card sequence.

    This deliberately works only from what can be seen on screen. It cannot infer
    concealed hit counts or critical odds, so a strategy must declare its intent.
    """
    usable = [card for card in cards if card.color != CardColor.UNKNOWN and card.confidence >= 0.35]
    if len(usable) < request.count:
        raise ValueError("命令卡识别置信度不足，已停止以避免误点。")

    def score(order: tuple[CardDetection, ...]) -> float:
        colors = tuple(card.color for card in order)
        value = sum(card.confidence for card in order)
        if request.preferred:
            value += sum(
                2.2 for color, preferred in zip(colors, request.preferred) if color == preferred
            )
        if request.mode == "buster":
            value += 5.0 * colors.count(CardColor.BUSTER)
            value += 2.0 if colors[0] == CardColor.BUSTER else 0.0
            value += 4.5 if colors == (CardColor.BUSTER,) * len(colors) else 0.0
        elif request.mode == "arts":
            value += 5.0 * colors.count(CardColor.ARTS)
            value += 4.5 if colors == (CardColor.ARTS,) * len(colors) else 0.0
        elif request.mode == "quick":
            value += 5.0 * colors.count(CardColor.QUICK)
            value += 4.5 if colors == (CardColor.QUICK,) * len(colors) else 0.0
        elif request.mode == "mighty":
            value += (
                6.0 if set(colors) == {CardColor.QUICK, CardColor.ARTS, CardColor.BUSTER} else 0.0
            )
            value += len(set(colors))
        else:
            raise ValueError(f"不支持的卡牌模式：{request.mode}")
        return value

    candidates = (
        order
        for selection in combinations(usable, request.count)
        for order in permutations(selection)
    )
    best = max(candidates, key=score)
    return [card.index for card in best]
