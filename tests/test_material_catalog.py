from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from fgo_assistant.material_scan import MaterialCatalogSync, MaterialHit, MaterialScanner, MaterialSnapshot
from fgo_assistant.material_scan import MaterialScanLayout
from fgo_assistant.types import Rect


class MooncellFixture:
    def _get(self, params):
        category = params["cmtitle"]
        return {"query": {"categorymembers": [{"title": f"{category}-甲"}, {"title": "共同素材"}]}}


def test_material_sync_reads_only_training_categories(tmp_path: Path) -> None:
    sync = MaterialCatalogSync(tmp_path, mooncell=MooncellFixture())
    names = sync._category_members("分类:灵基再临素材")
    assert names == ["分类:灵基再临素材-甲", "共同素材"]
    assert MaterialCatalogSync.MATERIAL_CATEGORIES == ("分类:灵基再临素材", "分类:技能强化素材")


def test_scanner_uses_manifest_not_stale_filename(tmp_path: Path) -> None:
    image = np.full((12, 12), 128, dtype=np.uint8)
    cv2.imencode(".png", image)[1].tofile(str(tmp_path / "英雄之证.png"))
    cv2.imencode(".png", image)[1].tofile(str(tmp_path / "乱码候选.png"))
    (tmp_path / "catalog.json").write_text(json.dumps({"materials": ["英雄之证"]}, ensure_ascii=False), encoding="utf-8")
    scanner = MaterialScanner(tmp_path, tmp_path, tmp_path / "review")
    assert set(scanner._catalog()) == {"英雄之证"}


def test_catalog_readiness_uses_its_manifest_not_an_arbitrary_count(tmp_path: Path) -> None:
    image = np.full((12, 12), 128, dtype=np.uint8)
    names = [f"材料{i}" for i in range(100)]
    for name in names:
        cv2.imencode(".png", image)[1].tofile(str(tmp_path / f"{name}.png"))
    (tmp_path / "catalog.json").write_text(
        json.dumps({"materials": names}, ensure_ascii=False), encoding="utf-8"
    )

    entries, missing = MaterialCatalogSync.ready_catalog(tmp_path)
    assert entries == names
    assert missing == []


def test_unknown_materials_are_not_collapsed_in_display() -> None:
    snapshot = MaterialSnapshot(
        "now", "serial", 1600, 900, 2, False,
        (
            MaterialHit(0, 0, None, 0.1, None, 0.0, "aaa111"),
            MaterialHit(0, 1, None, 0.1, None, 0.0, "bbb222"),
            MaterialHit(1, 0, "英雄之证", 1.0, 49, 1.0, "ccc333"),
        ),
    )
    assert snapshot.display_by_material() == {"待确认材料 #aaa111": None, "待确认材料 #bbb222": None, "英雄之证": 49}


def test_non_inventory_screen_is_rejected_before_swiping() -> None:
    layout = MaterialScanLayout(Rect(0, 0, 1, 1), 2, 4, Rect(0, 0, 1, 1), Rect(0, 0, 1, 1))
    blank = np.zeros((240, 320, 3), dtype=np.uint8)
    assert not MaterialScanner._looks_like_material_inventory(blank, layout)
