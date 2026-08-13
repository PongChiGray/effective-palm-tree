from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class CardColor(str, Enum):
    QUICK = "quick"
    ARTS = "arts"
    BUSTER = "buster"
    UNKNOWN = "unknown"


class ClassName(str, Enum):
    SABER = "saber"
    ARCHER = "archer"
    LANCER = "lancer"
    RIDER = "rider"
    CASTER = "caster"
    ASSASSIN = "assassin"
    BERSERKER = "berserker"
    RULER = "ruler"
    AVENGER = "avenger"
    MOON_CANCER = "moon_cancer"
    ALTER_EGO = "alter_ego"
    FOREIGNER = "foreigner"
    PRETENDER = "pretender"
    SHIELDER = "shielder"
    BEAST = "beast"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Point:
    """Coordinate expressed as a fraction of screenshot width and height."""

    x: float
    y: float

    def pixels(self, width: int, height: int) -> tuple[int, int]:
        return round(self.x * width), round(self.y * height)


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    def pixels(self, image_width: int, image_height: int) -> tuple[int, int, int, int]:
        return (
            round(self.x * image_width),
            round(self.y * image_height),
            round(self.width * image_width),
            round(self.height * image_height),
        )


@dataclass
class Buffs:
    attack: float = 0.0
    card: float = 0.0
    np_damage: float = 0.0
    special: float = 0.0

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> Buffs:
        return cls(**(value or {}))


@dataclass
class Servant:
    id: str
    name: str
    class_name: ClassName
    attack: int
    noble_phantasm_multiplier: float
    attribute: str = "man"
    craft_essence_attack: int = 0
    event_damage_multiplier: float = 1.0
    np_charge: int = 0
    starting_np: int = 0
    aoe: bool = True
    buffs: Buffs = field(default_factory=Buffs)
    tags: set[str] = field(default_factory=set)
    notes: str = ""

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Servant:
        copied = dict(value)
        copied["class_name"] = ClassName(copied["class_name"])
        copied["buffs"] = Buffs.from_dict(copied.get("buffs"))
        copied["tags"] = set(copied.get("tags", []))
        return cls(**copied)


@dataclass(frozen=True)
class EnemyWave:
    hp: tuple[int, ...]
    class_name: ClassName
    attribute: str = "man"
    defense: float = 0.0
    card_resistance: float = 0.0
    np_resistance: float = 0.0
    special_resistance: float = 0.0
    damage_received_multiplier: float = 1.0

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> EnemyWave:
        return cls(
            hp=tuple(value["hp"]),
            class_name=ClassName(value.get("class_name", "unknown")),
            attribute=value.get("attribute", "man"),
            defense=float(value.get("defense", 0.0)),
            card_resistance=float(value.get("card_resistance", 0.0)),
            np_resistance=float(value.get("np_resistance", 0.0)),
            special_resistance=float(value.get("special_resistance", 0.0)),
            damage_received_multiplier=float(value.get("damage_received_multiplier", 1.0)),
        )


@dataclass(frozen=True)
class Quest:
    id: str
    name: str
    waves: tuple[EnemyWave, ...]

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Quest:
        return cls(
            id=value["id"],
            name=value["name"],
            waves=tuple(EnemyWave.from_dict(wave) for wave in value["waves"]),
        )


@dataclass(frozen=True)
class CardDetection:
    index: int
    color: CardColor
    confidence: float


@dataclass(frozen=True)
class CardRequest:
    mode: str = "buster"
    preferred: tuple[CardColor, ...] = ()
    count: int = 3


@dataclass(frozen=True)
class DamageEstimate:
    minimum: int
    expected: int
    maximum: int
    target_hp: int
    clears: bool


@dataclass(frozen=True)
class TeamCandidate:
    servants: tuple[Servant, ...]
    wave_estimates: tuple[DamageEstimate, ...]
    score: float
    reasons: tuple[str, ...]
