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
    # Calibrated against the center of the FGO news window's upper-right X.
    # The decorative border accepts a visual hit but not always a game tap, so
    # do not use the wider button's edge coordinate here.
    _CLOSE_MODAL = (1545, 42)
    _MENU_SCROLL_START = (1500, 700)
    _MENU_SCROLL_END = (1500, 180)
    _ENHANCE_APPEND = (1200, 420)
    _MAX_BACK_STEPS = 8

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
        target_template = {
            "servants": "nav_servant_list",
            "materials": "nav_item_list",
            "skills": "nav_skill_list",
            "append": "nav_append_list",
            "craft_essences": "nav_craft_essence_list",
        }[target]
        if self._is_visible(target_template, self._threshold_for(target_template)):
            self.report("已位于目标扫描列表，直接开始采集…")
            return
        self._return_to_home()
        # FGO can schedule the news panel a fraction of a second after the
        # homepage becomes visible.  Waiting for this short settle period
        # prevents the next menu tap from landing behind that panel.
        self._dismiss_home_overlays()
        self.report("已回到游戏主页，正在打开扫描入口…")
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
        # Some page headers contain a rotating event notice.  Route anchors
        # deliberately omit it, but anti-aliased transition frames still
        # produce scores around 70%; use the same guarded lower threshold for
        # those known navigation pages only.
        threshold = self._threshold_for(template)
        while time.monotonic() < deadline:
            screen = self.client.screenshot()
            match = self.vision.find(screen, template, threshold=threshold)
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

    @staticmethod
    def _threshold_for(template: str) -> float:
        return 0.68 if template in {"nav_servant_stage", "nav_servant_list"} else 0.76

    def _is_visible(self, template: str, threshold: float = 0.70) -> bool:
        return self.vision.find(self.client.screenshot(), template, threshold=threshold) is not None

    def _at_home(self) -> bool:
        """Identify the collapsed homepage menu before tapping any route."""
        return self._is_visible("nav_home_menu_button", 0.76)

    def _return_to_home(self) -> None:
        """Press FGO's upper-left back button until the homepage menu appears.

        FGO has several nested read-only screens (item list → My Room → home,
        enhancement list → enhancement menu → home, etc.).  A scan must be
        usable from any of them, rather than telling the player to unwind the
        stack manually.  Each press is observed and bounded; if an unrelated
        modal ignores the close button we stop before tapping arbitrary UI.
        """
        if self._at_home() or self._is_visible("nav_main_menu", 0.76):
            return
        for step in range(1, self._MAX_BACK_STEPS + 1):
            # Login/news overlays have a top-right × and can reappear after a
            # normal back navigation.  Identify it first; the regular FGO
            # close button remains top-left on every inventory page.
            is_news = self._is_visible("nav_game_news_close", 0.78)
            point = self._CLOSE_MODAL if is_news else self._CLOSE
            label = "右上角公告关闭" if is_news else "左上角退出"
            self.report(f"当前不在主页，点击{label}返回主页（{step}/{self._MAX_BACK_STEPS}）…")
            self.client.tap(*point)
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                if self._at_home() or self._is_visible("nav_main_menu", 0.76):
                    return
                time.sleep(0.25)
        raise NavigationError(
            "已连续点击左上角退出仍未识别到 FGO 主页菜单。"
            "已停止，未继续点击其他区域；请关闭阻挡弹窗后重试。"
        )

    def _dismiss_home_overlays(self) -> None:
        """Close delayed announcement panels without guessing at their UI.

        The CN client may show the homepage for one frame and then animate a
        "game news" window on top of it.  This made navigation look successful
        in logs but made the following menu tap ineffective.  Only the
        calibrated, visually verified top-right close is used here.
        """
        deadline = time.monotonic() + 2.0
        closed = False
        while time.monotonic() < deadline:
            if self._is_visible("nav_game_news_close", 0.78):
                self.report("检测到主页公告，关闭后继续打开扫描入口…")
                self.client.tap(*self._CLOSE_MODAL)
                closed = True
                close_deadline = time.monotonic() + 2.5
                while time.monotonic() < close_deadline:
                    if not self._is_visible("nav_game_news_close", 0.78):
                        break
                    time.sleep(0.20)
                else:
                    raise NavigationError("已点击主页公告右上角 X，但公告未关闭；已停止导航。")
                continue
            # Once an overlay was closed, give the home screen one settled
            # frame before the menu is opened.  If no overlay appears, do not
            # make every scan artificially slow.
            if closed:
                return
            time.sleep(0.20)

    def _open_menu(self) -> None:
        # A prior scan may have stopped with the FGO menu still expanded.
        # Reusing it prevents the next tap from accidentally selecting the
        # menu item underneath the fixed menu coordinate.
        self._dismiss_home_overlays()
        if self._is_visible("nav_main_menu"):
            self.report("菜单已展开，复用当前菜单…")
            return
        self._tap_then_wait(self._MENU, "nav_main_menu", "打开菜单…")

    def _open_enhance(self) -> None:
        self._open_menu()
        self._tap_then_wait(self._MENU_ENHANCE, "nav_enhance_home", "进入强化…")

    def _open_materials(self) -> None:
        # The user may have just opened Personal Space themselves.  This is a
        # valid starting point, so do not close it and accidentally tap a
        # different main-menu entry.
        if self._is_visible("nav_my_room", 0.76):
            self._tap_then_wait(self._MY_ROOM_ITEMS, "nav_item_list", "打开道具一览…")
            return
        self._open_menu()
        self._tap_then_wait(self._MENU_MY_ROOM, "nav_my_room", "进入个人空间…")
        self._tap_then_wait(self._MY_ROOM_ITEMS, "nav_item_list", "打开道具一览…")

    def _open_servants(self) -> None:
        if self._is_visible("nav_servant_stage", self._threshold_for("nav_servant_stage")):
            self._tap_then_wait((245, 480), "nav_servant_list", "打开从者扫描列表…")
            return
        self._open_enhance()
        self._tap_then_wait(self._ENHANCE_SERVANT, "nav_servant_stage", "打开从者强化…")
        # The selectable servant panel occupies the left third of this page;
        # the generic skill/CE selector coordinate is on a blank area here.
        self._tap_then_wait((245, 480), "nav_servant_list", "打开从者扫描列表…")

    def _open_skill_list(self) -> None:
        if self._is_visible("nav_skill_stage"):
            self._tap_then_wait(self._SELECT_LIST, "nav_skill_list", "打开技能扫描列表…")
            return
        self._open_enhance()
        self._tap_then_wait(self._ENHANCE_SKILLS, "nav_skill_stage", "打开从者技能强化…")
        self._tap_then_wait(self._SELECT_LIST, "nav_skill_list", "打开技能扫描列表…")

    def _open_craft_essence_list(self) -> None:
        if self._is_visible("nav_craft_essence_stage"):
            self._tap_then_wait(
                self._SELECT_LIST, "nav_craft_essence_list", "打开礼装扫描列表…"
            )
            return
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
