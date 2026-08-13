from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

import yaml

from .mooncell import MooncellClient


@dataclass(frozen=True)
class MaterialAmount:
    name: str
    count: int

    def __post_init__(self) -> None:
        if not self.name.strip() or self.count < 0:
            raise ValueError("素材名称不能为空，数量不能小于 0。")


@dataclass(frozen=True)
class LevelTarget:
    current: int
    target: int

    def __post_init__(self) -> None:
        if self.current < 0 or self.target < self.current:
            raise ValueError("养成等级必须满足 0 <= 当前等级 <= 目标等级。")


@dataclass(frozen=True)
class CultivationGoal:
    """A reviewable target.  Every range may be set independently."""

    servant: str
    servant_page: str
    ascension: LevelTarget = LevelTarget(0, 0)
    skills: tuple[LevelTarget, ...] = ()
    append_skills: tuple[LevelTarget, ...] = ()
    extra_materials: tuple[MaterialAmount, ...] = ()


@dataclass(frozen=True)
class FarmingSource:
    material: str
    stage: str
    ap_cost: int
    expected_yield: float
    average_ap_per_item: float | None
    source_url: str

    def __post_init__(self) -> None:
        if self.ap_cost <= 0 or self.expected_yield <= 0:
            raise ValueError("刷本来源必须有正数 AP 和期望掉落。")

    @property
    def effective_ap(self) -> float:
        return self.average_ap_per_item or self.ap_cost / self.expected_yield


@dataclass(frozen=True)
class FarmingTask:
    material: str
    required: int
    owned: int | None
    deficit: int | None
    status: str
    source: FarmingSource | None = None
    expected_runs: int | None = None
    expected_ap: int | None = None


@dataclass(frozen=True)
class CultivationReviewIssue:
    kind: str
    key: str
    label: str
    reason: str
    source_url: str = ""


@dataclass(frozen=True)
class CultivationPlan:
    goals: tuple[CultivationGoal, ...]
    requirements: tuple[MaterialAmount, ...]
    tasks: tuple[FarmingTask, ...]
    source_notes: tuple[str, ...] = ()
    review_issues: tuple[CultivationReviewIssue, ...] = ()

    @property
    def total_expected_ap(self) -> int:
        return sum(task.expected_ap or 0 for task in self.tasks)

    def format(self) -> str:
        lines = ["养成计划（期望值；实际掉落有波动）"]
        for task in self.tasks:
            owned = "待确认" if task.owned is None else str(task.owned)
            if task.status != "ready":
                lines.append(f"- {task.material}：需 {task.required}，库存 {owned}；{task.status}")
                continue
            assert task.source is not None and task.deficit is not None
            lines.append(
                f"- {task.material}：缺 {task.deficit}；刷「{task.source.stage}」约 {task.expected_runs} 次，"
                f"约 {task.expected_ap} AP（期望掉落 {task.source.expected_yield:.2%}/次）。"
            )
            lines.append(f"  资料：{task.source.source_url}")
        lines.append(f"可计算条目的预计体力合计：{self.total_expected_ap} AP。")
        lines.extend(f"提示：{note}" for note in self.source_notes)
        lines.extend(f"待人工确认：{issue.label} — {issue.reason}" for issue in self.review_issues)
        return "\n".join(lines)


class _TableTextParser(HTMLParser):
    """Extract simple MediaWiki table cell text without an HTML dependency."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._table_depth = 0
        self._rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            if self._table_depth == 0:
                self._rows = []
            self._table_depth += 1
        elif self._table_depth and tag == "tr" and self._table_depth == 1:
            self._row = []
        elif (
            self._table_depth
            and tag in {"td", "th"}
            and self._table_depth == 1
            and self._row is not None
        ):
            self._cell = []
        elif self._table_depth and tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._row.append("".join(self._cell))
            self._cell = None
        elif tag == "tr" and self._table_depth == 1 and self._row is not None:
            self._rows.append(self._row)
            self._row = None
        elif tag == "table" and self._table_depth:
            self._table_depth -= 1
            if self._table_depth == 0:
                self.tables.append(self._rows)
                self._rows = []


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _parse_number(value: str) -> float | None:
    match = re.search(r"\d+(?:\.\d+)?", value.replace(",", ""))
    return float(match.group()) if match else None


def _column(headers: list[str], label: str) -> int | None:
    return next((index for index, value in enumerate(headers) if label in value), None)


class MooncellRequirementReader:
    """Read the material templates from a servant's current Mooncell page."""

    _MATERIAL = re.compile(r"\{\{材料消耗\|([^|{}]+)\|(\d+)")
    _LEVEL_LINE = re.compile(r"(?m)^\|(\d+)->(\d+)=(.*?)(?=\n\||\Z)", re.DOTALL)

    def __init__(self, mooncell: MooncellClient | None = None) -> None:
        self.mooncell = mooncell or MooncellClient()

    @staticmethod
    def _section(text: str, title: str) -> str:
        match = re.search(rf"===\s*{re.escape(title)}[^=]*===\s*(.*?)(?=\n===|\Z)", text, re.DOTALL)
        return match.group(1) if match else ""

    @classmethod
    def _stage_costs(
        cls, text: str, title: str
    ) -> dict[tuple[int, int], tuple[MaterialAmount, ...]]:
        section = cls._section(text, title)
        result: dict[tuple[int, int], tuple[MaterialAmount, ...]] = {}
        for match in cls._LEVEL_LINE.finditer(section):
            materials = tuple(
                MaterialAmount(name.strip(), int(count))
                for name, count in cls._MATERIAL.findall(match.group(3))
            )
            result[(int(match.group(1)), int(match.group(2)))] = materials
        return result

    @staticmethod
    def _sum_range(
        costs: dict[tuple[int, int], tuple[MaterialAmount, ...]], target: LevelTarget
    ) -> Counter[str]:
        required: Counter[str] = Counter()
        for level in range(target.current, target.target):
            stage = costs.get((level, level + 1))
            if stage is None:
                raise ValueError(f"Mooncell 页面没有 {level}->{level + 1} 的素材数据。")
            required.update({item.name: item.count for item in stage})
        return required

    def requirements_for(self, goal: CultivationGoal) -> tuple[MaterialAmount, ...]:
        text = self.mooncell.wikitext(goal.servant_page)
        required: Counter[str] = Counter()
        if goal.ascension.target > goal.ascension.current:
            required.update(self._sum_range(self._stage_costs(text, "灵基再临"), goal.ascension))
        primary_skills = self._stage_costs(text, "技能强化")
        for target in goal.skills:
            required.update(self._sum_range(primary_skills, target))
        append_skills = self._stage_costs(text, "追加技能强化")
        for target in goal.append_skills:
            required.update(self._sum_range(append_skills, target))
        required.update({item.name: item.count for item in goal.extra_materials})
        return tuple(MaterialAmount(name, count) for name, count in sorted(required.items()))


