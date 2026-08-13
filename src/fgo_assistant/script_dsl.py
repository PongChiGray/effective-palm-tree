from __future__ import annotations

import shlex
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .safety import forbid_auto_formation
from .support_selector import SupportSearch


class ScriptValidationError(ValueError):
    def __init__(self, diagnostics: Iterable[ScriptDiagnostic]) -> None:
        self.diagnostics = tuple(diagnostics)
        super().__init__("\n".join(item.format() for item in self.diagnostics))


@dataclass(frozen=True)
class ScriptDiagnostic:
    line: int
    severity: str
    message: str

    def format(self) -> str:
        prefix = f"第 {self.line} 行" if self.line else "脚本"
        return f"{prefix} [{self.severity}] {self.message}"


@dataclass(frozen=True)
class ScriptInstruction:
    line: int
    opcode: str
    arguments: dict[str, Any]
    source: str


@dataclass(frozen=True)
class ManualScript:
    name: str
    instructions: tuple[ScriptInstruction, ...]
    labels: dict[str, int]
    default_runs: int = 1
    max_steps: int = 1000
    max_runtime_seconds: float = 1800
    allow_coordinates: bool = False


_CARD_MODES = {"buster", "arts", "quick", "mighty"}
_COLORS = {"B": "buster", "A": "arts", "Q": "quick"}


def _tokens(line: str) -> list[str]:
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    return list(lexer)


def _split_options(tokens: list[str]) -> tuple[list[str], dict[str, str]]:
    positional: list[str] = []
    options: dict[str, str] = {}
    for token in tokens:
        if "=" not in token:
            positional.append(token)
            continue
        key, value = token.split("=", 1)
        if not key or key in options:
            raise ValueError(f"重复或无效参数：{token}")
        options[key.lower()] = value
    return positional, options


def _float(value: str, name: str, minimum: float, maximum: float) -> float:
    try:
        result = float(value)
    except ValueError as error:
        raise ValueError(f"{name} 必须是数字。") from error
    if not minimum <= result <= maximum:
        raise ValueError(f"{name} 必须在 {minimum}..{maximum}。")
    return result


def _int(value: str, name: str, minimum: int, maximum: int) -> int:
    try:
        result = int(value)
    except ValueError as error:
        raise ValueError(f"{name} 必须是整数。") from error
    if not minimum <= result <= maximum:
        raise ValueError(f"{name} 必须在 {minimum}..{maximum}。")
    return result


def _only(options: dict[str, str], allowed: set[str]) -> None:
    unknown = sorted(set(options) - allowed)
    if unknown:
        raise ValueError(f"不支持的参数：{', '.join(unknown)}")


def _template_arguments(positional: list[str], options: dict[str, str]) -> dict[str, Any]:
    if len(positional) != 1:
        raise ValueError("需要且只需要一个模板名称。")
    _only(options, {"timeout", "threshold"})
    return {
        "template": positional[0],
        "timeout": _float(options.get("timeout", "10"), "timeout", 0, 300),
        "threshold": _float(options.get("threshold", "0.86"), "threshold", 0.1, 1),
    }


def _parse_skill(positional: list[str], options: dict[str, str]) -> dict[str, Any]:
    if len(positional) != 1 or "." not in positional[0]:
        raise ValueError("技能格式为 skill 从者位置.技能位置，例如 skill 1.2。")
    owner_text, slot_text = positional[0].split(".", 1)
    slot_text = {"a": "1", "b": "2", "c": "3"}.get(slot_text.lower(), slot_text)
    _only(options, {"target", "choice", "wait"})
    result: dict[str, Any] = {
        "owner": _int(owner_text, "从者位置", 1, 3),
        "slot": _int(slot_text, "技能位置", 1, 3),
        "wait": _float(options.get("wait", "0.35"), "wait", 0, 30),
    }
    if "target" in options:
        result["target"] = _int(options["target"], "技能目标", 1, 3)
    if "choice" in options:
        result["choice"] = _int(options["choice"], "技能选项", 1, 3)
    return result


