from pathlib import Path

import cv2
import numpy as np
import pytest

from fgo_assistant.account_assets import (
    AccountAssetAnalyzer,
    AccountAssetHit,
    AccountAssetProfile,
    AccountAssetScanner,
    AccountAssetsSnapshot,
    AccountAssetValidationError,
    AssetStage,
    AssetStageResult,
)


def stage_value() -> dict[str, object]:
    return {
        "id": "servants",
        "label": "从者",
        "kind": "servant",
        "screen_template": "servant_inventory",
        "pages": 1,
        "grid": [0, 0, 1, 1],
        "columns": 1,
        "rows": 1,
        "min_presence_variance": 0,
        "fields": {
            "identity": {
                "kind": "icon",
                "rect": [0, 0, 0.5, 1],
                "catalog": "catalog",
            },
            "level": {"kind": "number", "rect": [0.5, 0, 0.5, 1]},
        },
        "expected_fields": ["identity", "level"],
    }


def profile(stage: dict[str, object] | None = None) -> AccountAssetProfile:
    return AccountAssetProfile.from_dict(
        {"schema_version": 1, "resolution": [100, 100], "stages": [stage or stage_value()]}
    )


def test_example_profile_covers_all_requested_asset_kinds() -> None:
    path = Path(__file__).parents[1] / "profiles" / "account_assets.example.yaml"
    loaded = AccountAssetProfile.from_yaml(path)
    assert {stage.kind for stage in loaded.stages.values()} == {
        "servant",
        "craft_essence",
        "mystic_code",
        "command_code",
        "command_code_loadout",
        "party",
    }
    assert set(loaded.stages["servant_append"].expected_fields) >= {"append_4", "append_5"}
    assert len(
        [
            name
            for name in loaded.stages["command_code_loadout"].fields
            if name.startswith("command_code_")
        ]
    ) == 5


def test_profile_rejects_auto_formation_stage() -> None:
    value = stage_value()
    value["screen_template"] = "auto_formation"
    with pytest.raises(ValueError, match="永远不使用"):
        profile(value)


def test_scans_identity_and_number_without_guessing(tmp_path: Path) -> None:
    random = np.random.default_rng(11)
    portrait = random.integers(0, 256, (100, 50), dtype=np.uint8)
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    cv2.imwrite(str(catalog / "test_servant.png"), portrait)
    screen = np.zeros((100, 100), dtype=np.uint8)
    screen[:, :50] = portrait
    screen[:, 50:] = random.integers(0, 256, (100, 50), dtype=np.uint8)
    scanner = AccountAssetScanner(tmp_path, tmp_path, tmp_path, tmp_path / "review")

    class FakeDigits:
        @staticmethod
        def read(_: np.ndarray) -> tuple[int, float]:
            return 90, 0.99

    scanner.digit_reader = FakeDigits()  # type: ignore[assignment]
    hits = scanner.scan_visible(
        cv2.cvtColor(screen, cv2.COLOR_GRAY2BGR), profile().stages["servants"]
    )
    assert len(hits) == 1
    assert hits[0].values == {"identity": "test_servant", "level": 90}
    assert hits[0].confidences["identity"] > 0.99


def test_analysis_keeps_unreadable_training_unknown() -> None:
    hit = AccountAssetHit(
        page=1,
        row=0,
        column=0,
        cell_fingerprint="abc",
        values={"identity": "castoria", "level": 120, "skill_1": None},
        confidences={"identity": 1.0, "level": 1.0, "skill_1": 0.4},
        fingerprints={},
    )
    result = AssetStageResult(
        created_at="now",
        stage_id="skills",
        label="技能",
        kind="servant",
        pages_scanned=1,
        expected_fields=("identity", "level", "skill_1"),
        identity_field="identity",
        hits=(hit,),
    )
    snapshot = AccountAssetsSnapshot(1, "serial", 1600, 900, (result,))
    report = AccountAssetAnalyzer().analyze(snapshot)
    assert report.recognized_by_kind == {"servant": 1}
    assert report.unreadable_fields == 1
    assert not report.ready_for_planning
    assert "skill_1" in report.format()


def test_unreadable_command_codes_do_not_block_damage_planning() -> None:
    servant_hit = AccountAssetHit(
        page=1,
        row=0,
        column=0,
        cell_fingerprint="servant",
        values={"identity": "castoria", "level": 90},
        confidences={"identity": 1.0, "level": 1.0},
        fingerprints={},
    )
    code_hit = AccountAssetHit(
        page=1,
        row=0,
        column=0,
        cell_fingerprint="code",
        values={"servant": "castoria", "command_code_1": None},
        confidences={"servant": 1.0, "command_code_1": 0.0},
        fingerprints={},
    )
    snapshot = AccountAssetsSnapshot(
        1,
        "serial",
        1600,
        900,
        (
            AssetStageResult(
                "now",
                "servants",
                "从者",
                "servant",
                1,
                ("identity", "level"),
                "identity",
                (servant_hit,),
            ),
            AssetStageResult(
                "now",
                "command_code_loadout",
                "纹章",
                "command_code_loadout",
                1,
                ("servant", "command_code_1"),
                "servant",
                (code_hit,),
            ),
        ),
    )
    report = AccountAssetAnalyzer().analyze(snapshot)
    assert report.unreadable_fields == 1
    assert report.planning_unreadable_fields == 0
    assert report.ready_for_planning
    assert "不影响伤害规划" in report.format()


def test_missing_page_anchor_stops_before_adb(tmp_path: Path) -> None:
    scanner = AccountAssetScanner(tmp_path, tmp_path, tmp_path, tmp_path / "review")

    class NeverADB:
        @staticmethod
        def ensure_ready() -> str:
            raise AssertionError("ADB should not be called")

    with pytest.raises(AccountAssetValidationError, match="缺少页面锚点模板"):
        scanner.scan_stage(NeverADB(), profile(), "servants")  # type: ignore[arg-type]


def test_stage_rejects_unknown_expected_field() -> None:
    value = stage_value()
    value["expected_fields"] = ["identity", "not_defined"]
    with pytest.raises(AccountAssetValidationError, match="未知字段"):
        AssetStage.from_dict(value, "stage")


def test_craft_essence_level_pair_is_not_reduced_to_one_number(tmp_path: Path) -> None:
    value = stage_value()
    value["kind"] = "craft_essence"
    value["grid"] = [0, 0, 1, 1]
    value["fields"] = {
        "identity": value["fields"]["identity"],
        "level": {"kind": "level_pair", "rect": [0.5, 0, 0.5, 1]},
    }
    value["expected_fields"] = ["identity", "level"]
    stage = profile(value).stages["servants"]
    scanner = AccountAssetScanner(tmp_path, tmp_path, tmp_path, tmp_path / "review")

    class Pairs:
        @staticmethod
        def read(_: np.ndarray) -> tuple[int, int, float]:
            return 65, 80, 0.99

    scanner.level_reader = Pairs()  # type: ignore[assignment]
    screen = np.random.default_rng(9).integers(0, 256, (160, 120, 3), dtype=np.uint8)
    hits = scanner.scan_visible(screen, stage)
    assert hits[0].values["level"] == "65/80"