class MooncellFarmingReader:
    """Extract Mooncell's rendered '主要掉落关卡' efficiency table."""

    def __init__(self, mooncell: MooncellClient | None = None) -> None:
        self.mooncell = mooncell or MooncellClient()

    def sources_for(self, material: str) -> tuple[FarmingSource, ...]:
        parser = _TableTextParser()
        parser.feed(self.mooncell.rendered_html(material))
        source_url = self.mooncell.page_url(material)
        sources: list[FarmingSource] = []
        for table in parser.tables:
            flattened = " ".join(_clean_text(cell) for row in table for cell in row)
            if "关卡效率一览" not in flattened:
                continue
            header_index = next(
                (
                    index
                    for index, row in enumerate(table)
                    if any("消耗" in cell for cell in row) and any("关卡" in cell for cell in row)
                ),
                None,
            )
            if header_index is None:
                continue
            headers = [_clean_text(cell) for cell in table[header_index]]
            ap_index = _column(headers, "消耗")
            stage_index = _column(headers, "关卡")
            average_index = _column(headers, "每个所需AP均值")
            drop_index = _column(headers, "每场掉落率均值")
            if None in (ap_index, stage_index, average_index, drop_index):
                continue
            assert ap_index is not None and stage_index is not None
            assert average_index is not None and drop_index is not None
            for row in table[header_index + 1 :]:
                if len(row) <= max(ap_index, stage_index, average_index, drop_index):
                    continue
                ap_match = re.search(r"(\d+)\s*AP", row[ap_index])
                drop_match = re.search(r"(\d+(?:\.\d+)?)\s*%", row[drop_index])
                if not ap_match or not drop_match:
                    continue
                ap_cost = int(ap_match.group(1))
                expected_yield = float(drop_match.group(1)) / 100
                average_ap = _parse_number(row[average_index])
                stage = _clean_text(row[stage_index])
                if stage:
                    sources.append(
                        FarmingSource(
                            material, stage, ap_cost, expected_yield, average_ap, source_url
                        )
                    )
        unique: dict[tuple[str, int], FarmingSource] = {}
        for source in sources:
            key = (source.stage, source.ap_cost)
            previous = unique.get(key)
            if previous is None or source.effective_ap < previous.effective_ap:
                unique[key] = source
        return tuple(
            sorted(
                unique.values(), key=lambda source: (source.effective_ap, -source.expected_yield)
            )
        )


