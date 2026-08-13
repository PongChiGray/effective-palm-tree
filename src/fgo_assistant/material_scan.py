from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import cv2
import numpy as np
import yaml

from .adb import ADBClient
from .mooncell import MooncellClient, MooncellError
from .types import Rect


def _read_image(path: Path, flags: int) -> np.ndarray | None:
    """OpenCV on Windows cannot reliably read non-ASCII material filenames."""
    try:
        return cv2.imdecode(np.fromfile(path, dtype=np.uint8), flags)
    except OSError:
        return None


@dataclass(frozen=True)
class MaterialScanLayout:
    """Grid geometry of FGO's material inventory on one fixed screen layout."""

    grid: Rect
    columns: int
    rows: int
    icon_crop: Rect
    quantity_crop: Rect

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> MaterialScanLayout:
        return cls(
            grid=Rect(*map(float, value["grid"])),
            columns=int(value["columns"]),
            rows=int(value["rows"]),
            icon_crop=Rect(*map(float, value.get("icon_crop", [0.08, 0.05, 0.84, 0.68]))),
            quantity_crop=Rect(*map(float, value.get("quantity_crop", [0.28, 0.72, 0.66, 0.20]))),
        )

    @classmethod
    def from_yaml(cls, path: Path) -> MaterialScanLayout:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.from_dict(raw["material_scan"])


@dataclass(frozen=True)
class MaterialHit:
    row: int
    column: int
    material: str | None
    icon_confidence: float
    quantity: int | None
    quantity_confidence: float
    fingerprint: str
    candidate_material: str | None = None


@dataclass(frozen=True)
class MaterialSnapshot:
    created_at: str
    serial: str
    width: int
    height: int
    pages_scanned: int
    inventory_confirmed_complete: bool
    hits: tuple[MaterialHit, ...]

    def stock_by_material(self) -> dict[str, int | None]:
        """Keep an unreadable count unknown instead of silently treating it as 0."""
        result: dict[str, int | None] = {}
        for hit in self.hits:
            if hit.material is None:
                continue
            if hit.quantity is None:
                result[hit.material] = None
            elif hit.material not in result or result[hit.material] is not None:
                result[hit.material] = hit.quantity
        return result

    def display_by_material(self) -> dict[str, int | None]:
        """Return every visible material without merging distinct unknown cards."""
        result: dict[str, int | None] = {}
        for hit in self.hits:
            # Only confirmed names belong in the inventory summary.  A stale
            # candidate from a previous catalogue must not render as garbled
            # text or merge several unknown cards into one line.
            key = hit.material or f"待确认材料 #{hit.fingerprint[:6]}"
            if key not in result or hit.quantity is not None:
                result[key] = hit.quantity
        return result

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> MaterialSnapshot:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            created_at=raw["created_at"],
            serial=raw["serial"],
            width=int(raw["width"]),
            height=int(raw["height"]),
            pages_scanned=int(raw["pages_scanned"]),
            inventory_confirmed_complete=bool(raw.get("inventory_confirmed_complete", False)),
            hits=tuple(MaterialHit(**hit) for hit in raw["hits"]),
        )


