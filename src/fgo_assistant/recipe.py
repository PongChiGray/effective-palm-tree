from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .layout import BattleLayout
from .types import CardColor, CardRequest, Quest, Servant


@dataclass(frozen=True)
class Recipe:
    path: Path
    name: str
    quest: Quest
    templates: dict[str, str]
    entry_steps: tuple[dict[str, Any], ...]
    turns: tuple[dict[str, Any], ...]
    completion: dict[str, Any]
    layout: BattleLayout

    def template(self, key: str) -> str:
        return self.templates.get(key, key)


def load_recipe(path: Path) -> Recipe:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("策略文件必须是 YAML 映射。")
    return Recipe(
        path=path,
        name=raw["name"],
        quest=Quest.from_dict(raw["quest"]),
        templates=dict(raw.get("templates", {})),
        entry_steps=tuple(raw.get("entry_steps", [])),
        turns=tuple(raw.get("turns", [])),
        completion=dict(raw.get("completion", {})),
        layout=BattleLayout.from_dict(raw.get("layout")),
    )


def load_roster(path: Path) -> list[Servant]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("servants"), list):
        raise ValueError("账号配置必须包含 servants 数组。")
    return [Servant.from_dict(servant) for servant in raw["servants"]]


def card_request(raw: dict[str, Any]) -> CardRequest:
    preferred = tuple(CardColor(value) for value in raw.get("preferred", []))
    return CardRequest(mode=str(raw.get("mode", "buster")), preferred=preferred, count=int(raw.get("count", 3)))
