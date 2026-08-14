from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import yaml

from .adb import ADBClient
from .types import Rect


class RosterEndReached(RuntimeError):
    """The sorted servant list ended and the next card category appeared."""


@dataclass(frozen=True)
class ScanLayout:
    """Visible card grid geometry for a particular FGO filter/sort screen."""

    grid: Rect
    columns: int
    rows: int
    portrait_crop: Rect
    level_crop: Rect = Rect(0.25, 0.07, 0.70, 0.16)
    screen_template: str = ""
    screen_threshold: float = 0.82
    auto_confirm_threshold: float = 0.90
    servant_tab_rgb: tuple[int, int, int] = (195, 43, 29)
    servant_tab_min_ratio: float = 0.015

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ScanLayout:
        grid = Rect(*map(float, value["grid"]))
        portrait_crop = Rect(*map(float, value.get("portrait_crop", [0.08, 0.04, 0.84, 0.66])))
        return cls(
            grid,
            int(value["columns"]),
            int(value["rows"]),
            portrait_crop,
            Rect(*map(float, value.get("level_crop", [0.25, 0.07, 0.70, 0.16]))),
            str(value.get("screen_template", "")),
            float(value.get("screen_threshold", 0.82)),
            float(value.get("auto_confirm_threshold", 0.90)),
            tuple(map(int, value.get("servant_tab_rgb", [195, 43, 29]))),
            float(value.get("servant_tab_min_ratio", 0.015)),
        )

    @classmethod
    def from_yaml(cls, path: Path) -> ScanLayout:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.from_dict(raw["roster_scan"])


@dataclass(frozen=True)
class RosterHit:
    row: int
    column: int
    servant_id: str | None
    confidence: float
    fingerprint: str
    candidate_id: str | None = None
    current_level: int | None = None
    max_level: int | None = None
    level_confidence: float = 0.0


