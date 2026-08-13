from pathlib import Path

import cv2
import numpy as np
import pytest

from fgo_assistant.script_dsl import parse_script
from fgo_assistant.support_selector import (
    MooncellSupportCatalogSync,
    SupportLayout,
    SupportSearch,
    SupportSearchLibrary,
    SupportSelector,
)
from fgo_assistant.types import Point, Rect


class FakeADB:
    pass


def pattern(seed: int, height: int = 80, width: int = 60) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 255, (height, width), dtype=np.uint8)


def layout() -> SupportLayout:
    return SupportLayout(
        list_area=Rect(0, 0, 1, 1),
        visible_rows=1,
        servant_icon=Rect(0, 0, 0.2, 1),
        craft_essence_icon=Rect(0.2, 0, 0.2, 1),
        skill_crops=(
            Rect(0.4, 0, 0.1, 0.3),
            Rect(0.5, 0, 0.1, 0.3),
            Rect(0.6, 0, 0.1, 0.3),
        ),
        friend_marker=Rect(0.4, 0.5, 0.1, 0.3),
        friend_name=Rect(0.5, 0.5, 0.3, 0.3),
        mlb_marker=Rect(0.8, 0.5, 0.1, 0.3),
        selection_point=Point(0.1, 0.5),
    )


def save(root: Path, kind: str, name: str, image: np.ndarray) -> None:
    directory = root / kind
    directory.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    (directory / f"{name}.png").write_bytes(encoded.tobytes())


def test_each_filter_is_optional_and_omitted_fields_are_not_read(tmp_path: Path) -> None:
    servant = pattern(1)
    save(tmp_path, "servants", "术呆", servant)
    screen = np.zeros((80, 300, 3), dtype=np.uint8)
    screen[:, :60] = cv2.cvtColor(servant, cv2.COLOR_GRAY2BGR)
    search = SupportSearch.from_dict(
        {
            "id": "servant-only",
            "servants": ["术呆"],
            "max_refreshes": 0,
        }
    )
    selector = SupportSelector(FakeADB(), tmp_path, layout(), tmp_path, tmp_path)  # type: ignore[arg-type]

    hit = selector.scan(screen, search)[0]

    assert hit.matched
    assert hit.servant == "术呆"
    assert hit.craft_essence is None
    assert hit.skills == (None, None, None)


def test_different_groups_are_and_and_names_inside_a_group_are_or(tmp_path: Path) -> None:
    servant_a, servant_b, ce = pattern(2), pattern(3), pattern(4)
    save(tmp_path, "servants", "从者A", servant_a)
    save(tmp_path, "servants", "从者B", servant_b)
    save(tmp_path, "craft_essences", "目标礼装", ce)
    screen = np.zeros((80, 300, 3), dtype=np.uint8)
    screen[:, :60] = cv2.cvtColor(servant_b, cv2.COLOR_GRAY2BGR)
    screen[:, 60:120] = cv2.cvtColor(ce, cv2.COLOR_GRAY2BGR)
    selector = SupportSelector(FakeADB(), tmp_path, layout(), tmp_path, tmp_path)  # type: ignore[arg-type]

    matching = SupportSearch.from_dict(
        {
            "id": "combo",
            "servants": ["从者A", "从者B"],
            "craft_essences": ["目标礼装"],
            "max_refreshes": 0,
        }
    )
    wrong_ce = SupportSearch.from_dict(
        {
            "id": "wrong",
            "servants": ["从者A", "从者B"],
            "craft_essences": ["其他礼装"],
            "max_refreshes": 0,
        }
    )
    save(tmp_path, "craft_essences", "其他礼装", pattern(5))

    assert selector.scan(screen, matching)[0].matched
    assert not selector.scan(screen, wrong_ce)[0].matched


def test_skill_slots_can_be_selected_individually() -> None:
    search = SupportSearch.from_dict(
        {
            "id": "one-skill",
            "servants": ["术呆"],
            "skill_minimum": [10, None, None],
        }
    )
    assert search.skill_minimum == (10, None, None)
    assert search.skill_levels == (None, None, None)


def test_rejects_exact_and_minimum_for_same_skill() -> None:
    with pytest.raises(ValueError, match="同一技能"):
        SupportSearch.from_dict(
            {
                "id": "invalid",
                "servants": ["术呆"],
                "skill_levels": [10, None, None],
                "skill_minimum": [10, None, None],
            }
        )


def test_saved_and_inline_support_commands_are_strict() -> None:
    saved = parse_script("support castoria_any_ce").instructions[0]
    inline = parse_script(
        'support servant="术呆" skills_min=10,*,* friend=true fallback=stop'
    ).instructions[0]
    assert saved.arguments == {"search": "castoria_any_ce"}
    assert inline.arguments["criteria"]["servants"] == ["术呆"]
    assert inline.arguments["criteria"]["skill_minimum"] == [10, None, None]
    assert inline.arguments["criteria"]["friends_only"] is True


def test_library_requires_version_and_unique_ids(tmp_path: Path) -> None:
    path = tmp_path / "searches.yaml"
    path.write_text(
        "schema_version: 1\nsearches:\n  - {id: one, mode: first}\n",
        encoding="utf-8",
    )
    assert SupportSearchLibrary.from_yaml(path).get("one").mode == "first"


class FakeMooncell:
    timeout = 1

    def material_icon_url(self, name: str) -> str:
        return f"https://example.invalid/{name}.png"

    def download_bytes(self, _url: str) -> bytes:
        ok, encoded = cv2.imencode(".png", pattern(8))
        assert ok
        return encoded.tobytes()


def test_mooncell_sync_writes_public_reference_to_named_catalog(tmp_path: Path) -> None:
    outputs = MooncellSupportCatalogSync(
        tmp_path, mooncell=FakeMooncell()  # type: ignore[arg-type]
    ).ensure("servant", ["术呆"])
    assert outputs == (tmp_path / "servants" / "术呆.png",)
    assert outputs[0].exists()
