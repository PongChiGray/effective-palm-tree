from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import yaml

from .adb import ADBClient
from .account_scan import CardLevelReader
from .material_scan import DigitReader
from .safety import forbid_auto_formation
from .types import Point, Rect
from .vision import Vision


class AccountAssetValidationError(ValueError):
    pass


_FIELD_KINDS = {"icon", "number", "level_pair"}
_ASSET_KINDS = {
    "servant",
    "craft_essence",
    "mystic_code",
    "command_code",
    "command_code_loadout",
    "party",
}
_OPTIONAL_PLANNING_KINDS = {"command_code", "command_code_loadout"}


def _only(value: dict[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise AccountAssetValidationError(f"{label} 包含未知字段：{', '.join(unknown)}。")


def _rect(value: Any, label: str) -> Rect:
    if not isinstance(value, list) or len(value) != 4:
        raise AccountAssetValidationError(f"{label} 必须是四个归一化数字。")
    numbers = tuple(float(item) for item in value)
    if any(item < 0 or item > 1 for item in numbers):
        raise AccountAssetValidationError(f"{label} 的每个值必须在 0..1。")
    if numbers[2] <= 0 or numbers[3] <= 0 or numbers[0] + numbers[2] > 1:
        raise AccountAssetValidationError(f"{label} 横向区域无效。")
    if numbers[1] + numbers[3] > 1:
        raise AccountAssetValidationError(f"{label} 纵向区域无效。")
    return Rect(*numbers)


def _point(value: Any, label: str) -> Point:
    if not isinstance(value, list) or len(value) != 2:
        raise AccountAssetValidationError(f"{label} 必须是两个归一化数字。")
    numbers = tuple(float(item) for item in value)
    if any(item < 0 or item > 1 for item in numbers):
        raise AccountAssetValidationError(f"{label} 的每个值必须在 0..1。")
    return Point(*numbers)


@dataclass(frozen=True)
class AssetFieldSpec:
    kind: str
    rect: Rect
    catalog: str = ""
    threshold: float = 0.82

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> AssetFieldSpec:
        _only(value, {"kind", "rect", "catalog", "threshold"}, label)
        kind = str(value.get("kind", ""))
        if kind not in _FIELD_KINDS:
            raise AccountAssetValidationError(f"{label}.kind 必须是 icon、number 或 level_pair。")
        catalog = str(value.get("catalog", "")).strip()
        if kind == "icon" and not catalog:
            raise AccountAssetValidationError(f"{label}.catalog 对 icon 字段不能为空。")
        threshold = float(value.get("threshold", 0.82))
        if not 0 <= threshold <= 1:
            raise AccountAssetValidationError(f"{label}.threshold 必须在 0..1。")
        return cls(kind, _rect(value.get("rect"), f"{label}.rect"), catalog, threshold)


@dataclass(frozen=True)
class AssetStage:
    id: str
    label: str
    kind: str
    instructions: str
    screen_template: str
    screen_threshold: float
    pages: int
    grid: Rect
    columns: int
    rows: int
    fields: dict[str, AssetFieldSpec]
    expected_fields: tuple[str, ...]
    identity_field: str | None
    swipe_start: Point
    swipe_end: Point
    swipe_duration_ms: int
    min_presence_variance: float

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> AssetStage:
        _only(
            value,
            {
                "id",
                "label",
                "kind",
                "instructions",
                "screen_template",
                "screen_threshold",
                "pages",
                "grid",
                "columns",
                "rows",
                "fields",
                "expected_fields",
                "identity_field",
                "swipe_start",
                "swipe_end",
                "swipe_duration_ms",
                "min_presence_variance",
            },
            label,
        )
        stage_id = str(value.get("id", "")).strip()
        stage_label = str(value.get("label", "")).strip()
        kind = str(value.get("kind", ""))
        screen_template = str(value.get("screen_template", "")).strip()
        if not stage_id or not stage_label or not screen_template:
            raise AccountAssetValidationError(
                f"{label} 必须提供非空 id、label 和 screen_template。"
            )
        for protected in (stage_id, screen_template):
            forbid_auto_formation(protected, context=f"账号资产阶段 {stage_id}")
        if kind not in _ASSET_KINDS:
            raise AccountAssetValidationError(f"{label}.kind 无效：{kind!r}。")
        pages = int(value.get("pages", 1))
        columns = int(value.get("columns", 1))
        rows = int(value.get("rows", 1))
        if pages < 1 or columns < 1 or rows < 1:
            raise AccountAssetValidationError(f"{label} 的 pages/columns/rows 必须至少为 1。")
        raw_fields = value.get("fields")
        if not isinstance(raw_fields, dict) or not raw_fields:
            raise AccountAssetValidationError(f"{label}.fields 必须是非空映射。")
        fields = {
            str(name): AssetFieldSpec.from_dict(dict(spec), f"{label}.fields.{name}")
            for name, spec in raw_fields.items()
            if isinstance(spec, dict)
        }
        if len(fields) != len(raw_fields):
            raise AccountAssetValidationError(f"{label}.fields 的每项都必须是映射。")
        expected_raw = value.get("expected_fields", list(fields))
        if not isinstance(expected_raw, list) or any(
            not isinstance(item, str) for item in expected_raw
        ):
            raise AccountAssetValidationError(f"{label}.expected_fields 必须是字符串数组。")
        expected = tuple(dict.fromkeys(expected_raw))
        missing = sorted(set(expected) - set(fields))
        if missing:
            raise AccountAssetValidationError(
                f"{label}.expected_fields 引用了未知字段：{', '.join(missing)}。"
            )
        identity_value = value.get("identity_field", "identity")
        identity_field = None if identity_value is None else str(identity_value)
        if identity_field is not None and identity_field not in fields:
            raise AccountAssetValidationError(f"{label}.identity_field 未在 fields 中定义。")
        screen_threshold = float(value.get("screen_threshold", 0.86))
        if not 0 <= screen_threshold <= 1:
            raise AccountAssetValidationError(f"{label}.screen_threshold 必须在 0..1。")
        duration = int(value.get("swipe_duration_ms", 550))
        if not 100 <= duration <= 3000:
            raise AccountAssetValidationError(f"{label}.swipe_duration_ms 必须在 100..3000。")
        return cls(
            id=stage_id,
            label=stage_label,
            kind=kind,
            instructions=str(value.get("instructions", "")),
            screen_template=screen_template,
            screen_threshold=screen_threshold,
            pages=pages,
            grid=_rect(value.get("grid"), f"{label}.grid"),
            columns=columns,
            rows=rows,
            fields=fields,
            expected_fields=expected,
            identity_field=identity_field,
            swipe_start=_point(value.get("swipe_start", [0.5, 0.82]), f"{label}.swipe_start"),
            swipe_end=_point(value.get("swipe_end", [0.5, 0.28]), f"{label}.swipe_end"),
            swipe_duration_ms=duration,
            min_presence_variance=float(value.get("min_presence_variance", 6.0)),
        )


@dataclass(frozen=True)
class AccountAssetProfile:
    resolution: tuple[int, int]
    stages: dict[str, AssetStage]

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str = "account_assets") -> AccountAssetProfile:
        _only(value, {"schema_version", "resolution", "stages"}, label)
        if int(value.get("schema_version", 0)) != 1:
            raise AccountAssetValidationError(f"{label}.schema_version 仅支持 1。")
        resolution = value.get("resolution")
        if not isinstance(resolution, list) or len(resolution) != 2:
            raise AccountAssetValidationError(f"{label}.resolution 必须是 [宽, 高]。")
        width, height = (int(item) for item in resolution)
        if width < 1 or height < 1:
            raise AccountAssetValidationError(f"{label}.resolution 无效。")
        raw_stages = value.get("stages")
        if not isinstance(raw_stages, list) or not raw_stages:
            raise AccountAssetValidationError(f"{label}.stages 必须是非空数组。")
        stage_items = [
            AssetStage.from_dict(dict(item), f"{label}.stages[{index}]")
            for index, item in enumerate(raw_stages, 1)
            if isinstance(item, dict)
        ]
        if len(stage_items) != len(raw_stages):
            raise AccountAssetValidationError(f"{label}.stages 的每项都必须是映射。")
        stages = {stage.id: stage for stage in stage_items}
        if len(stages) != len(stage_items):
            raise AccountAssetValidationError(f"{label}.stages id 重复。")
        return cls((width, height), stages)

    @classmethod
    def from_yaml(cls, path: Path) -> AccountAssetProfile:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise AccountAssetValidationError(f"{path} 必须是 YAML 映射。")
        return cls.from_dict(raw, str(path))


@dataclass(frozen=True)
class AccountAssetHit:
    page: int
    row: int
    column: int
    cell_fingerprint: str
    values: dict[str, str | int | None]
    confidences: dict[str, float]
    fingerprints: dict[str, str]


@dataclass(frozen=True)
class AssetStageResult:
    created_at: str
    stage_id: str
    label: str
    kind: str
    pages_scanned: int
    expected_fields: tuple[str, ...]
    identity_field: str | None
    hits: tuple[AccountAssetHit, ...]


@dataclass(frozen=True)
class AccountAssetsSnapshot:
    schema_version: int
    serial: str
    width: int
    height: int
    scans: tuple[AssetStageResult, ...]

    @classmethod
    def empty(cls, serial: str, width: int, height: int) -> AccountAssetsSnapshot:
        return cls(1, serial, width, height, ())

    def append(self, result: AssetStageResult) -> AccountAssetsSnapshot:
        return AccountAssetsSnapshot(
            1, self.serial, self.width, self.height, self.scans + (result,)
        )

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> AccountAssetsSnapshot:
        raw = json.loads(path.read_text(encoding="utf-8"))
        scans = tuple(
            AssetStageResult(
                created_at=item["created_at"],
                stage_id=item["stage_id"],
                label=item["label"],
                kind=item["kind"],
                pages_scanned=int(item["pages_scanned"]),
                expected_fields=tuple(item["expected_fields"]),
                identity_field=item.get("identity_field"),
                hits=tuple(
                    AccountAssetHit(
                        page=int(hit["page"]),
                        row=int(hit["row"]),
                        column=int(hit["column"]),
                        cell_fingerprint=hit["cell_fingerprint"],
                        values=dict(hit["values"]),
                        confidences={
                            key: float(value) for key, value in hit["confidences"].items()
                        },
                        fingerprints=dict(hit["fingerprints"]),
                    )
                    for hit in item["hits"]
                ),
            )
            for item in raw.get("scans", [])
        )
        return cls(
            schema_version=int(raw["schema_version"]),
            serial=raw["serial"],
            width=int(raw["width"]),
            height=int(raw["height"]),
            scans=scans,
        )


@dataclass(frozen=True)
class AccountAssetAnalysis:
    recognized_by_kind: dict[str, int]
    unknown_identities: int
    unreadable_fields: int
    complete_records: int
    total_records: int
    planning_records: int
    planning_unknown_identities: int
    planning_unreadable_fields: int
    issues: tuple[str, ...]

    @property
    def ready_for_planning(self) -> bool:
        return (
            self.planning_records > 0
            and not self.planning_unknown_identities
            and not self.planning_unreadable_fields
        )

    def format(self) -> str:
        counts = (
            "、".join(f"{kind} {count}" for kind, count in sorted(self.recognized_by_kind.items()))
            or "无"
        )
        lines = [
            f"账号资产分析：{counts}；完整记录 {self.complete_records}/{self.total_records}。",
            f"未知身份 {self.unknown_identities}；未读字段 {self.unreadable_fields}。",
            "可直接用于规划。"
            if self.ready_for_planning
            else "仍需校准或人工确认，不能据此猜测练度。",
        ]
        optional_unknown = self.unknown_identities - self.planning_unknown_identities
        optional_unreadable = self.unreadable_fields - self.planning_unreadable_fields
        if optional_unknown or optional_unreadable:
            lines.append(
                "指令纹章可选数据："
                f"未知身份 {optional_unknown}；未读字段 {optional_unreadable}；"
                "不影响伤害规划。"
            )
        lines.extend(f"- {issue}" for issue in self.issues)
        return "\n".join(lines)


class AccountAssetAnalyzer:
    def analyze(self, snapshot: AccountAssetsSnapshot) -> AccountAssetAnalysis:
        recognized: dict[str, set[str]] = {}
        unknown_identities = 0
        unreadable = 0
        complete = 0
        total = 0
        planning_records = 0
        planning_unknown = 0
        planning_unreadable = 0
        issues: list[str] = []
        for scan in snapshot.scans:
            for hit in scan.hits:
                total += 1
                blocks_planning = scan.kind not in _OPTIONAL_PLANNING_KINDS
                if blocks_planning:
                    planning_records += 1
                identity = (
                    hit.values.get(scan.identity_field) if scan.identity_field is not None else None
                )
                if scan.identity_field is not None:
                    if isinstance(identity, str) and identity:
                        recognized.setdefault(scan.kind, set()).add(identity)
                    else:
                        unknown_identities += 1
                        if blocks_planning:
                            planning_unknown += 1
                missing = [field for field in scan.expected_fields if hit.values.get(field) is None]
                unreadable += len(missing)
                if blocks_planning:
                    planning_unreadable += len(missing)
                if not missing:
                    complete += 1
                else:
                    issues.append(
                        f"{scan.label} p{hit.page} r{hit.row + 1} c{hit.column + 1}："
                        f"{', '.join(missing)} 待确认"
                    )
        return AccountAssetAnalysis(
            recognized_by_kind={key: len(value) for key, value in recognized.items()},
            unknown_identities=unknown_identities,
            unreadable_fields=unreadable,
            complete_records=complete,
            total_records=total,
            planning_records=planning_records,
            planning_unknown_identities=planning_unknown,
            planning_unreadable_fields=planning_unreadable,
            issues=tuple(issues[:50]),
        )


class AccountAssetScanner:
    """Capture account assets through screenshots, scrolling and calibrated local templates.

    The scanner never navigates into formation controls and never guesses a low-confidence value.
    Each stage starts only after a stage-specific screen anchor is recognized.
    """

    def __init__(
        self,
        template_dir: Path,
        digit_catalog_dir: Path,
        project_root: Path,
        review_dir: Path,
    ) -> None:
        self.vision = Vision(template_dir)
        self.digit_reader = DigitReader(digit_catalog_dir)
        self.level_reader = CardLevelReader()
        self.project_root = project_root
        self.review_dir = review_dir
        self._catalogs: dict[str, dict[str, np.ndarray]] = {}
        self._match_matrices: dict[int, tuple[tuple[str, ...], np.ndarray]] = {}

    @staticmethod
    def _fingerprint(image: np.ndarray) -> str:
        resized = cv2.resize(image, (16, 16), interpolation=cv2.INTER_AREA)
        return hashlib.sha256(resized.tobytes()).hexdigest()[:16]

    def _catalog(self, value: str) -> dict[str, np.ndarray]:
        if value in self._catalogs:
            return self._catalogs[value]
        path = Path(value)
        if not path.is_absolute():
            path = self.project_root / path
        catalog: dict[str, np.ndarray] = {}
        if path.exists():
            for image_path in path.glob("*.png"):
                try:
                    image = cv2.imdecode(np.fromfile(image_path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                except OSError:
                    image = None
                if image is not None:
                    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
                    catalog[image_path.stem] = cv2.resize(
                        gray, (96, 96), interpolation=cv2.INTER_AREA
                    )
        self._catalogs[value] = catalog
        return catalog

    def _craft_essence_catalog(
        self, catalog_value: str, stage: AssetStage
    ) -> dict[str, np.ndarray]:
        """Merge Mooncell references with images confirmed on this local account."""
        catalog = dict(self._catalog(catalog_value))
        manifest_path = self.review_dir / stage.id / "confirmed.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            manifest = {}
        for item in manifest.get("samples", []):
            if not isinstance(item, dict):
                continue
            name, sample = item.get("name"), item.get("sample")
            if not isinstance(name, str) or not isinstance(sample, str):
                continue
            image = cv2.imdecode(
                np.fromfile(self.review_dir / stage.id / sample, dtype=np.uint8),
                cv2.IMREAD_GRAYSCALE,
            )
            if image is not None:
                catalog[name] = cv2.resize(image, (96, 96), interpolation=cv2.INTER_AREA)
        return catalog

    def _match(
        self, image: np.ndarray, catalog: dict[str, np.ndarray], threshold: float
    ) -> tuple[str | None, float]:
        if not catalog:
            return None, 0.0
        gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        normalized = cv2.resize(gray, (96, 96), interpolation=cv2.INTER_AREA)
        vector = normalized.astype(np.float32).reshape(-1)
        vector -= vector.mean()
        vector_norm = float(np.linalg.norm(vector))
        if vector_norm <= 1e-6:
            return None, 0.0
        vector /= vector_norm
        cache_key = id(catalog)
        matrix_data = self._match_matrices.get(cache_key)
        if matrix_data is None:
            names = tuple(catalog)
            matrix = np.stack(
                [
                    cv2.resize(template, (96, 96), interpolation=cv2.INTER_AREA)
                    .astype(np.float32)
                    .reshape(-1)
                    for template in catalog.values()
                ]
            )
            matrix -= matrix.mean(axis=1, keepdims=True)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            matrix /= np.maximum(norms, 1e-6)
            matrix_data = names, matrix
            self._match_matrices[cache_key] = matrix_data
        names, matrix = matrix_data
        scores = matrix @ vector
        best_index = int(np.argmax(scores))
        best_name, best_score = names[best_index], float(scores[best_index])
        return (best_name, best_score) if best_score >= threshold else (None, best_score)

    def preflight(self, profile: AccountAssetProfile, stage_id: str) -> AssetStage:
        try:
            stage = profile.stages[stage_id]
        except KeyError as error:
            raise AccountAssetValidationError(f"未知账号资产阶段：{stage_id}。") from error
        if self.vision.templates.get(stage.screen_template) is None:
            raise AccountAssetValidationError(
                f"缺少页面锚点模板 {stage.screen_template}；先从实机页面采集后才能扫描。"
            )
        return stage

    @staticmethod
    def _is_complete_craft_essence_cell(cell: np.ndarray) -> bool:
        """Reject clipped rows and empty slots before reading a CE card."""
        if cell.shape[0] < 110 or cell.shape[1] < 85:
            return False
        gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY)
        lower = gray[round(cell.shape[0] * 0.82) :, :]
        return float(gray.std()) >= 14 and float((lower > 120).mean()) >= 0.18

    def scan_visible(
        self, screen: np.ndarray, stage: AssetStage, *, page: int = 1
    ) -> tuple[AccountAssetHit, ...]:
        screen_height, screen_width = screen.shape[:2]
        grid_x, grid_y, grid_width, grid_height = stage.grid.pixels(screen_width, screen_height)
        cell_width = grid_width // stage.columns
        cell_height = grid_height // stage.rows
        field_catalogs: dict[str, dict[str, np.ndarray]] = {}
        for field_name, field in stage.fields.items():
            if field.kind != "icon":
                continue
            field_catalogs[field_name] = (
                self._craft_essence_catalog(field.catalog, stage)
                if stage.kind == "craft_essence" and field_name == stage.identity_field
                else self._catalog(field.catalog)
            )
        hits: list[AccountAssetHit] = []
        for row in range(stage.rows):
            for column in range(stage.columns):
                cell = screen[
                    grid_y + row * cell_height : grid_y + (row + 1) * cell_height,
                    grid_x + column * cell_width : grid_x + (column + 1) * cell_width,
                ]
                if stage.kind == "craft_essence" and not self._is_complete_craft_essence_cell(cell):
                    continue
                if cell.size == 0 or float(cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY).std()) < (
                    stage.min_presence_variance
                ):
                    continue
                cell_fingerprint = self._fingerprint(cell)
                values: dict[str, str | int | None] = {}
                confidences: dict[str, float] = {}
                fingerprints: dict[str, str] = {}
                for field_name, field in stage.fields.items():
                    x, y, width, height = field.rect.pixels(cell.shape[1], cell.shape[0])
                    crop = cell[y : y + height, x : x + width]
                    fingerprint = self._fingerprint(crop)
                    fingerprints[field_name] = fingerprint
                    if field.kind == "number":
                        value, confidence = self.digit_reader.read(crop)
                    elif field.kind == "level_pair":
                        current, maximum, confidence = self.level_reader.read(crop)
                        value = f"{current}/{maximum}" if current is not None and maximum is not None else None
                    else:
                        value, confidence = self._match(
                            crop, field_catalogs[field_name], field.threshold
                        )
                    values[field_name] = value
                    confidences[field_name] = max(0.0, confidence)
                    requires_review = value is None or (
                        stage.kind == "craft_essence"
                        and field_name == stage.identity_field
                        and confidence < 0.96
                    )
                    if requires_review:
                        directory = self.review_dir / stage.id / field_name
                        directory.mkdir(parents=True, exist_ok=True)
                        cv2.imwrite(str(directory / f"{fingerprint}.png"), crop)
                hits.append(
                    AccountAssetHit(
                        page=page,
                        row=row,
                        column=column,
                        cell_fingerprint=cell_fingerprint,
                        values=values,
                        confidences=confidences,
                        fingerprints=fingerprints,
                    )
                )
        return tuple(hits)

    @staticmethod
    def _page_key(screen: np.ndarray) -> bytes:
        gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        reduced = cv2.resize(gray, (32, 18), interpolation=cv2.INTER_AREA)
        return (reduced > int(reduced.mean())).astype(np.uint8).tobytes()

    def scan_stage(
        self,
        adb: ADBClient,
        profile: AccountAssetProfile,
        stage_id: str,
        *,
        pages: int | None = None,
        stop_event: threading.Event | None = None,
        progress=None,
    ) -> tuple[AssetStageResult, str, tuple[int, int]]:
        stage = self.preflight(profile, stage_id)
        requested_pages = stage.pages if pages is None else pages
        if requested_pages < 1:
            raise AccountAssetValidationError("扫描页数必须至少为 1。")
        serial = adb.ensure_ready()
        seen: set[bytes] = set()
        seen_cells: set[str] = set()
        hits: list[AccountAssetHit] = []
        dimensions = (0, 0)
        completed = 0
        for page in range(1, requested_pages + 1):
            if stop_event and stop_event.is_set():
                raise RuntimeError("用户已停止账号资产扫描。")
            screen = adb.screenshot()
            dimensions = (screen.shape[1], screen.shape[0])
            if dimensions != profile.resolution:
                raise AccountAssetValidationError(
                    f"分辨率必须是 {profile.resolution[0]}×{profile.resolution[1]}，"
                    f"当前是 {dimensions[0]}×{dimensions[1]}。"
                )
            if self.vision.find(screen, stage.screen_template, stage.screen_threshold) is None:
                raise AccountAssetValidationError(
                    f"当前画面不是“{stage.label}”，未命中 {stage.screen_template}。"
                )
            page_key = self._page_key(screen)
            if page_key in seen:
                break
            seen.add(page_key)
            for hit in self.scan_visible(screen, stage, page=page):
                if hit.cell_fingerprint not in seen_cells:
                    seen_cells.add(hit.cell_fingerprint)
                    hits.append(hit)
            completed += 1
            if progress:
                progress(completed, requested_pages, len(hits))
            if page == requested_pages:
                break
            start = stage.swipe_start.pixels(*dimensions)
            end = stage.swipe_end.pixels(*dimensions)
            adb.swipe(start, end, stage.swipe_duration_ms)
            time.sleep(0.7)
        return (
            AssetStageResult(
                created_at=datetime.now(UTC).isoformat(),
                stage_id=stage.id,
                label=stage.label,
                kind=stage.kind,
                pages_scanned=completed,
                expected_fields=stage.expected_fields,
                identity_field=stage.identity_field,
                hits=tuple(hits),
            ),
            serial,
            dimensions,
        )

    def scan_and_save(
        self,
        adb: ADBClient,
        profile: AccountAssetProfile,
        stage_id: str,
        output: Path,
        *,
        pages: int | None = None,
        stop_event: threading.Event | None = None,
        progress=None,
    ) -> tuple[AccountAssetsSnapshot, Path]:
        result, serial, dimensions = self.scan_stage(
            adb, profile, stage_id, pages=pages, stop_event=stop_event, progress=progress
        )
        if output.exists():
            snapshot = AccountAssetsSnapshot.load(output)
            if snapshot.serial != serial or (snapshot.width, snapshot.height) != dimensions:
                raise AccountAssetValidationError(
                    "现有账号资产快照来自其他设备或分辨率；请另存新文件，不能混合。"
                )
        else:
            snapshot = AccountAssetsSnapshot.empty(serial, *dimensions)
        snapshot = snapshot.append(result)
        return snapshot, snapshot.save(output)