class CultivationPlanner:
    """Convert verified goals, a local inventory snapshot, and live sources to a farm list."""

    def __init__(
        self,
        requirement_reader: MooncellRequirementReader | None = None,
        farming_reader: MooncellFarmingReader | None = None,
    ) -> None:
        self.requirement_reader = requirement_reader or MooncellRequirementReader()
        self.farming_reader = farming_reader or MooncellFarmingReader()

    @staticmethod
    def _aggregate(
        goals: Iterable[CultivationGoal], reader: MooncellRequirementReader,
        overrides: dict[str, tuple[MaterialAmount, ...]], issues: list[CultivationReviewIssue],
    ) -> tuple[MaterialAmount, ...]:
        combined: Counter[str] = Counter()
        for goal in goals:
            try:
                amounts = overrides.get(goal.servant_page) or reader.requirements_for(goal)
            except Exception as error:  # noqa: BLE001 - turns an upstream schema change into review work
                mooncell = getattr(reader, "mooncell", None)
                page_url = getattr(mooncell, "page_url", lambda _name: "")
                issues.append(
                    CultivationReviewIssue(
                        "requirements", goal.servant_page, goal.servant,
                        f"Mooncell 养成素材未解析：{error}", page_url(goal.servant_page),
                    )
                )
                continue
            combined.update({item.name: item.count for item in amounts})
        return tuple(MaterialAmount(name, count) for name, count in sorted(combined.items()))

    def build(
        self,
        goals: Sequence[CultivationGoal],
        stock: dict[str, int | None],
        *,
        inventory_confirmed_complete: bool = False,
        requirement_overrides: dict[str, tuple[MaterialAmount, ...]] | None = None,
        source_overrides: dict[str, FarmingSource] | None = None,
    ) -> CultivationPlan:
        goal_tuple = tuple(goals)
        if not goal_tuple:
            raise ValueError("至少需要一个养成目标。")
        issues: list[CultivationReviewIssue] = []
        requirements = self._aggregate(goal_tuple, self.requirement_reader, requirement_overrides or {}, issues)
        tasks: list[FarmingTask] = []
        notes: list[str] = []
        for requirement in requirements:
            if requirement.name in stock:
                owned = stock[requirement.name]
            elif inventory_confirmed_complete:
                owned = 0
            else:
                owned = None
            if owned is None:
                tasks.append(
                    FarmingTask(
                        requirement.name,
                        requirement.count,
                        None,
                        None,
                        "库存未可靠读出，请确认材料数量后再计算。",
                    )
                )
                continue
            deficit = max(0, requirement.count - owned)
            if deficit == 0:
                tasks.append(
                    FarmingTask(requirement.name, requirement.count, owned, 0, "库存充足。")
                )
                continue
            try:
                override = (source_overrides or {}).get(requirement.name)
                sources = (override,) if override is not None else self.farming_reader.sources_for(requirement.name)
            except Exception as error:  # noqa: BLE001 - one material failure must not discard the rest
                notes.append(f"{requirement.name} 的 Mooncell 刷本数据无法读取：{error}")
                mooncell = getattr(self.farming_reader, "mooncell", None)
                page_url = getattr(mooncell, "page_url", lambda _name: "")
                issues.append(CultivationReviewIssue("source", requirement.name, requirement.name, f"Mooncell 推荐关卡未解析：{error}", page_url(requirement.name)))
                sources = ()
            if not sources:
                if not any(issue.kind == "source" and issue.key == requirement.name for issue in issues):
                    mooncell = getattr(self.farming_reader, "mooncell", None)
                    page_url = getattr(mooncell, "page_url", lambda _name: "")
                    issues.append(CultivationReviewIssue("source", requirement.name, requirement.name, "Mooncell 页面没有可计算的主要掉落关卡。", page_url(requirement.name)))
                tasks.append(
                    FarmingTask(
                        requirement.name,
                        requirement.count,
                        owned,
                        deficit,
                        "未找到可计算的主要掉落关卡。",
                    )
                )
                continue
            # Readers may be local overrides as well as Mooncell; select here
            # instead of relying on their iteration order.
            source = min(
                sources, key=lambda candidate: (candidate.effective_ap, -candidate.expected_yield)
            )
            runs = math.ceil(deficit / source.expected_yield)
            tasks.append(
                FarmingTask(
                    requirement.name,
                    requirement.count,
                    owned,
                    deficit,
                    "ready",
                    source,
                    runs,
                    runs * source.ap_cost,
                )
            )
        notes.append("刷本次数基于平均掉落率；实际掉落随机，活动、商店和多素材同掉落不会自动抵扣。")
        return CultivationPlan(goal_tuple, requirements, tuple(tasks), tuple(notes), tuple(issues))


def _level_targets(value: object, field_name: str) -> tuple[LevelTarget, ...]:
    if value is None:
        return ()
    entries = value if isinstance(value, list) else [value]
    targets: list[LevelTarget] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise TypeError(f"{field_name} 必须是 current / target 对象或对象列表。")
        targets.append(LevelTarget(int(entry.get("current", 0)), int(entry.get("target", 0))))
    return tuple(targets)


def load_cultivation_goals(path: Path) -> tuple[CultivationGoal, ...]:
    """Load a private or sample YAML cultivation-target file."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    goals: list[CultivationGoal] = []
    for item in raw.get("goals", []):
        servant = str(item["servant"])
        ascension = item.get("ascension", {})
        extras = tuple(
            MaterialAmount(str(extra["name"]), int(extra["count"]))
            for extra in item.get("extra_materials", [])
        )
        goals.append(
            CultivationGoal(
                servant=servant,
                servant_page=str(item.get("servant_page", servant)),
                ascension=LevelTarget(
                    int(ascension.get("current", 0)), int(ascension.get("target", 0))
                ),
                skills=_level_targets(item.get("skills"), "skills"),
                append_skills=_level_targets(item.get("append_skills"), "append_skills"),
                extra_materials=extras,
            )
        )
    if not goals:
        raise ValueError("养成目标文件没有 goals。")
    return tuple(goals)
