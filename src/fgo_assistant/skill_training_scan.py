"""Read-only scanners and review storage for FGO skill-training lists.

The two enhancement lists reuse the servant-card grid, but show a compact
``1/2/3`` or ``-/4/-/-/4`` value on each card.  This module deliberately
keeps an uncertain reading as *unknown*: it never turns an unreadable value
into level 0, and it never queues a game action.  The GUI presents those
cards to the player for a final identity/level confirmation.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Literal

import cv2
import numpy as np
import yaml

from .account_scan import RosterScanner
from .adb import ADBClient
from .types import Rect


TrainingKind = Literal["skills", "append"]


def parse_levels(value: str, slots: int) -> tuple[int | None, ...] | None:
    """Parse the values shown on a card without guessing missing slots.

    ``-`` means that an append skill is not unlocked, not level zero.  The
    parser is shared by the manual review field and tests, so confirmed data
    is validated before it reaches the cultivation snapshot.
    """

    normalized = value.strip().replace("－", "-").replace("／", "/").replace(" ", "")
    fields = normalized.split("/")
    if len(fields) != slots:
        return None
    levels: list[int | None] = []
    for field in fields:
        if field == "-":
            levels.append(None)
            continue
        if not field.isdecimal():
            return None
        number = int(field)
        if not 1 <= number <= 10:
            return None
        levels.append(number)
    return tuple(levels)


def format_levels(levels: tuple[int | None, ...]) -> str:
    return "/".join("-" if level is None else str(level) for level in levels)


def needs_training(kind: TrainingKind, levels: tuple[int | None, ...] | None, temporary: bool) -> bool:
    """Return true only for an unlocked, non-maxed, non-temporary skill."""

    if temporary or levels is None:
        return False
    expected = 3 if kind == "skills" else 5
    if len(levels) != expected:
        return False
    if kind == "skills" and any(level is None for level in levels):
        return False
    return any(level is not None and level < 10 for level in levels)


@dataclass(frozen=True)
class SkillTrainingLayout:
    grid: Rect
    columns: int
    rows: int
    portrait_crop: Rect
    level_crop: Rect
    auto_confirm_threshold: float = 0.90
    skills_grid: Rect | None = None
    skills_columns: int | None = None

    @classmethod
    def from_yaml(cls, path: Path) -> "SkillTrainingLayout":
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))["skill_training_scan"]
        skills_grid = raw.get("skills_grid")
        return cls(
            grid=Rect(*map(float, raw["grid"])),
            columns=int(raw["columns"]),
            rows=int(raw["rows"]),
            portrait_crop=Rect(*map(float, raw.get("portrait_crop", [0.05, 0.02, 0.86, 0.62]))),
            level_crop=Rect(*map(float, raw.get("level_crop", [0.13, 0.54, 0.74, 0.18]))),
            auto_confirm_threshold=float(raw.get("auto_confirm_threshold", 0.90)),
            skills_grid=Rect(*map(float, skills_grid)) if skills_grid else None,
            skills_columns=int(raw["skills_columns"]) if raw.get("skills_columns") else None,
        )

    def geometry(self, kind: TrainingKind) -> tuple[Rect, int]:
        if kind == "skills" and self.skills_grid is not None:
            return self.skills_grid, self.skills_columns or self.columns
        return self.grid, self.columns


@dataclass(frozen=True)
class SkillTrainingHit:
    kind: TrainingKind
    row: int
    column: int
    fingerprint: str
    servant_id: str | None
    candidate_id: str | None
    identity_confidence: float
    levels: tuple[int | None, ...] | None
    levels_confidence: float
    temporary: bool = False

    @property
    def eligible(self) -> bool:
        return self.servant_id is not None and needs_training(self.kind, self.levels, self.temporary)

    @property
    def requires_review(self) -> bool:
        return self.servant_id is None or self.levels is None or self.levels_confidence < 0.90


@dataclass(frozen=True)
class SkillTrainingSnapshot:
    created_at: str
    serial: str
    width: int
    height: int
    kind: TrainingKind
    pages_scanned: int
    hits: tuple[SkillTrainingHit, ...]

    @property
    def outstanding(self) -> tuple[SkillTrainingHit, ...]:
        return tuple(hit for hit in self.hits if hit.eligible)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> "SkillTrainingSnapshot":
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            created_at=str(raw["created_at"]), serial=str(raw["serial"]),
            width=int(raw["width"]), height=int(raw["height"]),
            kind=str(raw["kind"]), pages_scanned=int(raw["pages_scanned"]),
            hits=tuple(
                SkillTrainingHit(
                    **{**item, "levels": tuple(item["levels"]) if item.get("levels") is not None else None}
                )
                for item in raw.get("hits", [])
            ),
        )


class SkillLevelReader:
    """Conservative line-template reader for the outlined FGO level text.

    The catalogue contains complete, confirmed examples such as ``10_8_8``
    and ``dash_4_dash_dash_4``.  Comparing a complete line is much more
    reliable than a generic OCR engine for the white outlined glyphs.  A
    level combination without a close local example stays in review.
    """

    def __init__(self, catalog_dir: Path, threshold: float = 0.78) -> None:
        self.catalog_dir, self.threshold = catalog_dir, threshold

    @staticmethod
    def _binary(image: np.ndarray) -> np.ndarray:
        gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        return cv2.threshold(gray, 170, 255, cv2.THRESH_BINARY)[1]

    def _catalog(self) -> dict[tuple[int | None, ...], np.ndarray]:
        result: dict[tuple[int | None, ...], np.ndarray] = {}
        for path in self.catalog_dir.glob("*.png"):
            encoded = path.stem.replace("dash", "-").replace("_", "/")
            levels = parse_levels(encoded, encoded.count("/") + 1)
            if levels is None:
                continue
            image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if image is not None:
                # Seed samples are complete cards.  The saved crop mirrors
                # the layout's level crop and is normalised at match time.
                height, width = image.shape[:2]
                top, bottom = round(height * .52), round(height * .74)
                left, right = round(width * .26), round(width * .90)
                result[levels] = self._binary(image[top:bottom, left:right])
        return result

    def read(self, image: np.ndarray, slots: int) -> tuple[tuple[int | None, ...] | None, float]:
        catalog = self._catalog()
        catalog = {levels: sample for levels, sample in catalog.items() if len(levels) == slots}
        if not catalog:
            return None, 0.0
        binary = self._binary(image)
        best_levels: tuple[int | None, ...] | None = None
        best_score = -1.0
        for levels, sample in catalog.items():
            resized = cv2.resize(binary, (sample.shape[1], sample.shape[0]), interpolation=cv2.INTER_AREA)
            score = float(cv2.matchTemplate(resized, sample, cv2.TM_CCOEFF_NORMED)[0, 0])
            if score > best_score:
                best_levels, best_score = levels, score
        return (best_levels, best_score) if best_score >= self.threshold else (None, max(best_score, 0.0))


class SkillTrainingScanner:
    def __init__(self, catalog_dir: Path, review_dir: Path, level_catalog_dir: Path) -> None:
        self.catalog_dir = catalog_dir
        self.review_dir = review_dir
        self.level_reader = SkillLevelReader(level_catalog_dir)

    @staticmethod
    def _fingerprint(image: np.ndarray) -> str:
        small = cv2.resize(image, (32, 32), interpolation=cv2.INTER_AREA)
        return hashlib.sha256(small.tobytes()).hexdigest()[:16]

    @property
    def _confirmations_path(self) -> Path:
        return self.review_dir / "confirmations.json"

    def _confirmations(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self._confirmations_path.read_text(encoding="utf-8"))
            return {str(key): value for key, value in raw.items() if isinstance(value, dict)}
        except (OSError, ValueError, TypeError):
            return {}

    def scan_visible(self, screen: np.ndarray, layout: SkillTrainingLayout, kind: TrainingKind) -> list[SkillTrainingHit]:
        height, width = screen.shape[:2]
        grid, columns = layout.geometry(kind)
        grid_x, grid_y, grid_width, grid_height = grid.pixels(width, height)
        cell_width, cell_height = grid_width // columns, grid_height // layout.rows
        # Reuse the Mooncell and player-confirmed portrait matching catalogue.
        roster = RosterScanner(self.catalog_dir, self.review_dir.parent / "roster-review")
        catalog, learned = roster._catalog(), roster._learned_catalog()
        confirmations = self._confirmations()
        cards_dir = self.review_dir / "cards"
        cards_dir.mkdir(parents=True, exist_ok=True)
        hits: list[SkillTrainingHit] = []
        for row in range(layout.rows):
            for column in range(columns):
                cell = screen[
                    grid_y + row * cell_height : grid_y + (row + 1) * cell_height,
                    grid_x + column * cell_width : grid_x + (column + 1) * cell_width,
                ]
                if cell.size == 0 or float(cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY).mean()) < 22:
                    continue
                px, py, pw, ph = layout.portrait_crop.pixels(cell.shape[1], cell.shape[0])
                lx, ly, lw, lh = layout.level_crop.pixels(cell.shape[1], cell.shape[0])
                portrait = cell[py : py + ph, px : px + pw]
                level_image = cell[ly : ly + lh, lx : lx + lw]
                fingerprint = self._fingerprint(portrait)
                candidate, identity_confidence = roster._match(portrait, catalog, learned)
                levels, levels_confidence = self.level_reader.read(level_image, 3 if kind == "skills" else 5)
                confirmation = confirmations.get(fingerprint, {})
                confirmed_levels = confirmation.get("levels")
                if isinstance(confirmed_levels, list):
                    levels = tuple(item if item is None else int(item) for item in confirmed_levels)
                    levels_confidence = 1.0
                servant_id = confirmation.get("servant_id") or (
                    candidate if identity_confidence >= layout.auto_confirm_threshold else None
                )
                temporary = bool(confirmation.get("temporary", False))
                if confirmation.get("servant_id"):
                    identity_confidence = 1.0
                # A fully maxed card contributes no cultivation task.  It is
                # intentionally not stored or sent to review, even when its
                # portrait does not have a confident Mooncell match.
                if levels is not None and not needs_training(kind, levels, temporary):
                    continue
                if servant_id is None or levels is None or levels_confidence < 0.90:
                    cv2.imwrite(str(cards_dir / f"{fingerprint}.png"), cell)
                hits.append(SkillTrainingHit(
                    kind, row, column, fingerprint, str(servant_id) if servant_id else None,
                    candidate, identity_confidence, levels, levels_confidence, temporary,
                ))
        return hits

    @staticmethod
    def _page_key(screen: np.ndarray, layout: SkillTrainingLayout, kind: TrainingKind) -> bytes:
        h, w = screen.shape[:2]
        grid, _ = layout.geometry(kind)
        x, y, width, height = grid.pixels(w, h)
        gray = cv2.cvtColor(screen[y : y + height, x : x + width], cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, (32, 18), interpolation=cv2.INTER_AREA).tobytes()

    def scan(
        self, adb: ADBClient, layout: SkillTrainingLayout, kind: TrainingKind, *, pages: int,
        scroll: bool, stop_event: threading.Event | None = None,
        progress: Callable[[int, int, int, int], None] | None = None,
    ) -> SkillTrainingSnapshot:
        if pages < 1:
            raise ValueError("扫描页数至少为 1")
        serial = adb.ensure_ready()
        hits: list[SkillTrainingHit] = []
        seen_pages: set[bytes] = set()
        seen_cards: set[str] = set()
        dimensions = (0, 0)
        completed = 0
        for page in range(pages):
            if stop_event and stop_event.is_set():
                raise RuntimeError("用户已停止技能养成扫描")
            screen = adb.screenshot()
            dimensions = (screen.shape[1], screen.shape[0])
            key = self._page_key(screen, layout, kind)
            if key in seen_pages:
                break
            seen_pages.add(key)
            visible = self.scan_visible(screen, layout, kind)
            for hit in visible:
                if hit.fingerprint not in seen_cards:
                    seen_cards.add(hit.fingerprint)
                    hits.append(hit)
            completed += 1
            pending = sum(hit.requires_review for hit in hits)
            if progress:
                # ``pages`` is an upper bound.  Report the actual page being
                # read so a short account does not look like a failed 80-page
                # task while the next repeated screen is being detected.
                progress(completed, 0, len(hits), pending)
            if not scroll or page == pages - 1:
                break
            adb.swipe((dimensions[0] // 2, round(dimensions[1] * .82)), (dimensions[0] // 2, round(dimensions[1] * .28)), 550)
            time.sleep(.7)
        return SkillTrainingSnapshot(
            datetime.now(UTC).isoformat(), serial, dimensions[0], dimensions[1], kind, completed, tuple(hits)
        )


@dataclass(frozen=True)
class SkillTrainingReviewItem:
    fingerprint: str
    kind: TrainingKind
    image_file: str
    candidate_id: str | None
    identity_confidence: float
    levels: tuple[int | None, ...] | None
    levels_confidence: float


class SkillTrainingReviewStore:
    """Persistent review data.  Confirmations become next-scan calibration."""

    def __init__(self, review_dir: Path) -> None:
        self.review_dir = review_dir
        self.queue_path = review_dir / "pending.json"
        self.confirmations_path = review_dir / "confirmations.json"

    def pending(self) -> list[SkillTrainingReviewItem]:
        try:
            raw = json.loads(self.queue_path.read_text(encoding="utf-8"))
            return [
                SkillTrainingReviewItem(
                    **{**item, "levels": tuple(item["levels"]) if item.get("levels") is not None else None}
                )
                for item in raw.get("items", [])
            ]
        except (OSError, ValueError, TypeError):
            return []

    def _confirmations(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self.confirmations_path.read_text(encoding="utf-8"))
            return {str(key): value for key, value in raw.items() if isinstance(value, dict)}
        except (OSError, ValueError, TypeError):
            return {}

    def queue_hits(self, hits: list[SkillTrainingHit] | tuple[SkillTrainingHit, ...]) -> list[SkillTrainingReviewItem]:
        confirmations = self._confirmations()
        queued = {item.fingerprint: item for item in self.pending()}
        for hit in hits:
            if not hit.requires_review or hit.fingerprint in confirmations:
                queued.pop(hit.fingerprint, None)
                continue
            image_file = f"cards/{hit.fingerprint}.png"
            if not (self.review_dir / image_file).exists():
                continue
            queued[hit.fingerprint] = SkillTrainingReviewItem(
                hit.fingerprint, hit.kind, image_file, hit.candidate_id, hit.identity_confidence,
                hit.levels, hit.levels_confidence,
            )
        result = sorted(queued.values(), key=lambda item: (item.kind, item.identity_confidence, item.levels_confidence))
        self._write_pending(result)
        return result

    def confirm(self, item: SkillTrainingReviewItem, servant_id: str, levels: tuple[int | None, ...], temporary: bool) -> list[SkillTrainingReviewItem]:
        expected = 3 if item.kind == "skills" else 5
        if len(levels) != expected:
            raise ValueError("技能槽位数量与当前确认卡不一致")
        if item.kind == "skills" and any(level is None for level in levels):
            raise ValueError("普通技能的 3 个等级都必须填写 1–10")
        confirmations = self._confirmations()
        confirmations[item.fingerprint] = {"servant_id": servant_id, "levels": list(levels), "temporary": temporary}
        self.review_dir.mkdir(parents=True, exist_ok=True)
        self.confirmations_path.write_text(json.dumps(confirmations, ensure_ascii=False, indent=2), encoding="utf-8")
        remaining = [entry for entry in self.pending() if entry.fingerprint != item.fingerprint]
        self._write_pending(remaining)
        return remaining

    def _write_pending(self, items: list[SkillTrainingReviewItem]) -> None:
        self.review_dir.mkdir(parents=True, exist_ok=True)
        self.queue_path.write_text(json.dumps({"schema_version": 1, "items": [asdict(item) for item in items]}, ensure_ascii=False, indent=2), encoding="utf-8")
