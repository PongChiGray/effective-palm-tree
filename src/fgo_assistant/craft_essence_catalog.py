"""Read-only Mooncell concept-essence reference catalogue synchronizer."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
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
        expected = list(dict.fromkeys(names))
        def fetch(name: str) -> tuple[str, bool]:
            if any(character in name for character in "\\/:*?\"<>|\0"):
                return name, False
            output = self.catalog_dir / f"{name}.png"
            if output.exists():
                return name, True
            try:
                image = cv2.imdecode(
                    np.frombuffer(
                        self.mooncell.download_bytes(self.mooncell.page_image_url(name)),
                        dtype=np.uint8,
                    ),
                    cv2.IMREAD_GRAYSCALE,
                )
                if image is not None:
                    cv2.imencode(".png", image)[1].tofile(str(output))
            except Exception:  # Keep the failed item visible in the manifest.
                return name, False
            return name, output.exists()

        ready_names: set[str] = set()
        failed: list[str] = []
        # Public reference downloads are independent.  A small bounded pool
        # makes the initial 2k+ CE catalogue practical without overwhelming
        # Mooncell or blocking the GUI thread.
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pool.submit(fetch, name): name for name in expected}
            for index, future in enumerate(as_completed(futures), 1):
                name = futures[future]
                try:
                    _name, downloaded = future.result()
                except Exception:
                    downloaded = False
                if downloaded:
                    ready_names.add(name)
                else:
                    failed.append(name)
                if progress:
                    progress(index, len(expected), name)
        ready = [self.catalog_dir / f"{name}.png" for name in expected if name in ready_names]
        (self.catalog_dir / "catalog.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "source_category": self.CATEGORY,
                    "expected_craft_essences": expected,
                    "craft_essences": [path.stem for path in ready],
                    "missing_craft_essences": failed,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return tuple(ready)