def _parse_attack(positional: list[str], options: dict[str, str]) -> dict[str, Any]:
    if positional:
        raise ValueError("attack 使用 name=value 参数，不接受位置参数。")
    _only(options, {"np", "cards", "count", "preferred", "wait"})
    noble_phantasms: list[int] = []
    if options.get("np"):
        noble_phantasms = [_int(value, "宝具位置", 1, 3) for value in options["np"].split(",")]
        if len(set(noble_phantasms)) != len(noble_phantasms):
            raise ValueError("同一宝具不能重复选择。")
    mode = options.get("cards", "buster").lower()
    if mode not in _CARD_MODES:
        raise ValueError(f"cards 只能是：{', '.join(sorted(_CARD_MODES))}。")
    preferred: list[str] = []
    if options.get("preferred"):
        try:
            preferred = [_COLORS[value.upper()] for value in options["preferred"].split(",")]
        except KeyError as error:
            raise ValueError("preferred 只能使用 B、A、Q。") from error
    return {
        "noble_phantasms": noble_phantasms,
        "cards": {
            "mode": mode,
            "count": _int(
                options.get("count", str(max(0, 3 - len(noble_phantasms)))), "count", 0, 3
            ),
            "preferred": preferred,
        },
        "resolve_wait": _float(options.get("wait", "5"), "wait", 0, 120),
    }


def _parse_support(positional: list[str], options: dict[str, str]) -> dict[str, Any]:
    allowed = {
        "search",
        "mode",
        "servant",
        "ce",
        "skills",
        "skills_min",
        "friend",
        "friend_name",
        "mlb",
        "max_ascended",
        "class",
        "refreshes",
        "fallback",
    }
    _only(options, allowed)
    if len(positional) > 1:
        raise ValueError("support 最多接受一个已保存的搜索名称。")
    saved = positional[0] if positional else options.get("search")
    if positional and "search" in options:
        raise ValueError("support 搜索名称不能同时写在位置参数和 search= 中。")
    if saved:
        if set(options) - {"search"}:
            raise ValueError("使用已保存的 support 搜索时不能再混用行内筛选条件。")
        return {"search": saved}

    def boolean(name: str) -> bool | None:
        if name not in options:
            return None
        value = options[name].lower()
        if value not in {"true", "false"}:
            raise ValueError(f"{name} 只能是 true 或 false。")
        return value == "true"

    def names(name: str) -> list[str] | None:
        if name not in options:
            return None
        result = [item.strip() for item in options[name].split(",") if item.strip()]
        if not result:
            raise ValueError(f"{name} 不能是空列表。")
        return result

    def skills(name: str) -> list[int | None] | None:
        if name not in options:
            return None
        values = options[name].split(",")
        if len(values) != 3:
            raise ValueError(f"{name} 必须有三项，例如 10,*,10。")
        result: list[int | None] = []
        for value in values:
            if value.strip() in {"", "*", "-"}:
                result.append(None)
            else:
                result.append(_int(value, name, 1, 10))
        return result

    criteria: dict[str, Any] = {
        "id": "inline",
        "mode": options.get("mode", "preferred"),
        "max_refreshes": _int(options.get("refreshes", "3"), "refreshes", 0, 20),
        "fallback": options.get("fallback", "manual"),
    }
    for key, value in (
        ("servants", names("servant")),
        ("craft_essences", names("ce")),
        ("skill_levels", skills("skills")),
        ("skill_minimum", skills("skills_min")),
        ("friends_only", boolean("friend")),
        ("friend_names", names("friend_name")),
        ("mlb", boolean("mlb")),
        ("max_ascended", boolean("max_ascended")),
        ("support_class", options.get("class")),
    ):
        if value is not None:
            criteria[key] = value
    validated = SupportSearch.from_dict(criteria)
    return {
        "criteria": {
            "id": validated.id,
            "mode": validated.mode,
            "servants": list(validated.servants),
            "craft_essences": list(validated.craft_essences),
            "skill_levels": list(validated.skill_levels),
            "skill_minimum": list(validated.skill_minimum),
            "friends_only": validated.friends_only,
            "friend_names": list(validated.friend_names),
            "mlb": validated.mlb,
            "max_ascended": validated.max_ascended,
            "support_class": validated.support_class,
            "max_refreshes": validated.max_refreshes,
            "fallback": validated.fallback,
        }
    }


