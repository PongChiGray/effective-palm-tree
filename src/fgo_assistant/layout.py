from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .types import Point


@dataclass
class BattleLayout:
    """Normalized FGO landscape layout. Calibrate against your own MuMu screenshot."""

    attack: Point = field(default_factory=lambda: Point(0.907, 0.886))
    next_button: Point = field(default_factory=lambda: Point(0.891, 0.886))
    skip_confirm: Point = field(default_factory=lambda: Point(0.708, 0.634))
    servant_skill_rows: tuple[tuple[Point, Point, Point], ...] = (
        (Point(0.135, 0.582), Point(0.198, 0.582), Point(0.261, 0.582)),
        (Point(0.385, 0.582), Point(0.448, 0.582), Point(0.511, 0.582)),
        (Point(0.636, 0.582), Point(0.699, 0.582), Point(0.762, 0.582)),
    )
    master_skills: tuple[Point, Point, Point] = (
        Point(0.043, 0.575),
        Point(0.078, 0.575),
        Point(0.112, 0.575),
    )
    target_portraits: tuple[Point, Point, Point] = (
        Point(0.257, 0.440),
        Point(0.500, 0.440),
        Point(0.744, 0.440),
    )
    enemy_targets: tuple[Point, Point, Point] = (
        Point(0.255, 0.215),
        Point(0.500, 0.215),
        Point(0.745, 0.215),
    )
    choice_buttons: tuple[Point, Point, Point] = (
        Point(0.310, 0.620),
        Point(0.500, 0.620),
        Point(0.690, 0.620),
    )
    noble_phantasms: tuple[Point, Point, Point] = (
        Point(0.315, 0.470),
        Point(0.500, 0.470),
        Point(0.685, 0.470),
    )
    cards: tuple[Point, Point, Point, Point, Point] = (
        Point(0.107, 0.797),
        Point(0.303, 0.797),
        Point(0.500, 0.797),
        Point(0.697, 0.797),
        Point(0.893, 0.797),
    )
    card_color_sample_y: float = 0.715
    card_color_sample_width: float = 0.050
    card_color_sample_height: float = 0.060
    change_member: Point = field(default_factory=lambda: Point(0.077, 0.574))
    order_change_confirm: Point = field(default_factory=lambda: Point(0.892, 0.883))

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> BattleLayout:
        if not value:
            return cls()

        def point(raw: Any) -> Point:
            return Point(float(raw[0]), float(raw[1]))

        copied = dict(value)
        for name in (
            "attack",
            "next_button",
            "skip_confirm",
            "change_member",
            "order_change_confirm",
        ):
            if name in copied:
                copied[name] = point(copied[name])
        for name in (
            "servant_skill_rows",
            "master_skills",
            "target_portraits",
            "enemy_targets",
            "choice_buttons",
            "noble_phantasms",
            "cards",
        ):
            if name not in copied:
                continue
            raw = copied[name]
            if name == "servant_skill_rows":
                copied[name] = tuple(tuple(point(item) for item in row) for row in raw)
            else:
                copied[name] = tuple(point(item) for item in raw)
        return cls(**copied)