class CardLevelReader:
    """Read the white ``current/max`` glyphs in a servant-card level strip.

    FGO uses outlined glyphs, so this deliberately accepts a value only when
    its segmentation and both numbers are unambiguous.  Anything else remains
    ``None`` rather than becoming a fabricated progression value.
    """

    _FONTS = (
        cv2.FONT_HERSHEY_SIMPLEX,
        cv2.FONT_HERSHEY_DUPLEX,
        cv2.FONT_HERSHEY_COMPLEX,
        cv2.FONT_HERSHEY_TRIPLEX,
    )

    @staticmethod
    def _normal(image: np.ndarray) -> np.ndarray:
        trimmed = cv2.findNonZero(image)
        if trimmed is None:
            return np.zeros((28, 18), dtype=np.uint8)
        x, y, width, height = cv2.boundingRect(trimmed)
        crop = image[y : y + height, x : x + width]
        canvas = np.zeros((32, 22), dtype=np.uint8)
        scale = min(18 / max(crop.shape[1], 1), 27 / max(crop.shape[0], 1))
        resized = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        top = (canvas.shape[0] - resized.shape[0]) // 2
        left = (canvas.shape[1] - resized.shape[1]) // 2
        canvas[top : top + resized.shape[0], left : left + resized.shape[1]] = resized
        return canvas

    @classmethod
    def _templates(cls) -> dict[str, list[np.ndarray]]:
        samples: dict[str, list[np.ndarray]] = {str(value): [] for value in range(10)}
        for font in cls._FONTS:
            for scale in (0.60, 0.68, 0.76):
                for thickness in (1, 2, 3):
                    for value in range(10):
                        canvas = np.zeros((42, 30), dtype=np.uint8)
                        cv2.putText(
                            canvas, str(value), (3, 32), font, scale, 255, thickness, cv2.LINE_AA
                        )
                        samples[str(value)].append(cls._normal(canvas))
        return samples

    def __init__(self) -> None:
        self.templates = self._templates()

    @staticmethod
    def _white_mask(image: np.ndarray) -> np.ndarray:
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, (0, 0, 165), (180, 115, 255))
        return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((2, 2), np.uint8))

    def read(self, image: np.ndarray) -> tuple[int | None, int | None, float]:
        mask = self._white_mask(image)
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        glyphs: list[tuple[int, int, int, int]] = []
        for x, y, width, height, area in stats[1:count]:
            if height >= max(10, image.shape[0] // 3) and width >= 2 and area >= 12:
                glyphs.append((int(x), int(y), int(width), int(height)))
        glyphs.sort()
        tokens: list[str] = []
        scores: list[float] = []
        for x, y, width, height in glyphs:
            glyph = mask[y : y + height, x : x + width]
            # The slash is narrow, tall and diagonally filled; treating it as
            # a separator avoids confusing it with a thin digit one.
            if width <= max(3, height // 5):
                tokens.append("/")
                scores.append(1.0)
                continue
            normalized = self._normal(glyph)
            best_digit, best_score = "", -1.0
            for digit, samples in self.templates.items():
                score = max(
                    float(cv2.matchTemplate(normalized, sample, cv2.TM_CCOEFF_NORMED)[0, 0])
                    for sample in samples
                )
                if score > best_score:
                    best_digit, best_score = digit, score
            tokens.append(best_digit)
            scores.append(best_score)
        text = "".join(tokens)
        match = re.fullmatch(r"(\d{1,3})/(\d{1,3})", text)
        confidence = sum(scores) / len(scores) if scores else 0.0
        if match is None or confidence < 0.54:
            return None, None, confidence
        current, maximum = int(match.group(1)), int(match.group(2))
        if current < 1 or maximum < current or maximum > 120:
            return None, None, confidence
        return current, maximum, confidence


class RosterScanner:
    """Read-only, screen-driven account inventory scanner.

    `catalog_dir` holds voluntarily collected portrait templates named
    `<servant_id>.png`. Unknown cards are fingerprinted and saved for review;
    no game process, network traffic, or account credentials are accessed.
    """

    def __init__(self, catalog_dir: Path, review_dir: Path) -> None:
        self.catalog_dir = catalog_dir
        self.review_dir = review_dir
        self.level_reader = CardLevelReader()

    @property
    def _confirmations_path(self) -> Path:
        return self.review_dir / "confirmations.json"

    def _confirmations(self) -> dict[str, str]:
        try:
            import json

            data = json.loads(self._confirmations_path.read_text(encoding="utf-8"))
            return {str(key): str(value) for key, value in data.items()}
        except (OSError, TypeError, ValueError):
            return {}

    @staticmethod
    def _fingerprint(image: np.ndarray) -> str:
        resized = cv2.resize(image, (16, 16), interpolation=cv2.INTER_AREA)
        return hashlib.sha256(resized.tobytes()).hexdigest()[:16]

    def _catalog(self) -> dict[str, np.ndarray]:
        entries: dict[str, np.ndarray] = {}
        for path in self.catalog_dir.glob("*.png"):
            image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if image is not None:
                # Mooncell icon files include the card frame, class badge and
                # star strip.  The emulator scan deliberately excludes those
                # UI decorations, so apply the equivalent inner-art crop here.
                height, width = image.shape[:2]
                left, top = round(width * 0.05), round(height * 0.02)
                right, bottom = round(width * 0.91), round(height * 0.84)
                entries[path.stem] = image[top:bottom, left:right]
        return entries

    @staticmethod
    def _is_complete_servant_card(cell: np.ndarray) -> bool:
        """Reject a clipped row and non-servant card categories.

        A servant card has its own coloured class diamond at the upper-left
        and a dark/gold lower caption strip.  This detects the full card
        shape; a partially visible row is skipped before portrait extraction.
        """
        if cell.shape[0] < 180 or cell.shape[1] < 150:
            return False
        gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY)
        bottom = gray[round(gray.shape[0] * 0.84) :, :]
        if float((bottom < 210).mean()) < 0.45:
            return False
        # Command-code cards display a large silver rosette in their upper
        # left; servant cards place a class badge much lower and do not have a
        # high-saturation rainbow band across the upper fifth.
        hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV)
        upper = hsv[: round(cell.shape[0] * 0.26), :]
        vivid = (upper[:, :, 1] > 100) & (upper[:, :, 2] > 130)
        return float(vivid.mean()) < 0.55

    def _learned_catalog(self) -> dict[str, list[np.ndarray]]:
        entries: dict[str, list[np.ndarray]] = {}
        root = self.review_dir / "confirmed"
        for path in root.glob("*/*.png"):
            image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if image is not None:
                entries.setdefault(path.parent.name, []).append(image)
        return entries

    def _screen_template(self, layout: ScanLayout) -> np.ndarray | None:
        if not layout.screen_template:
            return None
        path = Path(layout.screen_template)
        if not path.is_absolute():
            path = self.catalog_dir.parents[1] / path
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        return image

    def validate_screen(self, screen: np.ndarray, layout: ScanLayout) -> float | None:
        """Return the page-anchor score, or None when no anchor is configured."""
        template = self._screen_template(layout)
        if template is None:
            return None
        gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        # The supplied anchor may be a full screenshot captured before a list
        # scroll.  Match only its stable header band against the stable header
        # band on the current screen; card rows below it are intentionally
        # allowed to change.
        # A compact navigation anchor is already a cropped header region.
        # Keep its original height and search that stable region within the
        # current header; full-screen legacy anchors still use their top band.
        if template.shape[0] < round(gray.shape[0] * 0.23):
            header_height = round(gray.shape[0] * 0.23)
            gray = gray[:header_height, :]
        else:
            header_height = min(round(gray.shape[0] * 0.23), template.shape[0])
            template = template[:header_height, :]
            gray = gray[:header_height, :]
        if template.shape[0] > gray.shape[0] or template.shape[1] > gray.shape[1]:
            return 0.0
        score = float(cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED).max())
        if score < layout.screen_threshold:
            raise ValueError(
                f"当前画面不是从者列表（页面锚点 {score:.1%} < {layout.screen_threshold:.1%}）。"
                "请先打开灵基一览→从者页面，再开始扫描。"
            )
        return score

    @staticmethod
    def _match(
        crop: np.ndarray,
        catalog: dict[str, np.ndarray],
        learned: dict[str, list[np.ndarray]],
    ) -> tuple[str | None, float]:
        if not catalog and not learned:
            return None, 0.0
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        normalized = cv2.resize(gray, (96, 96), interpolation=cv2.INTER_AREA)
        best_id: str | None = None
        best_score = -1.0
        for servant_id, template in catalog.items():
            resized = cv2.resize(template, (96, 96), interpolation=cv2.INTER_AREA)
            score = float(cv2.matchTemplate(normalized, resized, cv2.TM_CCOEFF_NORMED)[0, 0])
            if score > best_score:
                best_id, best_score = servant_id, score
        for servant_id, templates in learned.items():
            for template in templates:
                resized = cv2.resize(template, (96, 96), interpolation=cv2.INTER_AREA)
                score = float(cv2.matchTemplate(normalized, resized, cv2.TM_CCOEFF_NORMED)[0, 0])
                if score > best_score:
                    best_id, best_score = servant_id, score
        return best_id, best_score

    def scan_visible(self, screen: np.ndarray, layout: ScanLayout) -> list[RosterHit]:
        height, width = screen.shape[:2]
        x, y, grid_width, grid_height = layout.grid.pixels(width, height)
        cell_width, cell_height = grid_width // layout.columns, grid_height // layout.rows
        catalog = self._catalog()
        learned = self._learned_catalog()
        confirmations = self._confirmations()
        hits: list[RosterHit] = []
        portraits: list[np.ndarray] = []
        portraits_dir = self.review_dir / "portraits"
        portraits_dir.mkdir(parents=True, exist_ok=True)
        for row in range(layout.rows):
            for column in range(layout.columns):
                cell = screen[
                    y + row * cell_height : y + (row + 1) * cell_height,
                    x + column * cell_width : x + (column + 1) * cell_width,
                ]
                if not self._is_complete_servant_card(cell):
                    continue
                crop_x, crop_y, crop_width, crop_height = layout.portrait_crop.pixels(
                    cell.shape[1], cell.shape[0]
                )
                portrait = cell[crop_y : crop_y + crop_height, crop_x : crop_x + crop_width]
                level_x, level_y, level_width, level_height = layout.level_crop.pixels(
                    cell.shape[1], cell.shape[0]
                )
                level_strip = cell[level_y : level_y + level_height, level_x : level_x + level_width]
                current_level, max_level, level_confidence = self.level_reader.read(level_strip)
                portraits.append(portrait)
                fingerprint = self._fingerprint(portrait)
                candidate_id, confidence = self._match(portrait, catalog, learned)
                confirmed_id = confirmations.get(fingerprint)
                servant_id = confirmed_id or (
                    candidate_id if confidence >= layout.auto_confirm_threshold else None
                )
                if servant_id is None:
                    cv2.imwrite(str(portraits_dir / f"{fingerprint}.png"), portrait)
                if current_level is None or max_level is None:
                    levels_dir = self.review_dir / "levels"
                    levels_dir.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(levels_dir / f"{fingerprint}.png"), level_strip)
                hits.append(
                    RosterHit(
                        row, column, servant_id, confidence, fingerprint, candidate_id,
                        current_level, max_level, level_confidence,
                    )
                )
        # The servant inventory lists each servant once. A page filled with
        # repeated images is the normal end marker (command codes/concept
        # essences) after the final servant page, not a scan failure.
        normalized = [
            cv2.resize(cv2.cvtColor(item, cv2.COLOR_BGR2GRAY), (96, 96), interpolation=cv2.INTER_AREA)
            for item in portraits
        ]
        duplicate_pairs = 0
        for index, image in enumerate(normalized):
            for other in normalized[index + 1 :]:
                if float(cv2.matchTemplate(image, other, cv2.TM_CCOEFF_NORMED)[0, 0]) > 0.62:
                    duplicate_pairs += 1
        if len(hits) >= 6 and duplicate_pairs >= len(hits) // 2:
            raise RosterEndReached("已到达从者列表末尾（检测到非从者卡）。")
        return hits

    def capture_visible(self, adb: ADBClient, layout: ScanLayout) -> list[RosterHit]:
        screen = adb.screenshot()
        self.validate_screen(screen, layout)
        return self.scan_visible(screen, layout)
