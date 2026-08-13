from pathlib import Path

import cv2

from fgo_assistant.skill_training_scan import SkillLevelReader, needs_training, parse_levels


def test_parse_skill_and_append_levels() -> None:
    assert parse_levels("10/8/8", 3) == (10, 8, 8)
    assert parse_levels("-/4/-/-/4", 5) == (None, 4, None, None, 4)
    assert parse_levels("10/-/8", 3) == (10, None, 8)
    assert parse_levels("10/11/8", 3) is None
    assert parse_levels("10/8", 3) is None


def test_training_filter_excludes_maxed_temporary_and_closed_append_slots() -> None:
    assert needs_training("skills", (10, 8, 8), False)
    assert not needs_training("skills", (10, 10, 10), False)
    assert needs_training("append", (None, 4, None, None, 4), False)
    assert not needs_training("append", (None, 10, None, None, 10), False)
    assert not needs_training("append", (None, 4, None, None, 4), True)


def test_seed_samples_are_read_as_their_confirmed_levels() -> None:
    root = Path(__file__).parents[1]
    catalog = root / "assets" / "skill_digit_catalog"
    reader = SkillLevelReader(catalog, threshold=0.30)
    for filename, slots, expected in (
        ("2_2_2.png", 3, (2, 2, 2)),
        ("10_8_8.png", 3, (10, 8, 8)),
        ("10_10_10.png", 3, (10, 10, 10)),
        ("dash_4_dash_dash_4.png", 5, (None, 4, None, None, 4)),
    ):
        image = cv2.imread(str(catalog / filename))
        assert image is not None
        height, width = image.shape[:2]
        crop = image[round(height * .52) : round(height * .74), round(width * .26) : round(width * .90)]
        levels, confidence = reader.read(crop, slots)
        assert levels == expected
        assert confidence > 0.9
