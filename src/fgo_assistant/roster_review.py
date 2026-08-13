"""Persistent, in-window review queue for uncertain roster matches."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from .account_scan import RosterHit


@dataclass(frozen=True)
class ReviewItem:
    fingerprint: str
    image_file: str
    candidate_id: str | None
    confidence: float
    current_level: int | None = None
    max_level: int | None = None
    level_confidence: float = 0.0


class RosterReviewStore:
    def __init__(self, review_dir: Path) -> None:
        self.review_dir = review_dir
        self.queue_path = review_dir / "pending.json"
        self.confirmations_path = review_dir / "confirmations.json"

    def pending(self) -> list[ReviewItem]:
        try:
            raw = json.loads(self.queue_path.read_text(encoding="utf-8"))
            return [ReviewItem(**item) for item in raw.get("items", [])]
        except (OSError, TypeError, ValueError):
            return []

    def confirmations(self) -> dict[str, str]:
        try:
            return {str(key): str(value) for key, value in json.loads(self.confirmations_path.read_text(encoding="utf-8")).items()}
        except (OSError, TypeError, ValueError):
            return {}

    def progress(self) -> dict[str, dict[str, int]]:
        try:
            raw = json.loads((self.review_dir / "progress.json").read_text(encoding="utf-8"))
            return {
                str(key): {"current_level": int(value["current_level"]), "max_level": int(value["max_level"])}
                for key, value in raw.items()
                if isinstance(value, dict)
            }
        except (OSError, TypeError, ValueError, KeyError):
            return {}

    def queue_hits(self, hits: Iterable[RosterHit]) -> list[ReviewItem]:
        self.review_dir.mkdir(parents=True, exist_ok=True)
        confirmed = self.confirmations()
        items: dict[str, ReviewItem] = {item.fingerprint: item for item in self.pending()}
        for hit in hits:
            # Level reading is independently reviewable.  A known portrait with
            # an unreadable level must remain in the queue until its card value
            # is confirmed, otherwise cultivation would silently lose it.
            needs_level = hit.current_level is None or hit.max_level is None
            if (hit.servant_id is not None or hit.fingerprint in confirmed) and not needs_level:
                items.pop(hit.fingerprint, None)
                continue
            image_file = f"portraits/{hit.fingerprint}.png"
            if not (self.review_dir / image_file).exists() and hit.servant_id is not None:
                # The regular scanner only saves portraits when identity is
                # uncertain.  Reuse the Mooncell ID to show a useful card while
                # the level strip itself is awaiting confirmation.
                image_file = ""
            if image_file and not (self.review_dir / image_file).exists():
                continue
            items[hit.fingerprint] = ReviewItem(
                hit.fingerprint, image_file, hit.candidate_id, round(hit.confidence, 4),
                hit.current_level, hit.max_level, round(hit.level_confidence, 4),
            )
        result = sorted(items.values(), key=lambda item: item.confidence)
        self._write_queue(result)
        return result

    def confirm(self, fingerprint: str, servant_id: str) -> list[ReviewItem]:
        confirmations = self.confirmations()
        confirmations[fingerprint] = servant_id
        self.review_dir.mkdir(parents=True, exist_ok=True)
        self.confirmations_path.write_text(
            json.dumps(confirmations, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        # A user-confirmed emulator crop is a better reference for future
        # scans than a differently framed wiki icon.  Keep it in a dedicated
        # local learned catalogue, keyed by servant id and fingerprint.
        source = self.review_dir / "portraits" / f"{fingerprint}.png"
        learned = self.review_dir / "confirmed" / servant_id / f"{fingerprint}.png"
        if source.exists():
            learned.parent.mkdir(parents=True, exist_ok=True)
            learned.write_bytes(source.read_bytes())
        remaining = [item for item in self.pending() if item.fingerprint != fingerprint]
        self._write_queue(remaining)
        return remaining

    def confirm_progress(self, fingerprint: str, current_level: int, max_level: int) -> None:
        if current_level < 1 or max_level < current_level or max_level > 120:
            raise ValueError("等级必须为 1–120，且当前等级不能大于等级上限。")
        progress = self.progress()
        progress[fingerprint] = {"current_level": current_level, "max_level": max_level}
        self.review_dir.mkdir(parents=True, exist_ok=True)
        (self.review_dir / "progress.json").write_text(
            json.dumps(progress, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def discard_pending_images(self) -> int:
        """Remove only unconfirmed review crops from an invalid scan run."""
        removed = 0
        for path in (self.review_dir / "portraits").glob("*.png"):
            path.unlink()
            removed += 1
        self._write_queue([])
        return removed

    def _write_queue(self, items: list[ReviewItem]) -> None:
        self.review_dir.mkdir(parents=True, exist_ok=True)
        self.queue_path.write_text(
            json.dumps({"schema_version": 1, "items": [asdict(item) for item in items]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
