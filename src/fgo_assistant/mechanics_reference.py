from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Protocol
from urllib.parse import urljoin

import cv2
import numpy as np

MOONCELL_STATUS_PAGE = "https://fgo.wiki/w/状态一览"

# 这些名称只定义“要找什么”，不把网页图片冒充为游戏实机截图。
PRIORITY_STATUS_REFERENCES = {
    "enemy_invincible": "无敌",
    "enemy_evade": "回避",
    "enemy_guts": "毅力",
    "party_skill_seal": "技能封印",
    "party_np_seal": "宝具封印",
}


class ReferenceSyncError(RuntimeError):
    pass


class ReferenceClient(Protocol):
    def rendered_html(self, title: str) -> str: ...

    def download_bytes(self, url: str) -> bytes: ...


@dataclass(frozen=True)
class StatusIconReference:
    status_name: str
    asset_url: str


@dataclass(frozen=True)
class SyncedReference:
    template_id: str
    status_name: str
    path: Path
    asset_url: str
    sha256: str


class _StatusTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        self._in_row = False
        self._in_cell = False
        self._cells: list[str] = []
        self._cell_text: list[str] = []
        self._images: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "tr":
            self._in_row = True
            self._cells = []
            self._images = []
        elif tag in {"td", "th"} and self._in_row:
            self._in_cell = True
            self._cell_text = []
        elif tag == "br" and self._in_cell:
            self._cell_text.append("\n")
        elif tag == "img" and self._in_row:
            src = attributes.get("src")
            if src:
                self._images.append(src)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._in_cell:
            self._cells.append("".join(self._cell_text).strip())
            self._in_cell = False
        elif tag == "tr" and self._in_row:
            self.rows.append((tuple(self._cells), tuple(self._images)))
            self._in_row = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_text.append(data)


class MooncellStatusCatalog:
    def __init__(self, references: dict[str, StatusIconReference]) -> None:
        self.references = references

    @classmethod
    def from_html(cls, html: str) -> MooncellStatusCatalog:
        parser = _StatusTableParser()
        parser.feed(html)
        references: dict[str, StatusIconReference] = {}
        for cells, images in parser.rows:
            if not images or not cells:
                continue
            description = cells[-1]
            # Mooncell 的第二列以状态名开头，后续换行是解释和脚注。
            status_name = description.splitlines()[0].strip()
            if not status_name:
                continue
            references.setdefault(
                status_name,
                StatusIconReference(status_name, urljoin(MOONCELL_STATUS_PAGE, images[0])),
            )
        return cls(references)

    @classmethod
    def fetch(cls, client: ReferenceClient) -> MooncellStatusCatalog:
        return cls.from_html(client.rendered_html("状态一览"))

    def require(self, status_name: str) -> StatusIconReference:
        try:
            return self.references[status_name]
        except KeyError as error:
            raise ReferenceSyncError(f"Mooncell 状态一览中没有找到“{status_name}”图标。") from error


class MechanicsReferenceSync:
    """Cache source-traceable icon references outside the live template folder."""

    def __init__(self, client: ReferenceClient, output_dir: Path) -> None:
        self.client = client
        self.output_dir = output_dir

    def sync(self, requested: dict[str, str] | None = None) -> tuple[SyncedReference, ...]:
        catalog = MooncellStatusCatalog.fetch(self.client)
        mapping = requested or PRIORITY_STATUS_REFERENCES
        self.output_dir.mkdir(parents=True, exist_ok=True)
        results: list[SyncedReference] = []
        for template_id, status_name in mapping.items():
            reference = catalog.require(status_name)
            content = self.client.download_bytes(reference.asset_url)
            image = cv2.imdecode(np.frombuffer(content, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            if image is None or image.size == 0:
                raise ReferenceSyncError(f"“{status_name}”下载结果不是有效图片。")
            path = self.output_dir / f"{template_id}.png"
            path.write_bytes(content)
            results.append(
                SyncedReference(
                    template_id,
                    status_name,
                    path,
                    reference.asset_url,
                    hashlib.sha256(content).hexdigest(),
                )
            )
        manifest = {
            "schema_version": 1,
            "generated_at": datetime.now(UTC).isoformat(),
            "source_page": MOONCELL_STATUS_PAGE,
            "usage": "semantic_reference_only",
            "direct_live_template": False,
            "notes": (
                "网页图标只用于确认状态含义；必须用国服实战画面验证尺寸、位置和压缩差异后，"
                "才能另行写入 assets/templates。"
            ),
            "assets": [
                {
                    "template_id": result.template_id,
                    "status_name": result.status_name,
                    "file": result.path.name,
                    "asset_url": result.asset_url,
                    "sha256": result.sha256,
                }
                for result in results
            ],
        }
        (self.output_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return tuple(results)
