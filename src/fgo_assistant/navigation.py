"""Verified navigation from the FGO home screen to read-only scan lists.

The scanner must not rely on the player opening every list by hand.  This
module contains the CN client routes that are visible from the FGO home
screen.  Every tap is followed by a visual check of the intended page.  A
missing page stops the task before any scanner scrolls or reads a wrong list.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from .adb import ADBClient
from .vision import Vision


NavigationTarget = Literal["servants", "materials", "skills", "append", "craft_essences"]
Progress = Callable[[str], None]


class NavigationError(RuntimeError):
    """The game did not reach the expected, read-only scan page."""


class FgoScanNavigator:
    """Navigate a 1600×900 Chinese FGO client from its home screen.

    These actions only open menus and selection lists.  The navigator never
    chooses a servant, consumes a material, or confirms an enhancement.
    """

    _MENU = (1470, 815)
    _MENU_ENHANCE = (590, 760)
    _MENU_MY_ROOM = (1430, 760)
    _MY_ROOM_ITEMS = (1190, 775)
    _ENHANCE_SERVANT = (1200, 215)
    _ENHANCE_SKILLS = (1200, 405)
    _ENHANCE_CRAFT_ESSENCE = (1200, 590)
    _SELECT_LIST = (245, 480)
    _CLOSE = (115, 50)
    _MENU_SCROLL_START = (1500, 700)
    _MENU_SCROLL_END = (1500, 180)
    _ENHANCE_APPEND = (1200, 420)

    def __init__(
        self,
        client: ADBClient,
        templates: Path,
        *,
        report: Progress | None = None,
        timeout_seconds: float = 7.0,
    ) -> None:
        self.client = client
        self.vision = Vision(templates)
        self.report = report or (lambda _message: None)
        self.timeout_seconds = timeout_seconds

    def open(self, target: NavigationTarget) -> None:
        """Open *target* from the FGO home page and verify its list page."""

        self._require_resolution()
        self.report("正在从游戏主页打开扫描入口…")
        if target == "materials":
            self._open_materials()
        elif target == "servants":
            self._open_servants()
        elif target == "skills":
            self._open_skill_list()
        elif target == "append":
            self._open_append_list()
        elif target == "craft_essences":
            self._open_craft_essence_list()
        else:  # defensive guard for callers outside the type checker
            raise NavigationError(f"未知的扫描入口：{target}")

    def _require_resolution(self) -> None:
        screen = self.client.screenshot()
        height, width = screen.shape[:2]
        if (width, height) != (1600, 900):
            raise NavigationError(
                f"自动导航已按 1600×900 校准；当前是 {width}×{height}。"
                "请先把模拟器分辨率设为 1600×900。"
            )

    def _tap_then_wait(self, point: tuple[int, int], expected: str, message: str) -> None:
        self.report(message)
        self.client.tap(*point)
        self._wait_for(expected)

    def _wait_for(self, template: str) -> None:
        deadline = time.monotonic() + self.timeout_seconds
        best_score = 0.0
        while time.monotonic() < deadline:
            screen = self.client.screenshot()
            match = self.vision.find(screen, template, threshold=0.76)
            if match is not None:
                return
            # A lower threshold is only used for diagnostics, never success.
            rough = self.vision.find(screen, template, threshold=0.01)
            if rough is not None:
                best_score = max(best_score, rough.score)
            time.sleep(0.25)
        raise NavigationError(
            f"自动导航没有确认到“{template}”页面（最佳匹配 {best_score:.0%}）。"
            "请回到 FGO 主页后重试。"
        )

    def _open_menu(self) -> None:
        self._tap_then_wait(self._MENU, "nav_main_menu", "打开菜单…")

    def _open_enhance(self) -> None:
        self._open_menu()
        self._tap_then_wait(self._MENU_ENHANCE, "nav_enhance_home", "进入强化…")

    def _open_materials(self) -> None:
        self._open_menu()
        self._tap_then_wait(self._MENU_MY_ROOM, "nav_my_room", "进入个人空间…")
        self._tap_then_wait(self._MY_ROOM_ITEMS, "nav_item_list", "打开道具一览…")

    def _open_servants(self) -> None:
        self._open_enhance()
        self._tap_then_wait(self._ENHANCE_SERVANT, "nav_servant_stage", "打开从者强化…")
        # The ordinary servant inventory is reached via My Room rather than
        # selecting a servant for an enhancement.  This route is deliberately
        # kept separate until the exact in-client entry is calibrated.
        raise NavigationError("从者一览入口尚未校准；材料、礼装、普通技能与追加技能可自动导航。")

    def _open_skill_list(self) -> None:
        self._open_enhance()
        self._tap_then_wait(self._ENHANCE_SKILLS, "nav_skill_stage", "打开从者技能强化…")
        self._tap_then_wait(self._SELECT_LIST, "nav_skill_list", "打开技能扫描列表…")

    def _open_craft_essence_list(self) -> None:
        self._open_enhance()
        self._tap_then_wait(
            self._ENHANCE_CRAFT_ESSENCE,
            "nav_craft_essence_stage",
            "打开概念礼装强化…",
        )
        self._tap_then_wait(self._SELECT_LIST, "nav_craft_essence_list", "打开礼装扫描列表…")

    def _open_append_list(self) -> None:
        self._open_enhance()
        self.report("下滑强化菜单以定位追加技能强化…")
        self.client.swipe(self._MENU_SCROLL_START, self._MENU_SCROLL_END, 700)
        time.sleep(0.35)
        self.client.swipe(self._MENU_SCROLL_START, self._MENU_SCROLL_END, 700)
        self._wait_for("nav_append_option")
        self._tap_then_wait(self._ENHANCE_APPEND, "nav_append_stage", "打开追加技能强化…")
        self._tap_then_wait(self._SELECT_LIST, "nav_append_list", "打开追加技能扫描列表…")
