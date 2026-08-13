from pathlib import Path

import cv2
import numpy as np
import pytest

from fgo_assistant.mechanics_reference import (
    MechanicsReferenceSync,
    MooncellStatusCatalog,
    ReferenceSyncError,
)

HTML = """
<table>
  <tr><td><img src="//media.example/ignore.png"></td><td>无敌贯通<br>忽略无敌</td></tr>
  <tr><td><img src="//media.example/invincible.png"></td><td>无敌<br>伤害变为0</td></tr>
  <tr><td><img src="/evade.png"></td><td>回避<br>伤害变为0</td></tr>
</table>
"""


class FakeClient:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def rendered_html(self, title: str) -> str:
        assert title == "状态一览"
        return HTML

    def download_bytes(self, url: str) -> bytes:
        assert url == "https://media.example/invincible.png"
        return self.payload


def test_status_catalog_uses_exact_row_label() -> None:
    catalog = MooncellStatusCatalog.from_html(HTML)
    assert catalog.require("无敌").asset_url == "https://media.example/invincible.png"
    assert catalog.require("回避").asset_url == "https://fgo.wiki/evade.png"
    with pytest.raises(ReferenceSyncError, match="没有找到"):
        catalog.require("毅力")


def test_reference_sync_writes_traceable_non_live_manifest(tmp_path: Path) -> None:
    image = np.full((8, 8, 3), 127, dtype=np.uint8)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    result = MechanicsReferenceSync(FakeClient(encoded.tobytes()), tmp_path).sync(
        {"enemy_invincible": "无敌"}
    )
    assert result[0].path.exists()
    manifest = (tmp_path / "manifest.json").read_text(encoding="utf-8")
    assert '"direct_live_template": false' in manifest
    assert '"status_name": "无敌"' in manifest
