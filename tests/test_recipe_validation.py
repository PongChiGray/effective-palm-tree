from pathlib import Path

import pytest

from fgo_assistant.layout import BattleLayout
from fgo_assistant.recipe import Recipe, validate_recipe
from fgo_assistant.types import Quest


def recipe(*, turns=(), completion=None, templates=None, entry_steps=()) -> Recipe:
    return Recipe(
        Path("test.yaml"),
        "test",
        Quest("q", "q", ()),
        templates or {},
        entry_steps,
        turns,
        completion or {"repeat": False, "max_runs": 1},
        BattleLayout(),
    )


def test_repeated_legacy_recipe_requires_explicit_permission_and_templates() -> None:
    with pytest.raises(ValueError) as captured:
        validate_recipe(recipe(), runs=2)
    message = str(captured.value)
    assert "max_runs" in message
    assert "repeat" in message
    assert "result_next" in message


def test_recipe_requires_a_result_boundary_even_for_one_run() -> None:
    with pytest.raises(ValueError, match="结算完成标志"):
        validate_recipe(recipe())


def test_recipe_accepts_explicit_result_steps_without_result_next() -> None:
    validate_recipe(
        recipe(completion={"repeat": False, "max_runs": 1, "result_steps": [{"template": "bond"}]})
    )


@pytest.mark.parametrize("steps", [{}, [{"timeout": 5}], "bond"])
def test_recipe_rejects_malformed_result_steps(steps) -> None:
    with pytest.raises(ValueError, match="result_steps"):
        validate_recipe(recipe(completion={"repeat": False, "max_runs": 1, "result_steps": steps}))


def test_rejects_duplicate_np_before_execution() -> None:
    value = recipe(turns=({"actions": [{"type": "attack", "noble_phantasms": [0, 0]}]},))
    with pytest.raises(ValueError, match="宝具位置重复"):
        validate_recipe(value)


@pytest.mark.parametrize(
    "entry_steps, templates",
    [
        (({"action": "tap_template", "template": "auto_formation"},), {}),
        (({"action": "tap_template", "template": "party_button"},), {"party_button": "自动编成"}),
        (({"action": "tap_point", "x": 0.5, "y": 0.5, "label": "自动配队"},), {}),
    ],
)
def test_legacy_recipe_never_allows_auto_formation(entry_steps, templates) -> None:
    with pytest.raises(ValueError, match="永远不使用 FGO 的‘自动编成’"):
        validate_recipe(recipe(entry_steps=entry_steps, templates=templates))