class MaterialCatalogSync:
    """Build a private icon catalog only for the materials in the chosen goals.

    Material images are fetched from Mooncell's public page and cached under
    `.fgo-assistant/` by the caller. No account screenshot or inventory value is
    uploaded. Existing local icons are preserved for offline/manual use.
    """

    def __init__(self, catalog_dir: Path, mooncell: MooncellClient | None = None) -> None:
        self.catalog_dir = catalog_dir
        self.mooncell = mooncell or MooncellClient()

    def ensure(self, material_names: list[str] | tuple[str, ...] | set[str]) -> tuple[Path, ...]:
        self.catalog_dir.mkdir(parents=True, exist_ok=True)
        ready: list[Path] = []
        for material in sorted(set(material_names)):
            if any(character in material for character in "\\/\0"):
                raise ValueError(f"不安全的材料名称：{material!r}")
            output = self.catalog_dir / f"{material}.png"
            if output.exists():
                ready.append(output)
                continue
            try:
                request = Request(
                    self.mooncell.material_icon_url(material),
                    headers={"User-Agent": "FgoMuMuAssistant/0.1 (local personal assistant)"},
                )
                with urlopen(request, timeout=self.mooncell.timeout) as response:
                    image = cv2.imdecode(
                        np.frombuffer(response.read(), dtype=np.uint8), cv2.IMREAD_GRAYSCALE
                    )
            except (HTTPError, URLError, TimeoutError, MooncellError) as error:
                raise MooncellError(f"无法下载《{material}》的材料图标：{error}") from error
            if image is None:
                raise MooncellError(f"无法保存《{material}》的材料图标。")
            try:
                cv2.imencode(".png", image)[1].tofile(str(output))
            except OSError as error:
                raise MooncellError(f"无法保存《{material}》的材料图标：{error}") from error
            if not output.exists():
                raise MooncellError(f"无法保存《{material}》的材料图标。")
            ready.append(output)
        return tuple(ready)

    MATERIAL_CATEGORIES = ("分类:灵基再临素材", "分类:技能强化素材")

    @staticmethod
    def ready_catalog(catalog_dir: Path) -> tuple[list[str], list[str]]:
        """Return manifest entries and entries whose icon is missing.

        The Mooncell category size is not stable; the manifest created by the
        completed sync is the authority.  This prevents a valid smaller
        catalogue from being rejected by an arbitrary count threshold.
        """
        try:
            raw = json.loads((catalog_dir / "catalog.json").read_text(encoding="utf-8"))
            materials = [str(name) for name in raw.get("materials", []) if str(name).strip()]
        except (OSError, ValueError, TypeError):
            return [], []
        missing = [name for name in materials if not (catalog_dir / f"{name}.png").is_file()]
        return materials, missing

    def _category_members(self, category: str) -> list[str]:
        continuation: str | None = None
        names: list[str] = []
        while True:
            parameters: dict[str, object] = {
                "action": "query", "list": "categorymembers", "cmtitle": category,
                "cmnamespace": 0, "cmtype": "page", "cmlimit": 200,
            }
            if continuation:
                parameters["cmcontinue"] = continuation
            data = self.mooncell._get(parameters)
            if data.get("error"):
                raise MooncellError(f"Mooncell 材料分类读取失败：{data['error'].get('info', category)}")
            names.extend(str(item["title"]) for item in data.get("query", {}).get("categorymembers", []))
            continuation = data.get("continue", {}).get("cmcontinue")
            if not continuation:
                return names

    def sync_all(self, progress=None) -> tuple[Path, ...]:
        """Sync only official ascension and skill materials from Mooncell."""
        names = list(
            dict.fromkeys(
                name
                for category in self.MATERIAL_CATEGORIES
                for name in self._category_members(category)
            )
        )
        self.catalog_dir.mkdir(parents=True, exist_ok=True)
        # An old broad-item cache may contain mojibake/non-material names.  Do not
        # reuse it: every current member is fetched and the manifest is replaced.
        ready: list[Path] = []
        for index, name in enumerate(names, 1):
            path = self.catalog_dir / f"{name}.png"
            if not path.exists():
                try:
                    request = Request(self.mooncell.material_icon_url(name), headers={"User-Agent": "FgoMuMuAssistant/0.1"})
                    with urlopen(request, timeout=self.mooncell.timeout) as response:
                        image = cv2.imdecode(np.frombuffer(response.read(), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                    if image is not None:
                        cv2.imencode(".png", image)[1].tofile(str(path))
                except (HTTPError, URLError, TimeoutError, MooncellError):
                    continue
            if path.exists():
                ready.append(path)
            if progress:
                progress(index, len(names), name)
        (self.catalog_dir / "catalog.json").write_text(
            json.dumps({"schema_version": 1, "materials": [path.stem for path in ready]}, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return tuple(ready)


class DigitReader:
    """Small local digit recognizer calibrated with user-provided FGO glyphs.

    A full OCR model is intentionally not used: the material count is accepted
    only when every glyph can be compared with local samples named ``0.png``
    through ``9.png``.  Otherwise it remains unknown for user review.
    """

    def __init__(self, catalog_dir: Path, threshold: float = 0.72) -> None:
        self.catalog_dir = catalog_dir
        self.threshold = threshold

    def _catalog(self) -> dict[str, np.ndarray]:
        entries: dict[str, np.ndarray] = {}
        for digit in "0123456789":
            image = _read_image(self.catalog_dir / f"{digit}.png", cv2.IMREAD_GRAYSCALE)
            if image is not None:
                entries[digit] = self._binary(image)
        return entries

    @staticmethod
    def _binary(image: np.ndarray) -> np.ndarray:
        gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        _, result = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        return result

    def read(self, image: np.ndarray) -> tuple[int | None, float]:
        catalog = self._catalog()
        if len(catalog) != 10:
            return None, 0.0
        binary = self._binary(image)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes = sorted(
            (cv2.boundingRect(contour) for contour in contours),
            key=lambda item: item[0],
        )
        candidates = [box for box in boxes if box[2] >= 2 and box[3] >= max(4, image.shape[0] // 4)]
        if not candidates:
            return None, 0.0
        digits: list[str] = []
        scores: list[float] = []
        for x, y, width, height in candidates:
            glyph = binary[y : y + height, x : x + width]
            best_digit, best_score = "", -1.0
            for digit, sample in catalog.items():
                resized = cv2.resize(
                    glyph, (sample.shape[1], sample.shape[0]), interpolation=cv2.INTER_AREA
                )
                score = float(cv2.matchTemplate(resized, sample, cv2.TM_CCOEFF_NORMED)[0, 0])
                if score > best_score:
                    best_digit, best_score = digit, score
            if best_score < self.threshold:
                return None, max(best_score, 0.0)
            digits.append(best_digit)
            scores.append(best_score)
        try:
            return int("".join(digits)), sum(scores) / len(scores)
        except ValueError:
            return None, 0.0


class MaterialScanner:
    """Read visible material icons and counts from ordinary ADB screenshots."""

    def __init__(
        self,
        catalog_dir: Path,
        digit_catalog_dir: Path,
        review_dir: Path,
        *,
        icon_threshold: float = 0.82,
    ) -> None:
        self.catalog_dir = catalog_dir
        self.digit_reader = DigitReader(digit_catalog_dir)
        self.review_dir = review_dir
        self.icon_threshold = icon_threshold

    @property
    def _confirmations_path(self) -> Path:
        return self.review_dir / "confirmations.json"

    def _confirmations(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self._confirmations_path.read_text(encoding="utf-8"))
            known = set(self._catalog())
            return {
                str(key): value
                for key, value in raw.items()
                if isinstance(value, dict) and str(value.get("material", "")) in known
            }
        except (OSError, ValueError, TypeError):
            return {}

    @staticmethod
    def _fingerprint(image: np.ndarray) -> str:
        resized = cv2.resize(image, (16, 16), interpolation=cv2.INTER_AREA)
        return hashlib.sha256(resized.tobytes()).hexdigest()[:16]

    def _catalog(self) -> dict[str, np.ndarray]:
        entries: dict[str, np.ndarray] = {}
        try:
            manifest = json.loads((self.catalog_dir / "catalog.json").read_text(encoding="utf-8"))
            names = [str(item) for item in manifest.get("materials", [])]
        except (OSError, ValueError, TypeError):
            names = [path.stem for path in self.catalog_dir.glob("*.png")]
        for name in names:
            path = self.catalog_dir / f"{name}.png"
            image = _read_image(path, cv2.IMREAD_GRAYSCALE)
            if image is not None:
                entries[name] = image
        return entries

    def _match(self, crop: np.ndarray, catalog: dict[str, np.ndarray]) -> tuple[str | None, float]:
        if not catalog:
            return None, 0.0
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        normalized = cv2.resize(gray, (96, 96), interpolation=cv2.INTER_AREA)
        best_name, best_score = None, -1.0
        for material, template in catalog.items():
            resized = cv2.resize(template, (96, 96), interpolation=cv2.INTER_AREA)
            score = float(cv2.matchTemplate(normalized, resized, cv2.TM_CCOEFF_NORMED)[0, 0])
            if score > best_score:
                best_name, best_score = material, score
        return best_name, best_score

    @staticmethod
    def _looks_like_material_inventory(screen: np.ndarray, layout: MaterialScanLayout) -> bool:
        """Fail closed before swiping a screen that is not the item inventory.

        The material list has a two-column grid full of small item cells.  A
        formation or enhancement screen may be colorful too, but does not have
        this repeated density.  This guard intentionally stops rather than
        experimenting with swipes when the expected list is absent.
        """
        height, width = screen.shape[:2]
        x, y, grid_width, grid_height = layout.grid.pixels(width, height)
        grid = screen[y : y + grid_height, x : x + grid_width]
        if grid.size == 0:
            return False
        gray = cv2.cvtColor(grid, cv2.COLOR_BGR2GRAY)
        # Eight cards need enough local boundaries/texture and content across
        # most of the configured grid, not one large enhancement panel.
        edges = cv2.Canny(gray, 70, 150)
        occupied = (gray.std(axis=1) > 14).mean()
        return float(edges.mean()) > 7.0 and float(occupied) > 0.55

    def scan_visible(self, screen: np.ndarray, layout: MaterialScanLayout) -> list[MaterialHit]:
        height, width = screen.shape[:2]
        x, y, grid_width, grid_height = layout.grid.pixels(width, height)
        cell_width, cell_height = grid_width // layout.columns, grid_height // layout.rows
        catalog = self._catalog()
        confirmations = self._confirmations()
        icons_dir = self.review_dir / "icons"
        icons_dir.mkdir(parents=True, exist_ok=True)
        hits: list[MaterialHit] = []
        for row in range(layout.rows):
            for column in range(layout.columns):
                cell = screen[
                    y + row * cell_height : y + (row + 1) * cell_height,
                    x + column * cell_width : x + (column + 1) * cell_width,
                ]
                icon_x, icon_y, icon_width, icon_height = layout.icon_crop.pixels(
                    cell.shape[1], cell.shape[0]
                )
                quantity_x, quantity_y, quantity_width, quantity_height = (
                    layout.quantity_crop.pixels(cell.shape[1], cell.shape[0])
                )
                icon = cell[icon_y : icon_y + icon_height, icon_x : icon_x + icon_width]
                quantity_crop = cell[
                    quantity_y : quantity_y + quantity_height,
                    quantity_x : quantity_x + quantity_width,
                ]
                fingerprint = self._fingerprint(icon)
                candidate, icon_confidence = self._match(icon, catalog)
                confirmed = confirmations.get(fingerprint, {})
                material = str(confirmed["material"]) if "material" in confirmed else (
                    candidate if icon_confidence >= self.icon_threshold else None
                )
                quantity, quantity_confidence = self.digit_reader.read(quantity_crop)
                if "quantity" in confirmed:
                    quantity, quantity_confidence = int(confirmed["quantity"]), 1.0
                if material is None or quantity is None:
                    cv2.imwrite(str(icons_dir / f"{fingerprint}.png"), icon)
                hits.append(
                    MaterialHit(
                        row,
                        column,
                        material,
                        icon_confidence,
                        quantity,
                        quantity_confidence,
                        fingerprint,
                        candidate,
                    )
                )
        return hits

    def scan_and_save(
        self,
        adb: ADBClient,
        layout: MaterialScanLayout,
        cache_path: Path,
        *,
        pages: int = 1,
        scroll: bool = False,
        inventory_confirmed_complete: bool = False,
        stop_event: threading.Event | None = None,
    ) -> tuple[MaterialSnapshot, Path]:
        if pages < 1:
            raise ValueError("扫描页数至少为 1。")
        if pages > 1 and not scroll:
            raise ValueError("多页材料扫描会滑动列表；请显式启用 scroll。")
        serial = adb.ensure_ready()
        seen_pages: set[bytes] = set()
        hits: list[MaterialHit] = []
        dimensions = (0, 0)
        scanned_pages = 0
        for page in range(pages):
            if stop_event and stop_event.is_set():
                raise RuntimeError("用户已停止材料扫描。")
            screen = adb.screenshot()
            dimensions = (screen.shape[1], screen.shape[0])
            if not self._looks_like_material_inventory(screen, layout):
                raise RuntimeError("当前不是“菜单 → 个人空间 → 道具一览”的材料列表；已停止，未执行滑动。")
            gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
            x, y, grid_width, grid_height = layout.grid.pixels(dimensions[0], dimensions[1])
            reduced = cv2.resize(gray[y : y + grid_height, x : x + grid_width], (32, 18), interpolation=cv2.INTER_AREA)
            key = (reduced > int(reduced.mean())).astype(np.uint8).tobytes()
            if key in seen_pages:
                break
            seen_pages.add(key)
            hits.extend(self.scan_visible(screen, layout))
            scanned_pages += 1
            if page == pages - 1:
                break
            adb.swipe(
                (dimensions[0] // 2, round(dimensions[1] * 0.82)),
                (dimensions[0] // 2, round(dimensions[1] * 0.28)),
                550,
            )
            time.sleep(0.7)
        snapshot = MaterialSnapshot(
            created_at=datetime.now(UTC).isoformat(),
            serial=serial,
            width=dimensions[0],
            height=dimensions[1],
            pages_scanned=scanned_pages,
            inventory_confirmed_complete=inventory_confirmed_complete,
            hits=tuple(hits),
        )
        return snapshot, snapshot.save(cache_path)
