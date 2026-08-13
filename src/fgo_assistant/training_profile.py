"""A conservative, local view of the account data used by cultivation planning.

The roster scanner, skill scanner and their review queues are intentionally
separate.  This module is the one place where their *confirmed* results are
merged.  Missing values stay ``None``: planning must never silently invent a
servant's level or skill level.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .skill_training_scan import SkillTrainingSnapshot


@dataclass(frozen=True)
class TrainingServant:
    servant_id: str
    name: str
    portrait: Path | None
    level: int | None = None
    max_level: int | None = None
    ascension: int | None = None
    skills: tuple[int | None, ...] = (None, None, None)
    append_skills: tuple[int | None, ...] = (None, None, None, None, None)


def _json(path: Path, default: object) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return default


def _catalog(path: Path) -> dict[str, tuple[str, Path | None]]:
    raw = _json(path / "mooncell-servants.json", {})
    result: dict[str, tuple[str, Path]] = {}
    if not isinstance(raw, dict):
        return result
    for item in raw.get("servants", []):
        if not isinstance(item, dict) or not item.get("id") or not item.get("name"):
            continue
        servant_id = str(item["id"])
        image = path / str(item.get("image_file", f"{servant_id}.png"))
        result[servant_id] = (str(item["name"]), image if image.exists() else None)
    return result


def _confirmed_roster(project_root: Path) -> dict[str, tuple[int | None, int | None]]:
    root = project_root / ".fgo-assistant"
    snapshot = _json(root / "account-snapshot.json", {})
    result: dict[str, tuple[int | None, int | None]] = {}
    if isinstance(snapshot, dict):
        result.update({str(item): (None, None) for item in snapshot.get("identified_servants", []) if item})
        for hit in snapshot.get("hits", []):
            if isinstance(hit, dict) and hit.get("servant_id"):
                result[str(hit["servant_id"])] = (
                    int(hit["current_level"]) if isinstance(hit.get("current_level"), int) else None,
                    int(hit["max_level"]) if isinstance(hit.get("max_level"), int) else None,
                )
    confirmations = _json(root / "roster-review" / "confirmations.json", {})
    if isinstance(confirmations, dict):
        for item in confirmations.values():
            if item:
                result.setdefault(str(item), (None, None))
    progress = _json(root / "roster-review" / "progress.json", {})
    if isinstance(progress, dict) and isinstance(confirmations, dict):
        for fingerprint, servant_id in confirmations.items():
            item = progress.get(fingerprint)
            if isinstance(item, dict):
                current, maximum = item.get("current_level"), item.get("max_level")
                if isinstance(current, int) and isinstance(maximum, int):
                    result[str(servant_id)] = (current, maximum)
    return result


def ascension_from_level_cap(level: int | None, maximum: int | None) -> int | None:
    """Infer the visible FGO ascension stage from the level cap, not XP.

    Level caps differ by rarity, but final ascension always has a cap of at
    least 60 (or its grailed cap is above 100).  Earlier-stage caps are below
    60; this is deliberately only used for that safe distinction.
    """

    if maximum is None or level is None or level > maximum:
        return None
    if maximum >= 60:
        return 4
    if maximum >= 50:
        return 3
    if maximum >= 40:
        return 2
    if maximum >= 30:
        return 1
    return 0


def _skill_data(project_root: Path, kind: str) -> dict[str, tuple[int | None, ...]]:
    root = project_root / ".fgo-assistant"
    result: dict[str, tuple[int | None, ...]] = {}
    path = root / f"{kind}-training-snapshot.json"
    if path.exists():
        try:
            snapshot = SkillTrainingSnapshot.load(path)
            for hit in snapshot.hits:
                if hit.servant_id and hit.levels is not None and not hit.temporary:
                    result[hit.servant_id] = hit.levels
        except (OSError, TypeError, ValueError, KeyError):
            pass
    confirmations = _json(root / "skill-training-review" / "confirmations.json", {})
    if isinstance(confirmations, dict):
        for item in confirmations.values():
            if not isinstance(item, dict) or item.get("temporary"):
                continue
            servant_id, levels = item.get("servant_id"), item.get("levels")
            if servant_id and isinstance(levels, list):
                result[str(servant_id)] = tuple(
                    int(value) if isinstance(value, int) else None for value in levels
                )
    return result


def load_training_servants(project_root: Path, catalog_dir: Path) -> list[TrainingServant]:
    """Load confirmed servants and only the progression values actually scanned."""

    catalog = _catalog(catalog_dir)
    skill_levels = _skill_data(project_root, "skills")
    append_levels = _skill_data(project_root, "append")
    roster = _confirmed_roster(project_root)
    owned = set(roster) | set(skill_levels) | set(append_levels)
    result: list[TrainingServant] = []
    for servant_id in owned:
        if servant_id not in catalog:
            continue
        name, portrait = catalog[servant_id]
        level, maximum = roster.get(servant_id, (None, None))
        result.append(
            TrainingServant(
                servant_id=servant_id,
                name=name,
                portrait=portrait,
                level=level,
                max_level=maximum,
                ascension=ascension_from_level_cap(level, maximum),
                skills=skill_levels.get(servant_id, (None, None, None)),
                append_skills=append_levels.get(servant_id, (None, None, None, None, None)),
            )
        )
    return sorted(result, key=lambda item: item.name)
