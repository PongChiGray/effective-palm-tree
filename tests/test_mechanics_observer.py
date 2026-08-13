from pathlib import Path

import cv2
import numpy as np
import pytest

from fgo_assistant.mechanics import BattleSnapshot, MechanicsValidationError
from fgo_assistant.mechanics_observer import MechanicsObserver, ObservationProfile
from fgo_assistant.vision import Vision


def create_screen_and_template(directory: Path) -> np.ndarray:
    random = np.random.default_rng(11)
    template = random.integers(0, 256, (16, 18), dtype=np.uint8)
    screen_gray = np.zeros((120, 160), dtype=np.uint8)
    screen_gray[35:51, 70:88] = template
    cv2.imwrite(str(directory / "enemy_invincible.png"), template)
    return cv2.cvtColor(screen_gray, cv2.COLOR_GRAY2BGR)


def profile(template: str = "enemy_invincible") -> ObservationProfile:
    return ObservationProfile.from_dict(
        {
            "schema_version": 1,
            "signals": [
                {
                    "id": "invincible",
                    "template": template,
                    "fact": "enemy.statuses",
                    "value": "invincible",
                    "mode": "set_add",
                    "threshold": 0.9,
                }
            ],
        }
    )


def test_observer_merges_visual_status_with_declared_facts(tmp_path: Path) -> None:
    screen = create_screen_and_template(tmp_path)
    observer = MechanicsObserver(Vision(tmp_path), profile())
    observer.preflight()
    result = observer.observe(screen, BattleSnapshot("observed", {"enemy.statuses": ["guts"]}, ()))
    assert result.snapshot.facts["enemy.statuses"] == ["guts", "invincible"]
    assert result.signals[0].score >= 0.99


def test_observer_refuses_missing_templates_before_screenshot(tmp_path: Path) -> None:
    observer = MechanicsObserver(Vision(tmp_path), profile("missing"))
    with pytest.raises(MechanicsValidationError, match="不存在的模板"):
        observer.preflight()
