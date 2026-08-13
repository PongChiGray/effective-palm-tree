from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import cv2
import numpy as np
import yaml

from .adb import ADBClient
from .material_scan import DigitReader
from .mooncell import MooncellClient, MooncellError
from .types import Point, Rect
from .vision import Vision


class SupportSelectionPaused(RuntimeError):
    """The configured fallback requires the user to choose a support manually."""


_CLASSES = {
    "all",
    "saber",
    "archer",
    "lancer",
    "rider",
    "caster",
    "assassin",
    "berserker",
    "extra",
    "mix",
}
_FALLBACKS = {"manual", "first", "stop"}
_MODES = {"preferred", "first", "manual"}


def _strict_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{field} 必须是 true 或 false。")
    return value


def _optional_bool(value: Any, field: str) -> bool | None:
    if value is None:
        return None
    return _strict_bool(value, field)


def _names(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = value
    else:
        raise TypeError(f"{field} 必须是名称或名称列表。")
    result: list[str] = []
    for item in values:
        name = str(item).strip()
        if not name:
            raise ValueError(f"{field} 不能包含空名称。")
        if name not in result:
            result.append(name)
    return tuple(result)


def _skill_values(value: Any, field: str) -> tuple[int | None, int | None, int | None]:
    if value is None:
        return (None, None, None)
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{field} 必须是三个元素，例如 [10, null, 10]。")
    result: list[int | None] = []
    for item in value:
        if item is None or item in {"*", ""}:
            result.append(None)
            continue
        if isinstance(item, bool):
            raise TypeError(f"{field} 中的技能等级必须在 1..10。")
        number = int(item)
        if not 1 <= number <= 10:
            raise ValueError(f"{field} 中的技能等级必须在 1..10。")
        result.append(number)
    return tuple(result)  # type: ignore[return-value]


@dataclass(frozen=True)
class SupportSearch:
    id: str
    mode: str = "preferred"
    servants: tuple[str, ...] = ()
    craft_essences: tuple[str, ...] = ()
    skill_levels: tuple[int | None, int | None, int | None] = (None, None, None)
    skill_minimum: tuple[int | None, int | None, int | None] = (None, None, None)
    friends_only: bool | None = None
    friend_names: tuple[str, ...] = ()
    mlb: bool | None = None
    max_ascended: bool | None = None
    support_class: str | None = None
    max_refreshes: int = 3
    fallback: str = "manual"
    icon_threshold: float = 0.78
    marker_threshold: float = 0.80
    skill_threshold: float = 0.72

    @classmethod
    def from_dict(cls, value: dict[str, Any], *, search_id: str | None = None) -> SupportSearch:
        allowed = {
            "id",
            "mode",
            "servants",
            "craft_essences",
            "skill_levels",
            "skill_minimum",
            "friends_only",
            "friend_names",
            "mlb",
            "max_ascended",
            "support_class",
            "max_refreshes",
            "fallback",
            "icon_threshold",
            "marker_threshold",
            "skill_threshold",
        }
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise ValueError(f"助战搜索包含未知字段：{', '.join(unknown)}")
        identifier = str(search_id or value.get("id", "inline")).strip()
        if not identifier:
            raise ValueError("助战搜索 id 不能为空。")
        mode = str(value.get("mode", "preferred")).lower()
        if mode not in _MODES:
            raise ValueError("助战 mode 只能是 preferred、first 或 manual。")
        fallback = str(value.get("fallback", "manual")).lower()
        if fallback not in _FALLBACKS:
            raise ValueError("助战 fallback 只能是 manual、first 或 stop。")
        support_class = value.get("support_class")
        if support_class is not None:
            support_class = str(support_class).lower()
            if support_class not in _CLASSES:
                raise ValueError(f"不支持的助战职阶：{support_class}")
        max_refreshes = int(value.get("max_refreshes", 3))
        if not 0 <= max_refreshes <= 20:
            raise ValueError("max_refreshes 必须在 0..20。")
        skill_levels = _skill_values(value.get("skill_levels"), "skill_levels")
        skill_minimum = _skill_values(value.get("skill_minimum"), "skill_minimum")
        if any(
            exact is not None and minimum is not None
            for exact, minimum in zip(skill_levels, skill_minimum, strict=True)
        ):
            raise ValueError("同一技能不能同时配置 skill_levels 和 skill_minimum。")
        result = cls(
            id=identifier,
            mode=mode,
            servants=_names(value.get("servants"), "servants"),
            craft_essences=_names(value.get("craft_essences"), "craft_essences"),
            skill_levels=skill_levels,
            skill_minimum=skill_minimum,
            friends_only=_optional_bool(value.get("friends_only"), "friends_only"),
            friend_names=_names(value.get("friend_names"), "friend_names"),
            mlb=_optional_bool(value.get("mlb"), "mlb"),
            max_ascended=_optional_bool(value.get("max_ascended"), "max_ascended"),
            support_class=support_class,
            max_refreshes=max_refreshes,
            fallback=fallback,
            icon_threshold=float(value.get("icon_threshold", 0.78)),
            marker_threshold=float(value.get("marker_threshold", 0.80)),
            skill_threshold=float(value.get("skill_threshold", 0.72)),
        )
        for field, threshold in (
            ("icon_threshold", result.icon_threshold),
            ("marker_threshold", result.marker_threshold),
            ("skill_threshold", result.skill_threshold),
        ):
            if not 0.1 <= threshold <= 1:
                raise ValueError(f"{field} 必须在 0.1..1。")
        if result.max_ascended is not None and not result.servants:
            raise ValueError("max_ascended 需要同时指定 servants，才能确认是哪名从者的阶段头像。")
        if mode == "preferred" and not result.has_filters:
            raise ValueError("preferred 至少需要选择一个筛选条件；不筛选请使用 mode=first。")
        return result

    @property
    def has_filters(self) -> bool:
        return any(
            (
                self.servants,
                self.craft_essences,
                any(value is not None for value in self.skill_levels),
                any(value is not None for value in self.skill_minimum),
                self.friends_only is not None,
                self.friend_names,
                self.mlb is not None,
                self.max_ascended is not None,
                self.support_class is not None,
            )
        )


@dataclass(frozen=True)
class SupportSearchLibrary:
    searches: dict[str, SupportSearch]

    @classmethod
    def from_yaml(cls, path: Path) -> SupportSearchLibrary:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise TypeError("助战搜索配置必须是 YAML 对象。")
        unknown = sorted(set(raw) - {"schema_version", "searches"})
        if unknown:
            raise ValueError(f"助战搜索配置包含未知顶层字段：{', '.join(unknown)}")
        if raw.get("schema_version") != 1:
            raise ValueError("助战搜索配置 schema_version 必须是 1。")
        items = raw.get("searches")
        if not isinstance(items, list) or not items:
            raise ValueError("助战搜索配置 searches 必须是非空列表。")
        searches: dict[str, SupportSearch] = {}
        for item in items:
            if not isinstance(item, dict):
                raise TypeError("每条助战搜索必须是 YAML 对象。")
            search = SupportSearch.from_dict(item)
            if search.id in searches:
                raise ValueError(f"助战搜索 id 重复：{search.id}")
            searches[search.id] = search
        return cls(searches)

    def get(self, search_id: str) -> SupportSearch:
        try:
            return self.searches[search_id]
        except KeyError as error:
            raise ValueError(f"未定义助战搜索：{search_id}") from error


@dataclass(frozen=True)
class SupportLayout:
    list_area: Rect
    visible_rows: int
    servant_icon: Rect
    craft_essence_icon: Rect
    skill_crops: tuple[Rect, Rect, Rect]
    friend_marker: Rect
    friend_name: Rect
    mlb_marker: Rect
    selection_point: Point
    page_template: str = "support_list"
    refresh_template: str = "support_refresh"
    refresh_confirm_template: str | None = None
    class_template_prefix: str = "support_class_"
    settle_seconds: float = 1.0

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> SupportLayout:
        allowed = {
            "list_area",
            "visible_rows",
            "servant_icon",
            "craft_essence_icon",
            "skill_crops",
            "friend_marker",
            "friend_name",
            "mlb_marker",
            "selection_point",
            "page_template",
            "refresh_template",
            "refresh_confirm_template",
            "class_template_prefix",
            "settle_seconds",
        }
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise ValueError(f"助战布局包含未知字段：{', '.join(unknown)}")
        visible_rows = int(value["visible_rows"])
        if not 1 <= visible_rows <= 8:
            raise ValueError("visible_rows 必须在 1..8。")
        skill_crops = value["skill_crops"]
        if not isinstance(skill_crops, list) or len(skill_crops) != 3:
            raise ValueError("skill_crops 必须包含三个矩形。")
        point = value.get("selection_point", [0.12, 0.50])
        result = cls(
            list_area=Rect(*map(float, value["list_area"])),
            visible_rows=visible_rows,
            servant_icon=Rect(*map(float, value["servant_icon"])),
            craft_essence_icon=Rect(*map(float, value["craft_essence_icon"])),
            skill_crops=tuple(Rect(*map(float, item)) for item in skill_crops),  # type: ignore[arg-type]
            friend_marker=Rect(*map(float, value["friend_marker"])),
            friend_name=Rect(*map(float, value["friend_name"])),
            mlb_marker=Rect(*map(float, value["mlb_marker"])),
            selection_point=Point(*map(float, point)),
            page_template=str(value.get("page_template", "support_list")),
            refresh_template=str(value.get("refresh_template", "support_refresh")),
            refresh_confirm_template=value.get("refresh_confirm_template"),
            class_template_prefix=str(value.get("class_template_prefix", "support_class_")),
            settle_seconds=float(value.get("settle_seconds", 1.0)),
        )
        if not 0 <= result.settle_seconds <= 10:
            raise ValueError("settle_seconds 必须在 0..10。")
        for rect in (
            result.list_area,
            result.servant_icon,
            result.craft_essence_icon,
            *result.skill_crops,
            result.friend_marker,
            result.friend_name,
            result.mlb_marker,
        ):
            if min(rect.x, rect.y, rect.width, rect.height) < 0:
                raise ValueError("助战布局矩形不能包含负数。")
            if rect.x + rect.width > 1.001 or rect.y + rect.height > 1.001:
                raise ValueError("助战布局矩形必须位于所属区域的 0..1 范围内。")
        if not (0 <= result.selection_point.x <= 1 and 0 <= result.selection_point.y <= 1):
            raise ValueError("selection_point 必须位于助战行的 0..1 范围内。")
        return result

    @classmethod
    def from_yaml(cls, path: Path) -> SupportLayout:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return cls.from_dict(raw.get("support_layout", raw))


@dataclass(frozen=True)
class SupportRowMatch:
    row: int
    matched: bool
    confidence: float
    servant: str | None
    craft_essence: str | None
    skills: tuple[int | None, int | None, int | None]
    reasons: tuple[str, ...]


class _IconCatalog:
    def __init__(self, root: Path) -> None:
        self.root = root

    def load(self, kind: str, wanted: tuple[str, ...] = ()) -> dict[str, list[np.ndarray]]:
        result: dict[str, list[np.ndarray]] = {}
        directory = self.root / kind
        if not directory.exists():
            return result
        wanted_set = set(wanted)
        for path in directory.glob("*.png"):
            logical_name = path.stem.split("__", 1)[0]
            if wanted_set and logical_name not in wanted_set:
                continue
            image = _read_gray(path)
            if image is not None:
                result.setdefault(logical_name, []).append(image)
        return result

    def missing(self, kind: str, wanted: tuple[str, ...]) -> list[str]:
        present = set(self.load(kind, wanted))
        return sorted(set(wanted) - present)


def _normalized_gray(image: np.ndarray, size: tuple[int, int] = (96, 96)) -> np.ndarray:
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, size, interpolation=cv2.INTER_AREA)


