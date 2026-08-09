from __future__ import annotations

from itertools import combinations

from .types import ClassName, DamageEstimate, EnemyWave, Quest, Servant, TeamCandidate


ADVANTAGE: dict[ClassName, set[ClassName]] = {
    ClassName.SABER: {ClassName.LANCER},
    ClassName.ARCHER: {ClassName.SABER},
    ClassName.LANCER: {ClassName.ARCHER},
    ClassName.RIDER: {ClassName.CASTER},
    ClassName.CASTER: {ClassName.ASSASSIN},
    ClassName.ASSASSIN: {ClassName.RIDER},
    ClassName.BERSERKER: {
        ClassName.SABER,
        ClassName.ARCHER,
        ClassName.LANCER,
        ClassName.RIDER,
        ClassName.CASTER,
        ClassName.ASSASSIN,
    },
    ClassName.FOREIGNER: {ClassName.BERSERKER},
    ClassName.AVENGER: {ClassName.RULER},
    ClassName.MOON_CANCER: {ClassName.AVENGER},
    ClassName.ALTER_EGO: {ClassName.RIDER, ClassName.CASTER, ClassName.ASSASSIN},
    ClassName.PRETENDER: {ClassName.ARCHER, ClassName.LANCER, ClassName.SABER},
}


def class_multiplier(attacker: ClassName, defender: ClassName) -> float:
    if defender in ADVANTAGE.get(attacker, set()):
        return 2.0
    if attacker in ADVANTAGE.get(defender, set()):
        return 0.5
    return 1.0


class TeamPlanner:
    """Conservative NP damage screening, not a substitute for in-game verification."""

    RANDOM_RANGE = (0.9, 1.0, 1.1)

    @staticmethod
    def estimate_np(servant: Servant, wave: EnemyWave) -> DamageEstimate:
        buffs = servant.buffs
        # FGO's base attack coefficient is 0.23. Attribute, passive, defense,
        # overcharge, trait and event bonuses are intentionally inputs outside this
        # generic screening model and must be added to a recipe when relevant.
        base = (
            servant.attack
            * 0.23
            * servant.noble_phantasm_multiplier
            * class_multiplier(servant.class_name, wave.class_name)
            * (1 + buffs.attack)
            * (1 + buffs.card)
            * (1 + buffs.np_damage)
            * (1 + buffs.special)
        )
        target = max(wave.hp)
        minimum, expected, maximum = (round(base * random) for random in TeamPlanner.RANDOM_RANGE)
        return DamageEstimate(minimum, expected, maximum, target, minimum >= target)

    def rank(self, roster: list[Servant], quest: Quest, limit: int = 10) -> list[TeamCandidate]:
        aoe = [servant for servant in roster if servant.aoe and servant.np_charge + servant.starting_np >= 100]
        if len(aoe) < min(3, len(quest.waves)):
            return []
        candidates: list[TeamCandidate] = []
        for team in combinations(aoe, min(3, len(quest.waves))):
            estimates = tuple(self.estimate_np(team[index], wave) for index, wave in enumerate(quest.waves))
            clear_count = sum(estimate.clears for estimate in estimates)
            if clear_count != len(estimates):
                continue
            margin = sum(estimate.minimum - estimate.target_hp for estimate in estimates)
            reasons = tuple(
                f"W{index + 1}：{estimate.minimum:,}–{estimate.maximum:,} / {estimate.target_hp:,}"
                for index, estimate in enumerate(estimates)
            )
            candidates.append(
                TeamCandidate(
                    servants=team,
                    wave_estimates=estimates,
                    score=clear_count * 1_000_000 + margin,
                    reasons=reasons,
                )
            )
        return sorted(candidates, key=lambda candidate: candidate.score, reverse=True)[:limit]
