from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from .mechanics import BattleSnapshot, MechanicsValidationError
from .vision import Vision


@dataclass(frozen=True)
class ObservationSignal:
    id: str
    template: str
    fact: str
    value: Any
    mode: str = "set_add"
    threshold: float = 0.86

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> ObservationSignal:
        allowed = {"id", "template", "fact", "value", "mode", "threshold"}
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise MechanicsValidationError(f"{label} 包含未知字段：{', '.join(unknown)}。")
        mode = str(value.get("mode", "set_add"))
        if mode not in {"set", "set_add"}:
            raise MechanicsValidationError(f"{label}.mode 只能是 set 或 set_add。")
        threshold = float(value.get("threshold", 0.86))
        if not 0.1 <= threshold <= 1:
            raise MechanicsValidationError(f"{label}.threshold 必须在 0.1..1。")
        signal_id = str(value.get("id", "")).strip()
        template = str(value.get("template", "")).strip()
        fact = str(value.get("fact", "")).strip()
        if not signal_id or not template or not fact:
            raise MechanicsValidationError(f"{label} 的 id/template/fact 不能为空。")
        return cls(signal_id, template, fact, value.get("value", True), mode, threshold)


@dataclass(frozen=True)
class ObservationProfile:
    signals: tuple[ObservationSignal, ...]

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str = "observations") -> ObservationProfile:
        allowed = {"schema_version", "signals"}
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise MechanicsValidationError(f"{label} 包含未知字段：{', '.join(unknown)}。")
        if int(value.get("schema_version", 0)) != 1:
            raise MechanicsValidationError(f"{label}.schema_version 仅支持 1。")
        raw_signals = value.get("signals", [])
        if not isinstance(raw_signals, list):
            raise MechanicsValidationError(f"{label}.signals 必须是数组。")
        signals = tuple(
            ObservationSignal.from_dict(dict(item), f"{label}.signals[{index}]")
            for index, item in enumerate(raw_signals, 1)
            if isinstance(item, dict)
        )
        if len(signals) != len(raw_signals):
            raise MechanicsValidationError(f"{label}.signals 的每一项都必须是映射。")
        ids = [signal.id for signal in signals]
        if len(ids) != len(set(ids)):
            raise MechanicsValidationError(f"{label}.signals id 重复。")
        return cls(signals)

    @classmethod
    def from_yaml(cls, path: Path) -> ObservationProfile:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise MechanicsValidationError(f"{path} 必须是 YAML 映射。")
        return cls.from_dict(raw, str(path))


@dataclass(frozen=True)
class ObservedSignal:
    id: str
    fact: str
    value: Any
    score: float


@dataclass(frozen=True)
class ObservationResult:
    snapshot: BattleSnapshot
    signals: tuple[ObservedSignal, ...]


class MechanicsObserver:
    """Convert explicitly calibrated screen templates into semantic battle facts."""

    def __init__(self, vision: Vision, profile: ObservationProfile) -> None:
        self.vision = vision
        self.profile = profile

    def preflight(self) -> None:
        missing = [
            signal.template
            for signal in self.profile.signals
            if self.vision.templates.get(signal.template) is None
        ]
        if missing:
            raise MechanicsValidationError(
                "机制观察配置引用了不存在的模板：" + "、".join(sorted(set(missing)))
            )

    def observe(self, screen: np.ndarray, snapshot: BattleSnapshot) -> ObservationResult:
        additions: dict[str, Any] = {}
        set_additions: dict[str, list[Any]] = {}
        observed: list[ObservedSignal] = []
        for signal in self.profile.signals:
            match = self.vision.find(screen, signal.template, signal.threshold)
            if match is None:
                continue
            observed.append(ObservedSignal(signal.id, signal.fact, signal.value, match.score))
            if signal.mode == "set_add":
                current = set_additions.setdefault(signal.fact, [])
                if not isinstance(current, list):
                    raise MechanicsValidationError(
                        f"观察事实 {signal.fact} 同时使用 set 与 set_add。"
                    )
                if signal.value not in current:
                    current.append(signal.value)
            else:
                if signal.fact in additions and additions[signal.fact] != signal.value:
                    raise MechanicsValidationError(f"观察事实 {signal.fact} 同时得到冲突值。")
                additions[signal.fact] = signal.value
        updated = snapshot.with_facts(additions).with_added_fact_values(set_additions)
        return ObservationResult(updated, tuple(observed))