def _instruction(opcode: str, positional: list[str], options: dict[str, str]) -> dict[str, Any]:
    if opcode in {"wait", "tap", "assert"}:
        return _template_arguments(positional, options)
    if opcode == "point":
        if len(positional) != 2:
            raise ValueError("point 格式为 point X Y。")
        _only(options, {"label"})
        return {
            "x": _float(positional[0], "X", 0, 1),
            "y": _float(positional[1], "Y", 0, 1),
            "label": options.get("label", "脚本坐标"),
        }
    if opcode == "swipe":
        if len(positional) != 4:
            raise ValueError("swipe 格式为 swipe X1 Y1 X2 Y2。")
        _only(options, {"duration"})
        values = [_float(value, "坐标", 0, 1) for value in positional]
        return {
            "from": values[:2],
            "to": values[2:],
            "duration_ms": _int(options.get("duration", "400"), "duration", 50, 5000),
        }
    if opcode == "sleep":
        if len(positional) != 1 or options:
            raise ValueError("sleep 格式为 sleep 秒数。")
        return {"seconds": _float(positional[0], "秒数", 0, 300)}
    if opcode == "skill":
        return _parse_skill(positional, options)
    if opcode == "master":
        if len(positional) != 1:
            raise ValueError("master 格式为 master 技能位置 [target=N]。")
        _only(options, {"target", "wait"})
        result: dict[str, Any] = {
            "slot": _int(positional[0], "御主技能位置", 1, 3),
            "wait": _float(options.get("wait", "0.35"), "wait", 0, 30),
        }
        if "target" in options:
            result["target"] = _int(options["target"], "技能目标", 1, 3)
        return result
    if opcode == "change":
        if len(positional) != 2:
            raise ValueError("change 格式为 change 前排位置 后排位置。")
        _only(options, {"wait"})
        return {
            "front": _int(positional[0], "前排位置", 1, 3),
            "back": _int(positional[1], "后排位置", 4, 6),
            "wait": _float(options.get("wait", "1"), "wait", 0, 30),
        }
    if opcode == "enemy":
        if len(positional) != 1 or options:
            raise ValueError("enemy 格式为 enemy 敌人位置。")
        return {"target": _int(positional[0], "敌人位置", 1, 3)}
    if opcode == "choice":
        if len(positional) != 1:
            raise ValueError("choice 格式为 choice 选项位置。")
        _only(options, {"wait"})
        return {
            "choice": _int(positional[0], "选项位置", 1, 3),
            "wait": _float(options.get("wait", "0.35"), "wait", 0, 30),
        }
    if opcode == "attack":
        return _parse_attack(positional, options)
    if opcode == "support":
        return _parse_support(positional, options)
    if opcode == "finish":
        if positional:
            raise ValueError("finish 使用 result=模板 repeat=模板 参数。")
        _only(options, {"result", "repeat", "result_timeout", "repeat_timeout"})
        if "result" not in options:
            raise ValueError("finish 必须配置 result=结算模板。")
        return {
            "result": options["result"],
            "repeat": options.get("repeat"),
            "result_timeout": _float(options.get("result_timeout", "60"), "result_timeout", 1, 300),
            "repeat_timeout": _float(options.get("repeat_timeout", "20"), "repeat_timeout", 1, 120),
        }
    if opcode in {"wave", "turn"}:
        if len(positional) != 1 or options:
            raise ValueError(f"{opcode} 格式为 {opcode} 编号。")
        return {"number": _int(positional[0], "编号", 1, 99)}
    if opcode in {"label", "goto", "checkpoint"}:
        if len(positional) != 1 or options:
            raise ValueError(f"{opcode} 需要一个名称。")
        return {"name": positional[0]}
    if opcode == "if":
        if len(positional) != 3 or positional[1].lower() != "goto":
            raise ValueError("if 格式为 if 模板名 goto 标签 [else=标签]。")
        _only(options, {"else", "threshold"})
        result = {
            "template": positional[0],
            "target": positional[2],
            "threshold": _float(options.get("threshold", "0.86"), "threshold", 0.1, 1),
        }
        if "else" in options:
            result["else"] = options["else"]
        return result
    if opcode == "adapt":
        if positional:
            raise ValueError("adapt 只使用 mode=advise|skills max_actions=N 参数。")
        _only(options, {"mode", "max_actions"})
        mode = options.get("mode", "advise").lower()
        if mode not in {"advise", "skills"}:
            raise ValueError("adapt mode 只能是 advise 或 skills。")
        return {
            "mode": mode,
            "max_actions": _int(options.get("max_actions", "3"), "max_actions", 1, 9),
        }
    if opcode in {"pause", "stop"}:
        if not positional or options:
            raise ValueError(f"{opcode} 后需要一段原因说明。")
        return {"message": " ".join(positional)}
    raise ValueError(f"未知命令：{opcode}")


