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
        if params.get("cmtype") == "subcat":
            return {"query": {"categorymembers": []}}
        return {"query": {"categorymembers": [{"title": f"{category}-甲"}, {"title": "共同素材"}]}}


def test_material_sync_reads_complete_item_category(tmp_path: Path) -> None:
    sync = MaterialCatalogSync(tmp_path, mooncell=MooncellFixture())
    names = sync._category_members("分类:道具")
    assert names == ["分类:道具-甲", "共同素材"]
    assert MaterialCatalogSync.MATERIAL_CATEGORIES == ("分类:道具",)


def test_complete_item_index_includes_nested_item_categories(tmp_path: Path) -> None:
    class NestedFixture:
        def _get(self, params):
            category = params["cmtitle"]
            if params.get("cmtype") == "subcat":
                children = {"分类:道具": ["分类:活动道具"], "分类:活动道具": []}
                return {"query": {"categorymembers": [{"title": name} for name in children[category]]}}
            pages = {"分类:道具": ["普通道具"], "分类:活动道具": ["终极捕虫网"]}
            return {"query": {"categorymembers": [{"title": name} for name in pages[category]]}}

    assert MaterialCatalogSync(tmp_path, mooncell=NestedFixture())._complete_item_index() == [
        "普通道具", "终极捕虫网"
    ]


def test_scanner_uses_manifest_not_stale_filename(tmp_path: Path) -> None:
    image = np.full((12, 12), 128, dtype=np.uint8)
    cv2.imencode(".png", image)[1].tofile(str(tmp_path / "英雄之证.png"))
    cv2.imencode(".png", image)[1].tofile(str(tmp_path / "乱码候选.png"))
    (tmp_path / "catalog.json").write_text(json.dumps({"materials": ["英雄之证"]}, ensure_ascii=False), encoding="utf-8")
    scanner = MaterialScanner(tmp_path, tmp_path, tmp_path / "review")
    assert set(scanner._catalog()) == {"英雄之证"}


def test_confirmed_icon_is_reused_as_a_local_material_sample(tmp_path: Path) -> None:
    from fgo_assistant.material_review import MaterialReviewStore

    review = tmp_path / "review"
    (review / "icons").mkdir(parents=True)
    icon = np.full((30, 30, 3), 128, dtype=np.uint8)
    cv2.imencode(".png", icon)[1].tofile(str(review / "icons" / "fingerprint.png"))
    store = MaterialReviewStore(review)
    store.confirm("fingerprint", "英雄之证", 7, allowed_materials={"英雄之证"})
    scanner = MaterialScanner(tmp_path, tmp_path, review)
    # The manifest-backed Mooncell catalogue is unrelated to learned local
    # samples; add a valid public entry then ensure its in-game sample joins it.
    cv2.imencode(".png", icon)[1].tofile(str(tmp_path / "英雄之证.png"))
    (tmp_path / "catalog.json").write_text(
        json.dumps({"materials": ["英雄之证"]}, ensure_ascii=False), encoding="utf-8"
    )
    assert len(scanner._catalog()["英雄之证"]) == 2


def test_confirming_same_material_keeps_one_learned_icon(tmp_path: Path) -> None:
    from fgo_assistant.material_review import MaterialReviewStore

    review = tmp_path / "review"
    (review / "icons").mkdir(parents=True)
    icon = np.full((30, 30, 3), 128, dtype=np.uint8)
    for fingerprint in ("first", "second"):
        cv2.imencode(".png", icon)[1].tofile(str(review / "icons" / f"{fingerprint}.png"))
    store = MaterialReviewStore(review)
    store.confirm("first", "英雄之证", 7, allowed_materials={"英雄之证"})
    store.confirm("second", "英雄之证", 8, allowed_materials={"英雄之证"})
    manifest = json.loads((review / "confirmed" / "catalog.json").read_text(encoding="utf-8"))
    assert manifest["samples"] == [manifest["samples"][0]]
    assert manifest["samples"][0]["material"] == "英雄之证"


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


def test_catalog_v2_refuses_when_expected_item_was_not_downloaded(tmp_path: Path) -> None:
    image = np.full((12, 12), 128, dtype=np.uint8)
    cv2.imencode(".png", image)[1].tofile(str(tmp_path / "英雄之证.png"))
    (tmp_path / "catalog.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "expected_materials": ["英雄之证", "凶骨"],
                "materials": ["英雄之证"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    entries, missing = MaterialCatalogSync.ready_catalog(tmp_path)
    assert entries == ["英雄之证"]
    assert missing == ["凶骨"]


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
