"""Local Mooncell servant-portrait reference catalogue."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .mooncell import MooncellClient, MooncellError


# Keep the Chinese MediaWiki identifiers escaped so this module is portable
# between UTF-8 source trees and Windows consoles using legacy code pages.
_CATEGORY = "\u5206\u7c7b:Mooncell\u4ece\u8005\u56fe\u6807\u6a21\u677f"
_ICON = re.compile(r"\{\{\u4ece\u8005\u56fe\u6807\|(?P<name>[^|}]+)\|(?P<id>\d+)")


@dataclass(frozen=True)
class ServantReference:
    id: str
    name: str
    image_file: str


class MooncellServantCatalogSync:
    """Cache public Mooncell icon references for local visual matching.

    The source images are never sent the user's account data.  This component
    merely downloads references and records candidate names for review.
    """

    def __init__(self, catalog_dir: Path, mooncell: MooncellClient | None = None) -> None:
        self.catalog_dir = catalog_dir
        self.mooncell = mooncell or MooncellClient(timeout=20)

    @property
    def metadata_path(self) -> Path:
        return self.catalog_dir / "mooncell-servants.json"

    def references(self) -> tuple[ServantReference, ...]:
        try:
            raw = json.loads(self.metadata_path.read_text(encoding="utf-8"))
            return tuple(ServantReference(**item) for item in raw.get("servants", []))
        except (OSError, TypeError, ValueError):
            return ()

    def names(self) -> dict[str, str]:
        return {item.id: item.name for item in self.references()}

    def sync(
        self,
        *,
        limit: int | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[ServantReference, ...]:
        records = self._template_records()
        if limit is not None:
            records = records[:limit]
        self.catalog_dir.mkdir(parents=True, exist_ok=True)
        ready: list[ServantReference] = []
        for index, reference in enumerate(records, 1):
            output = self.catalog_dir / reference.image_file
            if not output.exists():
                image = self._image_for(reference.id)
                if image is None or not cv2.imwrite(str(output), image):
                    raise MooncellError(f"could not store portrait reference: {reference.id}")
            ready.append(reference)
            if progress:
                progress(index, len(records), reference.name)
        self.metadata_path.write_text(
            json.dumps({"schema_version": 1, "servants": [asdict(item) for item in ready]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return tuple(ready)

    def _template_records(self) -> list[ServantReference]:
        continuation: str | None = None
        template_titles: list[str] = []
        while True:
            parameters: dict[str, object] = {
                "action": "query",
                "list": "categorymembers",
                "cmtitle": _CATEGORY,
                "cmnamespace": 10,
                "cmtype": "page",
                "cmlimit": 200,
            }
            if continuation:
                parameters["cmcontinue"] = continuation
            data = self.mooncell._get(parameters)
            template_titles.extend(
                str(member["title"])
                for member in data.get("query", {}).get("categorymembers", [])
            )
            continuation = data.get("continue", {}).get("cmcontinue")
            if not continuation:
                break

        found: dict[str, ServantReference] = {}
        # MediaWiki limits titles per request.  Keeping batches modest also
        # makes partial network failures retryable at the GUI layer.
        for start in range(0, len(template_titles), 40):
            data = self.mooncell._get(
                {
                    "action": "query",
                    "titles": "|".join(template_titles[start : start + 40]),
                    "prop": "revisions",
                    "rvprop": "content",
                    "rvslots": "main",
                }
            )
            for page in data.get("query", {}).get("pages", []):
                revision = (page.get("revisions") or [{}])[0]
                text = revision.get("slots", {}).get("main", {}).get("content", "")
                match = _ICON.search(str(text))
                if match is None:
                    continue
                servant_id = match["id"].zfill(3)
                found[servant_id] = ServantReference(
                    servant_id, match["name"].strip(), f"{servant_id}.png"
                )
        return [found[key] for key in sorted(found, key=int)]

    def _image_for(self, servant_id: str) -> np.ndarray | None:
        data = self.mooncell._get(
            {
                "action": "query",
                "titles": f"File:Servant{servant_id}.jpg",
                "prop": "imageinfo",
                "iiprop": "url",
                "iiurlwidth": 180,
            }
        )
        pages = data.get("query", {}).get("pages", [])
        info = (pages[0].get("imageinfo") or [{}])[0] if pages else {}
        url = info.get("thumburl") or info.get("url")
        if not url:
            return None
        return cv2.imdecode(
            np.frombuffer(self.mooncell.download_bytes(str(url)), dtype=np.uint8), cv2.IMREAD_COLOR
        )
