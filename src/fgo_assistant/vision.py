from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .layout import BattleLayout
from .types import CardColor, CardDetection, Rect


@dataclass(frozen=True)
class TemplateMatch:
    name: str
    score: float
    rect: Rect


class TemplateStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._cache: dict[str, np.ndarray] = {}

    def get(self, name: str) -> np.ndarray | None:
        if name in self._cache:
            return self._cache[name]
        for suffix in (".png", ".jpg", ".jpeg"):
            path = self.directory / f"{name}{suffix}"
            if path.exists():
                image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
                if image is None:
                    raise ValueError(f"无法读取模板：{path}")
                self._cache[name] = image
                return image
        return None


class Vision:
    def __init__(self, templates: Path) -> None:
        self.templates = TemplateStore(templates)

    def find(self, screen: np.ndarray, name: str, threshold: float = 0.86) -> TemplateMatch | None:
        template = self.templates.get(name)
        if template is None:
            return None
        gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        image_height, image_width = gray.shape
        best: tuple[float, tuple[int, int], tuple[int, int]] | None = None
        for scale in (0.90, 0.95, 1.0, 1.05, 1.10):
            scaled = cv2.resize(template, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            template_height, template_width = scaled.shape
            if template_height > image_height or template_width > image_width:
                continue
            result = cv2.matchTemplate(gray, scaled, cv2.TM_CCOEFF_NORMED)
            _, score, _, location = cv2.minMaxLoc(result)
            if best is None or score > best[0]:
                best = score, location, (template_width, template_height)
        if best is None or best[0] < threshold:
            return None
        score, (x, y), (width, height) = best
        return TemplateMatch(
            name=name,
            score=float(score),
            rect=Rect(
                x / image_width, y / image_height, width / image_width, height / image_height
            ),
        )

    def require(self, screen: np.ndarray, name: str, threshold: float = 0.86) -> TemplateMatch:
        match = self.find(screen, name, threshold)
        if match is None:
            raise LookupError(f"未识别到模板 {name}（阈值 {threshold:.0%}）。")
        return match


def _classify_hsv(hsv: np.ndarray) -> tuple[CardColor, float]:
    saturation = hsv[:, :, 1]
    value = hsv[:, :, 2]
    valid = (saturation > 80) & (value > 80)
    if valid.sum() < 20:
        return CardColor.UNKNOWN, 0.0
    hue = hsv[:, :, 0][valid]
    ratios = {
        CardColor.BUSTER: float(((hue < 12) | (hue > 170)).mean()),
        CardColor.ARTS: float(((hue > 94) & (hue < 132)).mean()),
        CardColor.QUICK: float(((hue > 36) & (hue < 92)).mean()),
    }
    color, confidence = max(ratios.items(), key=lambda item: item[1])
    return (color, confidence) if confidence >= 0.30 else (CardColor.UNKNOWN, confidence)


def detect_command_cards(screen: np.ndarray, layout: BattleLayout) -> list[CardDetection]:
    """Classify card bands by HSV; cards must be calibrated for the current UI scale."""
    height, width = screen.shape[:2]
    half_width = max(3, round(width * layout.card_color_sample_width / 2))
    half_height = max(3, round(height * layout.card_color_sample_height / 2))
    sample_y = round(height * layout.card_color_sample_y)
    cards: list[CardDetection] = []
    for index, point in enumerate(layout.cards):
        center_x, _ = point.pixels(width, height)
        crop = screen[
            max(0, sample_y - half_height) : min(height, sample_y + half_height),
            max(0, center_x - half_width) : min(width, center_x + half_width),
        ]
        color, confidence = _classify_hsv(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV))
        cards.append(CardDetection(index=index, color=color, confidence=confidence))
    return cards