def _read_gray(path: Path) -> np.ndarray | None:
    """Read Unicode Windows paths without relying on OpenCV's narrow path API."""
    if not path.exists():
        return None
    return cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def _write_png(path: Path, image: np.ndarray) -> bool:
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        return False
    path.write_bytes(encoded.tobytes())
    return True


def _icon_match(
    crop: np.ndarray, catalog: dict[str, list[np.ndarray]]
) -> tuple[str | None, float]:
    if not catalog or crop.size == 0:
        return None, 0.0
    normalized = _normalized_gray(crop)
    best_name, best_score = None, -1.0
    for name, samples in catalog.items():
        for sample in samples:
            resized = _normalized_gray(sample)
            score = float(cv2.matchTemplate(normalized, resized, cv2.TM_CCOEFF_NORMED)[0, 0])
            if score > best_score:
                best_name, best_score = name, score
    return best_name, max(0.0, best_score)


def _crop(image: np.ndarray, rect: Rect) -> np.ndarray:
    x, y, width, height = rect.pixels(image.shape[1], image.shape[0])
    return image[y : y + height, x : x + width]


class SupportSelector:
    """FGA-style optional support filters over a calibrated support-list layout.

    Filter groups are combined with AND. Multiple names inside the same group are
    alternatives (OR). An omitted group is never read and never affects matching.
    """

    def __init__(
        self,
        adb: ADBClient,
        templates: Path,
        layout: SupportLayout,
        catalog_dir: Path,
        digit_catalog_dir: Path,
        *,
        stop_event: threading.Event | None = None,
        log=print,
    ) -> None:
        self.adb = adb
        self.vision = Vision(templates)
        self.layout = layout
        self.catalog = _IconCatalog(catalog_dir)
        self.digit_catalog_dir = digit_catalog_dir
        self.stop_event = stop_event or threading.Event()
        self.log = log

    def _check_stopped(self) -> None:
        if self.stop_event.is_set():
            raise RuntimeError("用户已请求停止助战搜索。")

    def _wait(self, seconds: float) -> None:
        if self.stop_event.wait(seconds):
            raise RuntimeError("用户已请求停止助战搜索。")

    def _template_required(self, name: str) -> None:
        if self.vision.templates.get(name) is None:
            raise ValueError(f"助战搜索缺少模板：{name}")

    def preflight(self, search: SupportSearch, *, interactive: bool = True) -> None:
        self._template_required(self.layout.page_template)
        if interactive and search.support_class:
            self._template_required(f"{self.layout.class_template_prefix}{search.support_class}")
        if interactive and search.mode == "preferred" and search.max_refreshes:
            self._template_required(self.layout.refresh_template)
            if self.layout.refresh_confirm_template:
                self._template_required(self.layout.refresh_confirm_template)
        for kind, names in (
            ("servants", search.servants),
            ("craft_essences", search.craft_essences),
            ("friends", search.friend_names),
        ):
            missing = self.catalog.missing(kind, names)
            if missing:
                raise ValueError(f"助战目录 {kind} 缺少：{', '.join(missing)}")
        if search.max_ascended is not None:
            missing = self.catalog.missing("servants_max", search.servants)
            if missing:
                raise ValueError(
                    "判断满再临需要 servants_max 阶段头像，当前缺少：" + ", ".join(missing)
                )
        if any(value is not None for value in (*search.skill_levels, *search.skill_minimum)):
            missing_digits = [
                digit
                for digit in "0123456789"
                if not (self.digit_catalog_dir / f"{digit}.png").exists()
            ]
            if missing_digits:
                raise ValueError("识别技能等级前必须采集完整的 0..9 数字模板。")
        for marker, needed in (("friend", search.friends_only), ("mlb", search.mlb)):
            if needed is not None and not (self.catalog.root / "markers" / f"{marker}.png").exists():
                raise ValueError(f"判断 {marker} 前必须采集 markers/{marker}.png。")

    def _rows(self, screen: np.ndarray) -> list[np.ndarray]:
        area = _crop(screen, self.layout.list_area)
        row_height = area.shape[0] // self.layout.visible_rows
        return [
            area[index * row_height : (index + 1) * row_height]
            for index in range(self.layout.visible_rows)
        ]

    def _marker(self, row: np.ndarray, rect: Rect, name: str) -> float:
        sample = _read_gray(self.catalog.root / "markers" / f"{name}.png")
        if sample is None:
            return 0.0
        _, score = _icon_match(_crop(row, rect), {name: [sample]})
        return score

    def scan(self, screen: np.ndarray, search: SupportSearch) -> tuple[SupportRowMatch, ...]:
        servants = self.catalog.load("servants", search.servants)
        craft_essences = self.catalog.load("craft_essences", search.craft_essences)
        friends = self.catalog.load("friends", search.friend_names)
        max_servants = self.catalog.load("servants_max", search.servants)
        digit_reader = DigitReader(self.digit_catalog_dir, search.skill_threshold)
        results: list[SupportRowMatch] = []
        for index, row in enumerate(self._rows(screen)):
            reasons: list[str] = []
            scores: list[float] = []
            matched = True
            servant_name: str | None = None
            ce_name: str | None = None
            skills: list[int | None] = [None, None, None]

            if search.servants:
                servant_name, score = _icon_match(_crop(row, self.layout.servant_icon), servants)
                scores.append(score)
                if servant_name not in search.servants or score < search.icon_threshold:
                    matched = False
                    reasons.append(f"从者未命中({score:.0%})")
            if search.max_ascended is not None:
                max_name, score = _icon_match(
                    _crop(row, self.layout.servant_icon), max_servants
                )
                is_max = max_name in search.servants and score >= search.icon_threshold
                scores.append(score)
                if is_max != search.max_ascended:
                    matched = False
                    reasons.append("灵基阶段不符")
            if search.craft_essences:
                ce_name, score = _icon_match(
                    _crop(row, self.layout.craft_essence_icon), craft_essences
                )
                scores.append(score)
                if ce_name not in search.craft_essences or score < search.icon_threshold:
                    matched = False
                    reasons.append(f"礼装未命中({score:.0%})")
            for slot, (exact, minimum, rect) in enumerate(
                zip(search.skill_levels, search.skill_minimum, self.layout.skill_crops, strict=True)
            ):
                if exact is None and minimum is None:
                    continue
                level, score = digit_reader.read(_crop(row, rect))
                skills[slot] = level
                scores.append(score)
                if level is None or (exact is not None and level != exact):
                    matched = False
                    reasons.append(f"技能{slot + 1}等级不符")
                elif minimum is not None and level < minimum:
                    matched = False
                    reasons.append(f"技能{slot + 1}低于{minimum}")
            for expected, rect, marker, label in (
                (search.friends_only, self.layout.friend_marker, "friend", "好友状态"),
                (search.mlb, self.layout.mlb_marker, "mlb", "礼装满破状态"),
            ):
                if expected is None:
                    continue
                score = self._marker(row, rect, marker)
                scores.append(score if expected else 1 - score)
                present = score >= search.marker_threshold
                if present != expected:
                    matched = False
                    reasons.append(f"{label}不符")
            if search.friend_names:
                friend_name, score = _icon_match(_crop(row, self.layout.friend_name), friends)
                scores.append(score)
                if friend_name not in search.friend_names or score < search.icon_threshold:
                    matched = False
                    reasons.append(f"好友名未命中({score:.0%})")
            results.append(
                SupportRowMatch(
                    row=index,
                    matched=matched,
                    confidence=min(scores) if scores else 1.0,
                    servant=servant_name,
                    craft_essence=ce_name,
                    skills=tuple(skills),  # type: ignore[arg-type]
                    reasons=tuple(reasons),
                )
            )
        return tuple(results)

    def _require_page(self, screen: np.ndarray) -> None:
        if self.vision.find(screen, self.layout.page_template) is None:
            raise LookupError("当前画面不是已校准的助战列表，为避免误点已停止。")

    def _tap_template(self, name: str, *, require_page: bool = False) -> None:
        screen = self.adb.screenshot()
        if require_page:
            self._require_page(screen)
        match = self.vision.require(screen, name)
        x, y, width, height = match.rect.pixels(screen.shape[1], screen.shape[0])
        self.adb.tap(x + width // 2, y + height // 2)

    def _select_row(self, screen: np.ndarray, row: int) -> None:
        area_x, area_y, area_width, area_height = self.layout.list_area.pixels(
            screen.shape[1], screen.shape[0]
        )
        row_height = area_height / self.layout.visible_rows
        x = round(area_x + self.layout.selection_point.x * area_width)
        y = round(area_y + (row + self.layout.selection_point.y) * row_height)
        self.log(f"选择助战列表第 {row + 1} 行：({x}, {y})")
        self.adb.tap(x, y)

    def select(self, search: SupportSearch) -> SupportRowMatch | None:
        self.preflight(search)
        self._check_stopped()
        if search.mode == "manual":
            raise SupportSelectionPaused("助战搜索配置为 manual，请手动选择后继续。")
        if search.support_class:
            self._tap_template(
                f"{self.layout.class_template_prefix}{search.support_class}", require_page=True
            )
            self._wait(self.layout.settle_seconds)
        screen = self.adb.screenshot()
        self._require_page(screen)
        if search.mode == "first":
            self._select_row(screen, 0)
            return None

        for refresh in range(search.max_refreshes + 1):
            self._check_stopped()
            screen = self.adb.screenshot()
            self._require_page(screen)
            rows = self.scan(screen, search)
            selected = next((row for row in rows if row.matched), None)
            for row in rows:
                detail = "命中" if row.matched else "、".join(row.reasons)
                self.log(f"助战第 {row.row + 1} 行：{detail}；置信度 {row.confidence:.0%}")
            if selected is not None:
                self._select_row(screen, selected.row)
                return selected
            if refresh < search.max_refreshes:
                self.log(f"未找到符合条件的助战，刷新 {refresh + 1}/{search.max_refreshes}。")
                self._tap_template(self.layout.refresh_template, require_page=True)
                if self.layout.refresh_confirm_template:
                    self._wait(0.25)
                    self._tap_template(self.layout.refresh_confirm_template)
                self._wait(self.layout.settle_seconds)

        if search.fallback == "first":
            screen = self.adb.screenshot()
            self._require_page(screen)
            self.log("达到刷新上限，按 fallback=first 选择第一行。")
            self._select_row(screen, 0)
            return None
        if search.fallback == "manual":
            raise SupportSelectionPaused("没有找到符合条件的助战，请手动选择后继续。")
        raise LookupError("达到助战刷新上限且没有命中，已按 fallback=stop 停止。")

    def inspect_current(self, search: SupportSearch) -> tuple[SupportRowMatch, ...]:
        """Read the currently visible list without changing class, refreshing, or clicking."""
        self.preflight(search, interactive=False)
        screen = self.adb.screenshot()
        self._require_page(screen)
        return self.scan(screen, search)


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|\0]", "_", name).strip(" .")
    if not cleaned:
        raise ValueError(f"无法把名称转换为安全文件名：{name!r}")
    return cleaned


