from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .adb import ADBClient
from .engine import AutomationRunner, AutomationStopped
from .layout import BattleLayout
from .mechanics import BattleSnapshot, MechanicsEngine
from .mechanics_observer import MechanicsObserver
from .script_dsl import ManualScript, ScriptInstruction, parse_script
from .support_selector import (
    SupportSearch,
    SupportSearchLibrary,
    SupportSelectionPaused,
    SupportSelector,
)
from .types import Point


class ManualScriptPaused(RuntimeError):
    pass


@dataclass(frozen=True)
class ScriptEvent:
    kind: str
    run: int
    line: int
    message: str
    checkpoint: str | None = None


class ManualScriptRunner(AutomationRunner):
    """Execute the bounded text DSL without Python, shell, eval, or imports."""

    def __init__(
        self,
        adb: ADBClient,
        templates: Path,
        *,
        layout: BattleLayout | None = None,
        dry_run: bool = False,
        stop_event=None,
        pause_event: threading.Event | None = None,
        log: Callable[[str], None] | None = None,
        on_event: Callable[[ScriptEvent], None] | None = None,
        mechanics_engine: MechanicsEngine | None = None,
        mechanics_snapshot: BattleSnapshot | None = None,
        mechanics_observer: MechanicsObserver | None = None,
        support_selector: SupportSelector | None = None,
        support_searches: SupportSearchLibrary | None = None,
    ) -> None:
        super().__init__(adb, templates, dry_run=dry_run, stop_event=stop_event, log=log)
        self.layout = layout or BattleLayout()
        self.on_event = on_event or (lambda _: None)
        self.pause_event = pause_event or threading.Event()
        self.mechanics_engine = mechanics_engine
        self.mechanics_snapshot = mechanics_snapshot
        self.mechanics_observer = mechanics_observer
        self._runtime_consumed_ability_facts: set[str] = set()
        self.support_selector = support_selector
        self.support_searches = support_searches

    def _support_search(self, instruction: ScriptInstruction) -> SupportSearch:
        if "search" in instruction.arguments:
            if self.support_searches is None:
                raise ValueError(
                    f"第 {instruction.line} 行引用了已保存的助战搜索，"
                    "但未配置 support_searches。"
                )
            return self.support_searches.get(str(instruction.arguments["search"]))
        return SupportSearch.from_dict(dict(instruction.arguments["criteria"]))

    def _check_stopped(self) -> None:
        super()._check_stopped()
        while self.pause_event.is_set():
            if self.stop_event.wait(0.1):
                raise AutomationStopped("用户已请求停止。")

    def _wait(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while True:
            self._check_stopped()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if self.stop_event.wait(min(0.1, remaining)):
                raise AutomationStopped("用户已请求停止。")

    def _event(
        self, kind: str, run: int, instruction: ScriptInstruction, message: str, checkpoint=None
    ) -> None:
        event = ScriptEvent(kind, run, instruction.line, message, checkpoint)
        self.on_event(event)
        self._log(f"[脚本 {run} / 第 {instruction.line} 行] {message}")

    def trace(self, script: ManualScript, runs: int) -> None:
        self._log(f"静态演练：{script.name}；{runs} 次；不会连接设备或发送点击。")
        for instruction in script.instructions:
            self._log(f"第 {instruction.line} 行：{instruction.source}")

    def preflight_templates(self, script: ManualScript, runs: int) -> None:
        required: dict[str, list[int]] = {}
        finish_instructions = [item for item in script.instructions if item.opcode == "finish"]
        if runs > 1 and not finish_instructions:
            raise ValueError("重复执行的脚本必须包含 finish，以确认结算并进入下一场。")
        for instruction in script.instructions:
            names: list[str] = []
            if instruction.opcode in {"wait", "tap", "assert", "if"}:
                names.append(str(instruction.arguments["template"]))
            elif instruction.opcode == "finish":
                names.append(str(instruction.arguments["result"]))
                if runs > 1:
                    if not instruction.arguments.get("repeat"):
                        raise ValueError(f"第 {instruction.line} 行 finish 缺少 repeat=模板。")
                    names.append(str(instruction.arguments["repeat"]))
            for name in names:
                required.setdefault(name, []).append(instruction.line)
        missing = [
            f"{name}（第 {', '.join(map(str, lines))} 行）"
            for name, lines in required.items()
            if self.vision.templates.get(name) is None
        ]
        if missing:
            raise ValueError("脚本引用了不存在的模板：\n- " + "\n- ".join(missing))
        if any(instruction.opcode == "adapt" for instruction in script.instructions):
            if (
                not self.mechanics_engine
                or not self.mechanics_snapshot
                or not self.mechanics_observer
            ):
                raise ValueError("脚本使用 adapt，但未同时配置机制知识库、战斗事实和观察模板。")
            self.mechanics_observer.preflight()
        support_instructions = [
            instruction for instruction in script.instructions if instruction.opcode == "support"
        ]
        if support_instructions and self.support_selector is None:
            raise ValueError("脚本使用 support，但未配置助战搜索布局、目录和数字模板。")
        for instruction in support_instructions:
            assert self.support_selector is not None
            self.support_selector.preflight(self._support_search(instruction))

    def _adapt(self, instruction: ScriptInstruction, run: int, total_runs: int) -> None:
        if not self.mechanics_engine or not self.mechanics_snapshot or not self.mechanics_observer:
            raise ValueError("adapt 缺少机制运行环境。")
        # Generated capability proofs are valid only for the adapt step that executed
        # them.  A later turn/wave must observe the effect again instead of treating a
        # one-turn or self-only buff as a permanent global capability.
        self.mechanics_snapshot = self.mechanics_snapshot.without_facts(
            "party.active_rule_capabilities",
            "party.verified_ability_effects",
        )
        observed = self.mechanics_observer.observe(self._screen(), self.mechanics_snapshot)
        self.mechanics_snapshot = observed.snapshot
        for signal in observed.signals:
            self._event(
                "mechanic_observed",
                run,
                instruction,
                f"观察到 {signal.fact} += {signal.value}（{signal.score:.1%}）",
            )
        report = self.mechanics_engine.analyze(self.mechanics_snapshot)
        self._log(report.format())
        if report.blocked:
            raise AutomationStopped("机制预检存在硬阻断，已停止。")
        if not report.actions:
            return
        if instruction.arguments["mode"] == "advise":
            raise ManualScriptPaused(
                "机制引擎已生成应对建议；请确认后继续或改用 adapt mode=skills。"
            )
        if report.provenance_issues:
            raise AutomationStopped(
                "机制建议引用了过期、跨服或未记录复核日期的来源，禁止自动执行。"
            )

        executed_actions = 0
        remaining = report
        while remaining.actions and executed_actions < instruction.arguments["max_actions"]:
            action = next(
                (
                    item
                    for item in remaining.actions
                    if item.command and item.command.startswith("skill ")
                ),
                None,
            )
            if action is None:
                raise ManualScriptPaused("当前机制只能通过宝具或人工操作处理，未自动执行。")
            nested = parse_script(action.command, source_name=f"机制应对 {action.rule_id}")
            nested_instruction = nested.instructions[0]
            if nested_instruction.opcode != "skill":
                raise ManualScriptPaused(f"机制建议不是安全技能动作：{action.command}")
            generated = ScriptInstruction(
                instruction.line,
                nested_instruction.opcode,
                nested_instruction.arguments,
                f"自适应：{action.command}",
            )
            self._execute(generated, run, total_runs)
            consumed_fact = (
                f"party.{action.position}.skill.{nested_instruction.arguments['slot']}.available"
            )
            self._runtime_consumed_ability_facts.add(consumed_fact)
            self.mechanics_snapshot = self.mechanics_snapshot.with_facts(
                {consumed_fact: False}
            )
            post_observed = self.mechanics_observer.observe(
                self._screen(), self.mechanics_snapshot
            )
            self.mechanics_snapshot = post_observed.snapshot
            for signal in post_observed.signals:
                self._event(
                    "mechanic_postcondition",
                    run,
                    instruction,
                    f"动作后观察到 {signal.fact} += {signal.value}（{signal.score:.1%}）",
                )
            evidence = (
                f"{action.provider_kind}:{action.provider_id}:"
                f"{action.position}:{action.ability_id}"
            )
            verified_effects = self.mechanics_snapshot.facts.get(
                "party.verified_ability_effects", []
            )
            if not isinstance(verified_effects, (list, tuple, set)) or evidence not in set(
                verified_effects
            ):
                raise AutomationStopped(
                    f"动作后未观察到能力生效证据 {evidence}，禁止推定点击成功。"
                )
            executed_actions += 1
            remaining = self.mechanics_engine.analyze(self.mechanics_snapshot)
            self._log(remaining.format())
            if remaining.blocked:
                raise AutomationStopped("执行并复核技能后机制仍未满足，已停止。")
        if remaining.actions:
            raise ManualScriptPaused("仍有未自动处理的机制建议，请人工确认。")

    def _reset_runtime_mechanics(self) -> None:
        if self.mechanics_snapshot is not None:
            self.mechanics_snapshot = self.mechanics_snapshot.without_facts(
                "party.active_rule_capabilities",
                "party.verified_ability_effects",
                *self._runtime_consumed_ability_facts,
            )
        self._runtime_consumed_ability_facts.clear()

    def _execute(self, instruction: ScriptInstruction, run: int, total_runs: int) -> str | None:
        opcode, arguments = instruction.opcode, instruction.arguments
        self._event("step", run, instruction, instruction.source)
        if opcode == "wait":
            self._wait_match(arguments["template"], arguments["timeout"], arguments["threshold"])
        elif opcode == "tap":
            self._tap_match(arguments["template"], arguments["timeout"], arguments["threshold"])
        elif opcode == "assert":
            match = self.vision.find(self._screen(), arguments["template"], arguments["threshold"])
            if match is None:
                raise LookupError(f"断言失败：当前画面没有模板 {arguments['template']}。")
        elif opcode == "point":
            self._tap(Point(arguments["x"], arguments["y"]), self.layout, arguments["label"])
        elif opcode == "swipe":
            screen = self._screen()
            start = Point(*arguments["from"]).pixels(screen.shape[1], screen.shape[0])
            end = Point(*arguments["to"]).pixels(screen.shape[1], screen.shape[0])
            self._guard_auto_formation_target(screen, *start)
            self._guard_auto_formation_target(screen, *end)
            self._log(f"拖动 {start} → {end}")
            if not self.dry_run:
                self.adb.swipe(start, end, arguments["duration_ms"])
        elif opcode == "sleep":
            self._wait(arguments["seconds"])
        elif opcode == "skill":
            action: dict[str, Any] = {
                "owner": arguments["owner"] - 1,
                "slot": arguments["slot"] - 1,
                "wait": arguments["wait"],
            }
            if "target" in arguments:
                action["target"] = arguments["target"] - 1
            if "choice" in arguments:
                action["choice"] = arguments["choice"] - 1
            self._execute_skill(action, self.layout)
        elif opcode == "master":
            action = {"slot": arguments["slot"] - 1, "wait": arguments["wait"]}
            if "target" in arguments:
                action["target"] = arguments["target"] - 1
            self._execute_master_skill(action, self.layout)
        elif opcode == "change":
            self._execute_change(
                {
                    "front": arguments["front"] - 1,
                    "back": arguments["back"] - 1,
                    "wait": arguments["wait"],
                },
                self.layout,
            )
        elif opcode == "enemy":
            self._tap(self.layout.enemy_targets[arguments["target"] - 1], self.layout, "敌方目标")
        elif opcode == "choice":
            self._tap(self.layout.choice_buttons[arguments["choice"] - 1], self.layout, "选项")
            self._wait(arguments["wait"])
        elif opcode == "attack":
            action = dict(arguments)
            action["noble_phantasms"] = [value - 1 for value in arguments["noble_phantasms"]]
            self._execute_attack(action, self.layout)
        elif opcode == "support":
            if self.support_selector is None:
                raise ValueError("support 缺少助战搜索运行环境。")
            try:
                self.support_selector.select(self._support_search(instruction))
            except SupportSelectionPaused as error:
                raise ManualScriptPaused(str(error)) from error
        elif opcode in {"wave", "turn"}:
            self._event("marker", run, instruction, f"{opcode} {arguments['number']}")
        elif opcode == "label":
            pass
        elif opcode == "goto":
            return str(arguments["name"])
        elif opcode == "if":
            matched = self.vision.find(
                self._screen(), arguments["template"], arguments["threshold"]
            )
            if matched:
                return str(arguments["target"])
            if arguments.get("else"):
                return str(arguments["else"])
        elif opcode == "adapt":
            self._adapt(instruction, run, total_runs)
        elif opcode == "checkpoint":
            name = str(arguments["name"])
            self._event("checkpoint", run, instruction, f"检查点：{name}", name)
        elif opcode == "finish":
            self._tap_match(arguments["result"], arguments["result_timeout"])
            # The result template is the durable run boundary. Emit completion
            # before clicking Repeat so a crash cannot lose an already-finished run.
            self._event("run_completed", run, instruction, f"已确认第 {run}/{total_runs} 次结算。")
            if run < total_runs:
                if not arguments.get("repeat"):
                    raise LookupError("脚本还需重复，但 finish 没有 repeat=模板。")
                self._tap_match(arguments["repeat"], arguments["repeat_timeout"])
            return "__finish__"
        elif opcode == "pause":
            raise ManualScriptPaused(arguments["message"])
        elif opcode == "stop":
            raise AutomationStopped(arguments["message"])
        else:  # Parser validation should make this unreachable.
            raise ValueError(f"不支持的脚本命令：{opcode}")
        return None

    def run_script(self, script: ManualScript, *, runs: int | None = None) -> None:
        total_runs = script.default_runs if runs is None else runs
        if not 1 <= total_runs <= 10000:
            raise ValueError("执行次数必须在 1..10000。")
        self.preflight_templates(script, total_runs)
        if self.dry_run:
            self.trace(script, total_runs)
            return
        self.adb.ensure_ready()
        started = time.monotonic()
        for run in range(1, total_runs + 1):
            self._reset_runtime_mechanics()
            pc = 0
            steps = 0
            finished = False
            while pc < len(script.instructions):
                self._check_stopped()
                if time.monotonic() - started > script.max_runtime_seconds:
                    raise TimeoutError(
                        f"脚本超过最大运行时间 {script.max_runtime_seconds:.0f} 秒。"
                    )
                steps += 1
                if steps > script.max_steps:
                    raise RuntimeError(
                        f"单次执行超过 max_steps={script.max_steps}，可能存在无限循环。"
                    )
                instruction = script.instructions[pc]
                jump = self._execute(instruction, run, total_runs)
                if jump == "__finish__":
                    finished = True
                    break
                pc = script.labels[jump] if jump is not None else pc + 1
            if not finished:
                self._log(f"第 {run}/{total_runs} 次执行到脚本末尾。")
        self._log("手写脚本执行完成。")
