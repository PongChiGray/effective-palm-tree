from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .adb import ADBClient
from .cards import choose_cards
from .layout import BattleLayout
from .recipe import Recipe, card_request, validate_recipe
from .safety import AUTO_FORMATION_RULE, forbid_auto_formation
from .types import Point
from .vision import Vision, detect_command_cards


class AutomationStopped(RuntimeError):
    pass


class AutomationRunner:
    """Template-gated runner. It stops on an uncertain state instead of guessing."""

    def __init__(
        self,
        adb: ADBClient,
        templates: Path,
        *,
        dry_run: bool = False,
        stop_event: threading.Event | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.adb = adb
        self.vision = Vision(templates)
        self.dry_run = dry_run
        self.stop_event = stop_event or threading.Event()
        self._log = log or logging.getLogger(__name__).info

    def _check_stopped(self) -> None:
        if self.stop_event.is_set():
            raise AutomationStopped("用户已请求停止。")

    def _screen(self):
        self._check_stopped()
        return self.adb.screenshot()

    def _guard_auto_formation_target(self, screen, x: int, y: int) -> None:
        """Block even disguised coordinate input when it lands on 自动编队."""
        if self.vision.templates.get("auto_formation_forbidden") is None:
            return
        match = self.vision.find(screen, "auto_formation_forbidden", threshold=0.86)
        if match is None:
            return
        left, top, width, height = match.rect.pixels(screen.shape[1], screen.shape[0])
        padding = 4
        if (
            left - padding <= x <= left + width + padding
            and top - padding <= y <= top + height + padding
        ):
            raise AutomationStopped(AUTO_FORMATION_RULE)

    def _wait(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("等待时间不能小于 0。")
        if self.stop_event.wait(seconds):
            raise AutomationStopped("用户已请求停止。")

    def _tap(self, point: Point, layout: BattleLayout, label: str) -> None:
        forbid_auto_formation(label, context="点击标签")
        self._check_stopped()
        screen = self._screen()
        x, y = point.pixels(screen.shape[1], screen.shape[0])
        self._guard_auto_formation_target(screen, x, y)
        self._log(f"点击 {label}: ({x}, {y})")
        if not self.dry_run:
            self.adb.tap(x, y)

    def _tap_match(self, template: str, timeout: float = 10, threshold: float = 0.86) -> None:
        forbid_auto_formation(template, context="点击模板")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            screen = self._screen()
            match = self.vision.find(screen, template, threshold)
            if match:
                x, y, width, height = match.rect.pixels(screen.shape[1], screen.shape[0])
                click_x, click_y = x + width // 2, y + height // 2
                self._guard_auto_formation_target(screen, click_x, click_y)
                self._log(f"识别 {template}: {match.score:.1%}")
                if not self.dry_run:
                    self.adb.tap(click_x, click_y)
                return
            self._wait(0.25)
        raise LookupError(f"{timeout:.0f} 秒内未识别到模板 {template}，为避免误点已停止。")

    def _wait_match(self, template: str, timeout: float = 10, threshold: float = 0.86) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            match = self.vision.find(self._screen(), template, threshold)
            if match:
                self._log(f"识别 {template}: {match.score:.1%}")
                return
            self._wait(0.25)
        raise LookupError(f"{timeout:.0f} 秒内未识别到模板 {template}，为避免误点已停止。")

    def _skip_story(self, recipe: Recipe) -> bool:
        skip = recipe.templates.get("story_skip")
        confirm = recipe.templates.get("story_skip_confirm")
        if not skip or not confirm:
            return False
        screen = self._screen()
        if not self.vision.find(screen, skip):
            return False
        self._log("识别到剧情跳过按钮。")
        self._tap_match(skip, timeout=1)
        self._tap_match(confirm, timeout=3)
        return True

    def _ensure_battle(self, recipe: Recipe, timeout: float = 20) -> None:
        battle_template = recipe.template("battle_command")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._skip_story(recipe):
                self._wait(1)
                continue
            if self.vision.find(self._screen(), battle_template):
                return
            self._wait(0.3)
        raise LookupError("未进入可识别的战斗指令界面，已停止。")

    def _target(self, target: int, layout: BattleLayout) -> None:
        if target not in range(3):
            raise ValueError("技能目标必须是 0、1 或 2。")
        self._tap(layout.target_portraits[target], layout, f"技能目标 {target + 1}")

    def _execute_skill(self, action: dict[str, Any], layout: BattleLayout) -> None:
        owner, slot = int(action["owner"]), int(action["slot"])
        if owner not in range(3) or slot not in range(3):
            raise ValueError("从者技能 owner 与 slot 必须在 0..2。")
        self._tap(
            layout.servant_skill_rows[owner][slot], layout, f"从者 {owner + 1} 技能 {slot + 1}"
        )
        self._wait(float(action.get("wait", 0.35)))
        if "choice" in action:
            choice = int(action["choice"])
            if choice not in range(3):
                raise ValueError("技能选项 choice 必须在 0..2。")
            self._tap(layout.choice_buttons[choice], layout, f"技能选项 {choice + 1}")
            self._wait(float(action.get("choice_wait", 0.35)))
        if "target" in action:
            self._target(int(action["target"]), layout)

    def _execute_master_skill(self, action: dict[str, Any], layout: BattleLayout) -> None:
        slot = int(action["slot"])
        if slot not in range(3):
            raise ValueError("御主技能 slot 必须在 0..2。")
        self._tap(layout.master_skills[slot], layout, f"御主技能 {slot + 1}")
        self._wait(float(action.get("wait", 0.35)))
        if "target" in action:
            self._target(int(action["target"]), layout)

    def _execute_change(self, action: dict[str, Any], layout: BattleLayout) -> None:
        front, back = int(action["front"]), int(action["back"])
        if front not in range(3) or back not in range(3, 6):
            raise ValueError("换人 front 必须在 0..2，back 必须在 3..5。")
        self._tap(layout.change_member, layout, "御主换人")
        # FGO 换人界面按 3×2 排列；此处从归一化坐标生成，且仍要求策略显式启用。
        order_points = (
            Point(0.253, 0.376),
            Point(0.500, 0.376),
            Point(0.747, 0.376),
            Point(0.253, 0.685),
            Point(0.500, 0.685),
            Point(0.747, 0.685),
        )
        self._tap(order_points[front], layout, f"前排 {front + 1}")
        self._tap(order_points[back], layout, f"后排 {back + 1}")
        self._tap(layout.order_change_confirm, layout, "确认换人")
        self._wait(float(action.get("wait", 1.0)))

    def _execute_attack(self, action: dict[str, Any], layout: BattleLayout) -> None:
        noble_phantasms = [int(index) for index in action.get("noble_phantasms", [])]
        if len(noble_phantasms) > 3 or any(index not in range(3) for index in noble_phantasms):
            raise ValueError("宝具列表只能包含 0..2，且最多三项。")
        request = card_request(dict(action.get("cards", {})))
        remaining = 3 - len(noble_phantasms)
        if remaining and request.count != remaining:
            request = type(request)(mode=request.mode, preferred=request.preferred, count=remaining)

        self._tap(layout.attack, layout, "攻击")
        self._wait(0.35)
        for index in noble_phantasms:
            self._tap(layout.noble_phantasms[index], layout, f"从者 {index + 1} 宝具")
        if remaining:
            cards = detect_command_cards(self._screen(), layout)
            chosen = choose_cards(cards, request)
            self._log(f"命令卡：{chosen}（{request.mode}）")
            for index in chosen:
                self._tap(layout.cards[index], layout, f"命令卡 {index + 1}")
        # This is deliberately a pause, not a blind click through battle animations.
        self._wait(float(action.get("resolve_wait", 5.0)))

    def _run_entry_step(self, step: dict[str, Any], layout: BattleLayout, recipe: Recipe) -> None:
        action = step["action"]
        if action == "tap_template":
            self._tap_match(
                recipe.template(str(step["template"])),
                float(step.get("timeout", 10)),
                float(step.get("threshold", 0.86)),
            )
        elif action == "wait_template":
            self._wait_match(
                recipe.template(str(step["template"])),
                float(step.get("timeout", 10)),
                float(step.get("threshold", 0.86)),
            )
        elif action == "tap_point":
            self._tap(
                Point(float(step["x"]), float(step["y"])),
                layout,
                str(step.get("label", "自定义坐标")),
            )
        elif action == "swipe":
            screen = self._screen()
            start = Point(float(step["from"][0]), float(step["from"][1])).pixels(
                screen.shape[1], screen.shape[0]
            )
            end = Point(float(step["to"][0]), float(step["to"][1])).pixels(
                screen.shape[1], screen.shape[0]
            )
            self._guard_auto_formation_target(screen, *start)
            self._guard_auto_formation_target(screen, *end)
            self._log(f"拖动 {start} → {end}")
            if not self.dry_run:
                self.adb.swipe(start, end, int(step.get("duration_ms", 400)))
        elif action == "wait":
            self._wait(float(step["seconds"]))
        elif action == "skip_story":
            if not self._skip_story(recipe):
                raise LookupError("未识别到剧情跳过按钮。")
        else:
            raise ValueError(f"不支持的进图操作：{action}")

    def _complete_run(self, recipe: Recipe, *, restart: bool) -> None:
        result_steps = recipe.completion.get("result_steps", [])
        result_template = recipe.templates.get("result_next")
        if not result_steps and not result_template:
            # validate_recipe() prevents this in normal execution.  Keep the
            # guard here as well for callers that construct Recipe directly.
            raise ValueError("未配置结算完成标志，不能报告本次任务完成。")
        if result_steps:
            for index, step in enumerate(result_steps, 1):
                template = recipe.template(str(step["template"]))
                self._log(f"结算步骤 {index}/{len(result_steps)}：{template}")
                self._tap_match(
                    template,
                    timeout=float(step.get("timeout", recipe.completion.get("result_timeout", 50))),
                    threshold=float(step.get("threshold", 0.86)),
                )
        else:
            self._tap_match(
                result_template, timeout=float(recipe.completion.get("result_timeout", 50))
            )
        if restart:
            repeat_template = recipe.templates.get("repeat_quest")
            if not repeat_template:
                raise LookupError("需要继续下一次，但策略未配置 repeat_quest 模板。")
            self._tap_match(
                repeat_template, timeout=float(recipe.completion.get("repeat_timeout", 15))
            )

    def _preflight_templates(self, recipe: Recipe, runs: int) -> None:
        required: set[str] = {recipe.template("battle_command")}
        for step in recipe.entry_steps:
            if step.get("action") in {"tap_template", "wait_template"} and step.get("template"):
                required.add(recipe.template(str(step["template"])))
        for key in ("story_skip", "story_skip_confirm"):
            if recipe.templates.get(key):
                required.add(recipe.templates[key])
        if recipe.templates.get("result_next"):
            required.add(recipe.templates["result_next"])
        for step in recipe.completion.get("result_steps", []):
            if step.get("template"):
                required.add(recipe.template(str(step["template"])))
        if runs > 1 and recipe.templates.get("repeat_quest"):
            required.add(recipe.templates["repeat_quest"])
        missing = sorted(name for name in required if self.vision.templates.get(name) is None)
        if missing:
            raise ValueError("策略引用了不存在的模板：" + "、".join(missing))

    def run(self, recipe: Recipe, *, runs: int = 1) -> None:
        validate_recipe(recipe, runs=runs)
        self._preflight_templates(recipe, runs)
        if self.dry_run:
            self._log(f"静态演练：策略 {recipe.name}；{runs} 次；不会连接设备或发送点击。")
            for step in recipe.entry_steps:
                self._log(f"进图：{step}")
            for turn in recipe.turns:
                self._log(f"第 {turn.get('wave', '?')} 波：{turn.get('actions', [])}")
            return
        self.adb.ensure_ready()
        self._log(f"设备已连接：{self.adb.serial}；策略：{recipe.name}；次数：{runs}")
        layout = recipe.layout
        for run_number in range(1, runs + 1):
            self._check_stopped()
            self._log(f"开始第 {run_number}/{runs} 次。")
            if run_number == 1:
                for step in recipe.entry_steps:
                    self._run_entry_step(step, layout, recipe)
            self._ensure_battle(recipe)
            for turn in recipe.turns:
                self._ensure_battle(recipe)
                wave = int(turn.get("wave", 0))
                self._log(f"执行第 {wave} 波策略。")
                for action in turn.get("actions", []):
                    kind = action["type"]
                    if kind == "skill":
                        self._execute_skill(action, layout)
                    elif kind == "master_skill":
                        self._execute_master_skill(action, layout)
                    elif kind == "change":
                        self._execute_change(action, layout)
                    elif kind == "attack":
                        self._execute_attack(action, layout)
                    else:
                        raise ValueError(f"不支持的战斗操作：{kind}")
            self._complete_run(recipe, restart=run_number < runs)
        self._log("已完成所有指定次数。")
