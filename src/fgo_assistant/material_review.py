"""Persistent review and manual-count queue for uncertain inventory materials."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np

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
        self._learn_icon_sample(fingerprint, material)
        self._learn_number_samples(fingerprint, quantity)
        remaining = [item for item in self.pending() if item.fingerprint != fingerprint]
        self._write(remaining)
        return remaining

    def _learn_icon_sample(self, fingerprint: str, material: str) -> None:
        """Persist one canonical confirmed in-game icon per material.

        More captures of the same material do not improve the catalogue enough
        to justify duplicate entries.  The first confirmed full icon is kept;
        later confirmations still update the inventory count, but not the
        reference library.
        """
        source = self.review_dir / "icons" / f"{fingerprint}.png"
        image = cv2.imdecode(np.fromfile(source, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return
        safe_key = __import__("hashlib").sha256(material.encode("utf-8")).hexdigest()[:16]
        manifest_path = self.review_dir / "confirmed" / "catalog.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            manifest = {"schema_version": 1, "samples": []}
        samples = [entry for entry in manifest.get("samples", []) if isinstance(entry, dict)]
        if any(entry.get("material") == material for entry in samples):
            return
        destination = self.review_dir / "confirmed" / safe_key / f"{fingerprint}.png"
        destination.parent.mkdir(parents=True, exist_ok=True)
        cv2.imencode(".png", image)[1].tofile(str(destination))
        relative = destination.relative_to(self.review_dir).as_posix()
        entry = {"material": material, "sample": relative}
        samples.append(entry)
        manifest["schema_version"] = 1
        manifest["samples"] = samples
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    def migrate_confirmed_icons(self) -> int:
        """Backfill samples made before confirmation became a learning action."""
        try:
            confirmations = json.loads(self.confirmations_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return 0
        migrated = 0
        for fingerprint, value in confirmations.items():
            material = value.get("material") if isinstance(value, dict) else None
            if not isinstance(material, str) or not material:
                continue
            destination_root = self.review_dir / "confirmed"
            before = len(list(destination_root.rglob(f"{fingerprint}.png")))
            self._learn_icon_sample(str(fingerprint), material)
            migrated += int(before == 0 and len(list(destination_root.rglob(f"{fingerprint}.png"))) > 0)
        return migrated

    def deduplicate_learned_icons(self) -> int:
        """Keep one canonical learned icon per material and remove the rest."""
        manifest_path = self.review_dir / "confirmed" / "catalog.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return 0
        kept: list[dict[str, str]] = []
        seen: set[str] = set()
        removed = 0
        for entry in manifest.get("samples", []):
            if not isinstance(entry, dict):
                continue
            material, relative = entry.get("material"), entry.get("sample")
            if not isinstance(material, str) or not isinstance(relative, str):
                continue
            if material in seen:
                try:
                    (self.review_dir / relative).unlink(missing_ok=True)
                except OSError:
                    pass
                removed += 1
                continue
            seen.add(material)
            kept.append({"material": material, "sample": relative})
        manifest["schema_version"] = 1
        manifest["samples"] = kept
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return removed

    def _learn_number_samples(self, fingerprint: str, quantity: int) -> None:
        """Extract confirmed FGO count glyphs into the private digit catalogue.

        The review panel already asks the player to verify unreadable counts.
        Reusing that confirmation turns the first few manual entries into a
        local recognition basis; no screenshot is uploaded or shared.
        """
        crop_path = self.review_dir / "numbers" / f"{fingerprint}.png"
        try:
            encoded = np.fromfile(crop_path, dtype=np.uint8)
        except OSError:
            return
        image = cv2.imdecode(encoded, cv2.IMREAD_GRAYSCALE)
        if image is None:
            return
        _, binary = cv2.threshold(image, 155, 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes = sorted(
            (cv2.boundingRect(contour) for contour in contours), key=lambda box: box[0]
        )
        # FGO appends the 人 counter.  Keep only substantial digit-shaped
        # components and discard its small vertical radical and crop border.
        glyphs = [
            (x, y, width, height)
            for x, y, width, height in boxes
            if width >= 7 and height >= max(12, image.shape[0] // 4) and x > image.shape[1] * 0.28
        ]
        text = str(quantity)
        if len(glyphs) != len(text):
            return
        catalog = self.review_dir.parent.parent / "assets" / "digit_catalog"
        catalog.mkdir(parents=True, exist_ok=True)
        for digit, (x, y, width, height) in zip(text, glyphs, strict=True):
            target = catalog / f"{digit}.png"
            if target.exists():
                continue
            glyph = binary[y : y + height, x : x + width]
            cv2.imencode(".png", glyph)[1].tofile(str(target))

    def _write(self, items: list[MaterialReviewItem]) -> None:
        self.review_dir.mkdir(parents=True, exist_ok=True)
        self.queue_path.write_text(json.dumps({"schema_version":1,"items":[asdict(x) for x in items]},ensure_ascii=False,indent=2),encoding="utf-8")
