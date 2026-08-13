from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .layout import BattleLayout
from .safety import forbid_auto_formation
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
        raise TypeError("策略文件必须是 YAML 映射。")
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
        raise TypeError("账号配置必须包含 servants 数组。")
    return [Servant.from_dict(servant) for servant in raw["servants"]]


def card_request(raw: dict[str, Any]) -> CardRequest:
    preferred = tuple(CardColor(value) for value in raw.get("preferred", []))
    return CardRequest(
        mode=str(raw.get("mode", "buster")), preferred=preferred, count=int(raw.get("count", 3))
    )


def validate_recipe(recipe: Recipe, *, runs: int = 1) -> None:
    """Validate the complete legacy recipe before the first ADB action."""
    errors: list[str] = []
    if runs < 1:
        errors.append("执行次数必须至少为 1。")
    max_runs = int(recipe.completion.get("max_runs", 1))
    if runs > max_runs:
        errors.append(f"请求 {runs} 次，但策略 max_runs 仅允许 {max_runs} 次。")
    if runs > 1 and not bool(recipe.completion.get("repeat", False)):
        errors.append("策略 completion.repeat 未允许重复执行。")
    if runs > 1:
        for template in ("result_next", "repeat_quest"):
            if template not in recipe.templates:
                errors.append(f"重复执行缺少模板：{template}。")

    # An attack animation finishing is not evidence that a run finished.  A
    # concrete result boundary is required even for one-off recipes, otherwise
    # the runner could report success while the battle is still in progress.
    result_steps = recipe.completion.get("result_steps", [])
    if not result_steps and not recipe.templates.get("result_next"):
        errors.append("completion 必须配置 result_steps 或 result_next 作为结算完成标志。")
    elif result_steps:
        if not isinstance(result_steps, list):
            errors.append("completion.result_steps 必须是数组。")
        else:
            for index, step in enumerate(result_steps, 1):
                if not isinstance(step, dict) or not str(step.get("template", "")).strip():
                    errors.append(
                        f"completion.result_steps[{index}] 必须包含非空 template。"
                    )

    entry_actions = {"tap_template", "wait_template", "tap_point", "swipe", "wait", "skip_story"}
    for index, step in enumerate(recipe.entry_steps, 1):
        action = step.get("action")
        if action not in entry_actions:
            errors.append(f"entry_steps[{index}] 操作无效：{action!r}。")
        if action == "tap_point":
            try:
                forbid_auto_formation(
                    step.get("label", "自定义坐标"), context=f"entry_steps[{index}] 坐标标签"
                )
            except ValueError as error:
                errors.append(str(error))
            for axis in ("x", "y"):
                try:
                    value = float(step[axis])
                    if not 0 <= value <= 1:
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    errors.append(f"entry_steps[{index}].{axis} 必须在 0..1。")
        if action == "wait" and float(step.get("seconds", -1)) < 0:
            errors.append(f"entry_steps[{index}] 等待时间不能小于 0。")
        if action == "tap_template":
            template_key = str(step.get("template", ""))
            try:
                forbid_auto_formation(template_key, context=f"entry_steps[{index}] 点击模板")
                forbid_auto_formation(
                    recipe.template(template_key), context=f"entry_steps[{index}] 实际点击模板"
                )
            except ValueError as error:
                errors.append(str(error))

    battle_actions = {"skill", "master_skill", "change", "attack"}
    for turn_index, turn in enumerate(recipe.turns, 1):
        if not isinstance(turn.get("actions", []), list):
            errors.append(f"turns[{turn_index}].actions 必须是数组。")
            continue
        for action_index, action in enumerate(turn.get("actions", []), 1):
            kind = action.get("type")
            label = f"turns[{turn_index}].actions[{action_index}]"
            if kind not in battle_actions:
                errors.append(f"{label} 类型无效：{kind!r}。")
                continue
            try:
                if kind == "skill":
                    if int(action["owner"]) not in range(3) or int(action["slot"]) not in range(3):
                        errors.append(f"{label} 的 owner/slot 必须在 0..2。")
                elif kind == "master_skill" and int(action["slot"]) not in range(3):
                    errors.append(f"{label} 的 slot 必须在 0..2。")
                elif kind == "change":
                    if int(action["front"]) not in range(3) or int(action["back"]) not in range(
                        3, 6
                    ):
                        errors.append(f"{label} 换人位置无效。")
                elif kind == "attack":
                    nps = [int(value) for value in action.get("noble_phantasms", [])]
                    if len(nps) != len(set(nps)):
                        errors.append(f"{label} 宝具位置重复。")
                    if len(nps) > 3 or any(value not in range(3) for value in nps):
                        errors.append(f"{label} 宝具位置必须在 0..2。")
                    request = card_request(dict(action.get("cards", {})))
                    if request.mode not in {"buster", "arts", "quick", "mighty"}:
                        errors.append(f"{label} 卡牌模式无效：{request.mode}。")
                    if request.count not in range(4):
                        errors.append(f"{label} 卡牌数量必须在 0..3。")
            except (KeyError, TypeError, ValueError) as error:
                errors.append(f"{label} 参数无效：{error}")
    if errors:
        raise ValueError("策略预检失败：\n- " + "\n- ".join(errors))