class MooncellSupportCatalogSync:
    """Seed local support references from public Mooncell page images.

    The downloaded image is a reference candidate. Live support matching still
    requires visual calibration because game UI crops may differ from wiki art.
    """

    _KINDS: ClassVar[dict[str, str]] = {
        "servant": "servants",
        "craft_essence": "craft_essences",
    }

    def __init__(self, catalog_dir: Path, mooncell: MooncellClient | None = None) -> None:
        self.catalog_dir = catalog_dir
        self.mooncell = mooncell or MooncellClient()

    def ensure(self, kind: str, names: list[str] | tuple[str, ...]) -> tuple[Path, ...]:
        if kind not in self._KINDS:
            raise ValueError("kind 只能是 servant 或 craft_essence。")
        directory = self.catalog_dir / self._KINDS[kind]
        directory.mkdir(parents=True, exist_ok=True)
        ready: list[Path] = []
        for name in dict.fromkeys(names):
            output = directory / f"{_safe_filename(name)}.png"
            if output.exists():
                ready.append(output)
                continue
            url = self.mooncell.material_icon_url(name)
            image = cv2.imdecode(
                np.frombuffer(self.mooncell.download_bytes(url), dtype=np.uint8),
                cv2.IMREAD_GRAYSCALE,
            )
            if image is None or not _write_png(output, image):
                raise MooncellError(f"无法保存 Mooncell《{name}》的助战参考图。")
            ready.append(output)
        return tuple(ready)
