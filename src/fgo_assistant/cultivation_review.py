"""Persistent human confirmations for Mooncell cultivation parsing gaps."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .cultivation import FarmingSource, MaterialAmount


@dataclass(frozen=True)
class CultivationReviewStore:
    path: Path

    def _read(self) -> dict[str, object]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _write(self, raw: dict[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")

    def requirements(self) -> dict[str, tuple[MaterialAmount, ...]]:
        raw = self._read().get("requirements", {})
        result: dict[str, tuple[MaterialAmount, ...]] = {}
        if not isinstance(raw, dict):
            return result
        for servant, values in raw.items():
            if not isinstance(values, list):
                continue
            try:
                result[str(servant)] = tuple(MaterialAmount(str(item["name"]), int(item["count"])) for item in values if isinstance(item, dict))
            except (KeyError, TypeError, ValueError):
                continue
        return result

    def sources(self) -> dict[str, FarmingSource]:
        raw = self._read().get("sources", {})
        result: dict[str, FarmingSource] = {}
        if not isinstance(raw, dict):
            return result
        for material, value in raw.items():
            try:
                if isinstance(value, dict):
                    result[str(material)] = FarmingSource(**value)
            except (TypeError, ValueError):
                continue
        return result

    def confirm_requirements(self, servant_page: str, amounts: tuple[MaterialAmount, ...]) -> None:
        raw = self._read()
        requirements = raw.setdefault("requirements", {})
        assert isinstance(requirements, dict)
        requirements[servant_page] = [asdict(item) for item in amounts]
        self._write(raw)

    def confirm_source(self, source: FarmingSource) -> None:
        raw = self._read()
        sources = raw.setdefault("sources", {})
        assert isinstance(sources, dict)
        sources[source.material] = asdict(source)
        self._write(raw)
