from pathlib import Path

import cv2
import numpy as np
import pytest

from fgo_assistant.engine import AutomationRunner, AutomationStopped
from fgo_assistant.layout import BattleLayout
from fgo_assistant.types import Point


class FakeADB:
    def __init__(self, screen: np.ndarray) -> None:
        self.screen = screen
        self.taps: list[tuple[int, int]] = []

    def screenshot(self) -> np.ndarray:
        return self.screen.copy()

    def tap(self, x: int, y: int) -> None:
        self.taps.append((x, y))


def runner_with_forbidden_button(tmp_path: Path) -> tuple[AutomationRunner, FakeADB]:
    random = np.random.default_rng(7)
    template = random.integers(0, 256, (12, 12), dtype=np.uint8)
    screen_gray = np.zeros((100, 100), dtype=np.uint8)
    screen_gray[20:32, 20:32] = template
    screen = cv2.cvtColor(screen_gray, cv2.COLOR_GRAY2BGR)
    cv2.imwrite(str(tmp_path / "auto_formation_forbidden.png"), template)
    adb = FakeADB(screen)
    return AutomationRunner(adb, tmp_path), adb  # type: ignore[arg-type]


def test_coordinate_click_cannot_hit_auto_formation(tmp_path: Path) -> None:
    runner, adb = runner_with_forbidden_button(tmp_path)
    with pytest.raises(AutomationStopped, match="永远不使用 FGO"):
        runner._tap(Point(0.25, 0.25), BattleLayout(), "自定义坐标")
    assert adb.taps == []


def test_other_party_screen_coordinate_remains_available(tmp_path: Path) -> None:
    runner, adb = runner_with_forbidden_button(tmp_path)
    runner._tap(Point(0.75, 0.75), BattleLayout(), "开始任务")
    assert adb.taps == [(75, 75)]
