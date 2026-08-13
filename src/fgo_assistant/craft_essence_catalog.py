"""Read-only Mooncell concept-essence reference catalogue synchronizer."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from .mooncell import MooncellClient


class MooncellCraftEssenceCatalogSync:
    """Download public CE reference art locally; no game/account data is sent."""

    CATEGORY = "分类:概念礼装"

    def __init__(self, catalog_dir: Path, mooncell: MooncellClient | None = None) -> None:
        self.catalog_dir = catalog_dir
        self.mooncell = mooncell or MooncellClient()

    def sync(self, progress=None) -> tuple[Path, ...]:
        names: list[str] = []
        continuation: str | None = None
        while True:
            params: dict[str, object] = {
                "action": "query", "list": "categorymembers", "cmtitle": self.CATEGORY,
                "cmnamespace": 0, "cmtype": "page", "cmlimit": 200,
            }
            if continuation:
                params["cmcontinue"] = continuation
            data = self.mooncell._get(params)
            names.extend(str(item["title"]) for item in data.get("query", {}).get("categorymembers", []))
            continuation = data.get("continue", {}).get("cmcontinue")
            if not continuation:
                break
        self.catalog_dir.mkdir(parents=True, exist_ok=True)
        ready: list[Path] = []
        for index, name in enumerate(dict.fromkeys(names), 1):
            if any(character in name for character in "\\/:*?\"<>|\0"):
                continue
            output = self.catalog_dir / f"{name}.png"
            if not output.exists():
                try:
                    image = cv2.imdecode(
                        np.frombuffer(self.mooncell.download_bytes(self.mooncell.page_image_url(name)), dtype=np.uint8),
                        cv2.IMREAD_GRAYSCALE,
                    )
                    if image is not None:
                        cv2.imencode(".png", image)[1].tofile(str(output))
                except Exception:  # A missing reference stays reviewable, not guessed.
                    continue
            if output.exists():
                ready.append(output)
            if progress:
                progress(index, len(names), name)
        (self.catalog_dir / "catalog.json").write_text(
            json.dumps({"schema_version": 1, "craft_essences": [path.stem for path in ready]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return tuple(ready)
