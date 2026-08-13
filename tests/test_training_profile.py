from __future__ import annotations

import json
from pathlib import Path

from fgo_assistant.training_profile import ascension_from_level_cap, load_training_servants


def test_ascension_is_inferred_from_visible_level_cap() -> None:
    assert ascension_from_level_cap(100, 100) == 4
    assert ascension_from_level_cap(114, 114) == 4
    assert ascension_from_level_cap(50, 50) == 3
    assert ascension_from_level_cap(40, 40) == 2
    assert ascension_from_level_cap(31, 30) is None


def test_confirmed_level_is_exposed_to_cultivation_workspace(tmp_path: Path) -> None:
    catalog = tmp_path / "assets" / "servant_catalog"
    catalog.mkdir(parents=True)
    (catalog / "mooncell-servants.json").write_text(
        json.dumps({"servants": [{"id": "001", "name": "玛修", "image_file": "001.png"}]}),
        encoding="utf-8",
    )
    review = tmp_path / ".fgo-assistant" / "roster-review"
    review.mkdir(parents=True)
    (review / "confirmations.json").write_text(json.dumps({"fp": "001"}), encoding="utf-8")
    (review / "progress.json").write_text(
        json.dumps({"fp": {"current_level": 100, "max_level": 100}}), encoding="utf-8"
    )
    servants = load_training_servants(tmp_path, catalog)
    assert len(servants) == 1
    assert servants[0].level == 100
    assert servants[0].max_level == 100
    assert servants[0].ascension == 4