def parse_script(text: str, *, source_name: str = "未命名脚本") -> ManualScript:
    name = source_name
    default_runs = 1
    max_steps = 1000
    max_runtime = 1800.0
    allow_coordinates = False
    instructions: list[ScriptInstruction] = []
    labels: dict[str, int] = {}
    diagnostics: list[ScriptDiagnostic] = []

    for line_number, raw_line in enumerate(text.splitlines(), 1):
        try:
            tokens = _tokens(raw_line)
        except ValueError as error:
            diagnostics.append(ScriptDiagnostic(line_number, "错误", f"引号或转义无效：{error}"))
            continue
        if not tokens:
            continue
        if tokens[0].startswith("@"):
            directive = tokens[0][1:].lower()
            try:
                if directive == "name" and len(tokens) >= 2:
                    name = " ".join(tokens[1:])
                elif directive == "runs" and len(tokens) == 2:
                    default_runs = _int(tokens[1], "runs", 1, 10000)
                elif directive == "max_steps" and len(tokens) == 2:
                    max_steps = _int(tokens[1], "max_steps", 1, 100000)
                elif directive == "max_runtime" and len(tokens) == 2:
                    max_runtime = _float(tokens[1], "max_runtime", 1, 86400)
                elif directive == "allow_coordinates" and len(tokens) == 2:
                    if tokens[1].lower() not in {"true", "false"}:
                        raise ValueError("allow_coordinates 只能是 true 或 false。")
                    allow_coordinates = tokens[1].lower() == "true"
                else:
                    raise ValueError(f"未知或格式错误的指令：{tokens[0]}")
            except ValueError as error:
                diagnostics.append(ScriptDiagnostic(line_number, "错误", str(error)))
            continue
        opcode = tokens[0].lower().replace("-", "_")
        try:
            positional, options = _split_options(tokens[1:])
            arguments = _instruction(opcode, positional, options)
            if opcode == "tap":
                forbid_auto_formation(arguments["template"], context="脚本点击模板")
            elif opcode == "point":
                forbid_auto_formation(arguments["label"], context="脚本坐标标签")
            if opcode == "label":
                label = str(arguments["name"])
                if label in labels:
                    raise ValueError(f"标签 {label} 重复定义。")
                labels[label] = len(instructions)
            instructions.append(ScriptInstruction(line_number, opcode, arguments, raw_line.strip()))
        except ValueError as error:
            diagnostics.append(ScriptDiagnostic(line_number, "错误", str(error)))

    if not instructions:
        diagnostics.append(ScriptDiagnostic(0, "错误", "脚本没有可执行命令。"))
    if not allow_coordinates:
        for instruction in instructions:
            if instruction.opcode in {"point", "swipe"}:
                diagnostics.append(
                    ScriptDiagnostic(
                        instruction.line,
                        "错误",
                        "原始坐标操作需要在脚本顶部显式声明 @allow_coordinates true。",
                    )
                )
    for instruction in instructions:
        if instruction.opcode == "goto":
            targets = [instruction.arguments["name"]]
        elif instruction.opcode == "if":
            targets = [instruction.arguments["target"]]
            if instruction.arguments.get("else"):
                targets.append(instruction.arguments["else"])
        else:
            targets = []
        for target in targets:
            if target not in labels:
                diagnostics.append(
                    ScriptDiagnostic(instruction.line, "错误", f"未定义标签：{target}")
                )
    if diagnostics:
        raise ScriptValidationError(diagnostics)
    return ManualScript(
        name, tuple(instructions), labels, default_runs, max_steps, max_runtime, allow_coordinates
    )


def load_script(path: Path) -> ManualScript:
    return parse_script(path.read_text(encoding="utf-8"), source_name=path.stem)
