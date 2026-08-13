"""Persistent review and manual-count queue for uncertain inventory materials."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from .material_scan import MaterialHit


@dataclass(frozen=True)
class MaterialReviewItem:
    fingerprint: str
    icon_file: str
    candidate_material: str | None
    icon_confidence: float
    quantity: int | None
    quantity_confidence: float


class MaterialReviewStore:
    def __init__(self, review_dir: Path) -> None:
        self.review_dir = review_dir
        self.queue_path = review_dir / "pending.json"
        self.confirmations_path = review_dir / "confirmations.json"

    def pending(self) -> list[MaterialReviewItem]:
        try:
            return [MaterialReviewItem(**item) for item in json.loads(self.queue_path.read_text(encoding="utf-8")).get("items", [])]
        except (OSError, ValueError, TypeError):
            return []

    def queue_hits(self, hits: Iterable[MaterialHit]) -> list[MaterialReviewItem]:
        self.review_dir.mkdir(parents=True, exist_ok=True)
        items: dict[str, MaterialReviewItem] = {}
        for hit in hits:
            icon_file = f"icons/{hit.fingerprint}.png"
            path = self.review_dir / icon_file
            if not path.exists():
                continue
            if hit.material is None or hit.quantity is None:
                items[hit.fingerprint] = MaterialReviewItem(hit.fingerprint, icon_file, hit.candidate_material, round(hit.icon_confidence,4), hit.quantity, round(hit.quantity_confidence,4))
        result = list(items.values())
        self._write(result)
        return result

    def confirm(
        self, fingerprint: str, material: str, quantity: int, *, allowed_materials: set[str] | None = None
    ) -> list[MaterialReviewItem]:
        if allowed_materials is not None and material not in allowed_materials:
            raise ValueError("材料名称不在当前 Mooncell 材料数据库中。")
        try:
            data = json.loads(self.confirmations_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            data = {}
        data[fingerprint] = {"material": material, "quantity": quantity}
        self.review_dir.mkdir(parents=True, exist_ok=True)
        self.confirmations_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        remaining = [item for item in self.pending() if item.fingerprint != fingerprint]
        self._write(remaining)
        return remaining

    def _write(self, items: list[MaterialReviewItem]) -> None:
        self.review_dir.mkdir(parents=True, exist_ok=True)
        self.queue_path.write_text(json.dumps({"schema_version":1,"items":[asdict(x) for x in items]},ensure_ascii=False,indent=2),encoding="utf-8")
