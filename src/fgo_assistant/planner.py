from __future__ import annotations

from itertools import combinations

from .types import ClassName, DamageEstimate, EnemyWave, Quest, Servant, TeamCandidate

FULL_ADVANTAGE: dict[ClassName, set[ClassName]] = {
    ClassName.SABER: {ClassName.LANCER},
    ClassName.ARCHER: {ClassName.SABER},
    ClassName.LANCER: {ClassName.ARCHER},
    ClassName.RIDER: {ClassName.CASTER},
    ClassName.CASTER: {ClassName.ASSASSIN},
    ClassName.ASSASSIN: {ClassName.RIDER},
    ClassName.AVENGER: {ClassName.RULER},
    ClassName.RULER: {ClassName.MOON_CANCER},
    ClassName.MOON_CANCER: {ClassName.AVENGER},
    ClassName.ALTER_EGO: {ClassName.FOREIGNER},
    ClassName.FOREIGNER: {ClassName.BERSERKER, ClassName.PRETENDER},
    ClassName.PRETENDER: {ClassName.ALTER_EGO},
}

PARTIAL_ADVANTAGE: dict[ClassName, set[ClassName]] = {
    ClassName.ALTER_EGO: {ClassName.RIDER, ClassName.CASTER, ClassName.ASSASSIN},
    ClassName.PRETENDER: {ClassName.SABER, ClassName.ARCHER, ClassName.LANCER},
}

STANDARD_CLASSES = {
    ClassName.SABER,
    ClassName.ARCHER,
    ClassName.LANCER,
    ClassName.RIDER,
    ClassName.CASTER,
    ClassName.ASSASSIN,
}

CLASS_ATTACK_COEFFICIENT: dict[ClassName, float] = {
    ClassName.ARCHER: 0.95,
    ClassName.LANCER: 1.05,
    ClassName.CASTER: 0.90,
    ClassName.ASSASSIN: 0.90,
    ClassName.BERSERKER: 1.10,
    ClassName.RULER: 1.10,
    ClassName.AVENGER: 1.10,
}

ATTRIBUTE_ADVANTAGE = {"sky": "earth", "earth": "man", "man": "sky"}


def class_multiplier(attacker: ClassName, defender: ClassName) -> float:
    if ClassName.UNKNOWN in {attacker, defender} or ClassName.BEAST in {attacker, defender}:
        return 1.0
    if attacker == ClassName.SHIELDER or defender == ClassName.SHIELDER:
        return 1.0
    if attacker == ClassName.BERSERKER:
        if defender == ClassName.FOREIGNER:
            return 0.5
        return 1.5
    if defender == ClassName.BERSERKER:
        return 2.0
    if attacker in STANDARD_CLASSES and defender == ClassName.RULER:
        return 0.5
    if defender in FULL_ADVANTAGE.get(attacker, set()):
        return 2.0
    if attacker in FULL_ADVANTAGE.get(defender, set()):
        return 0.5
    if defender in PARTIAL_ADVANTAGE.get(attacker, set()):
        return 1.5
    if attacker == ClassName.ALTER_EGO and defender in {
        ClassName.SABER,
        ClassName.ARCHER,
        ClassName.LANCER,
    }:
        return 0.5
    if attacker == ClassName.PRETENDER and defender in {
        ClassName.RIDER,
        ClassName.CASTER,
        ClassName.ASSASSIN,
    }:
        return 0.5
    return 1.0


def attribute_multiplier(attacker: str, defender: str) -> float:
    attacker_key = attacker.strip().lower()
    defender_key = defender.strip().lower()
    if ATTRIBUTE_ADVANTAGE.get(attacker_key) == defender_key:
        return 1.1
    if ATTRIBUTE_ADVANTAGE.get(defender_key) == attacker_key:
        return 0.9
    return 1.0


class TeamPlanner:
    """Conservative NP damage screening, not a substitute for in-game verification.

    Command Codes are deliberately excluded from damage and ranking. Their small,
    card-specific contribution is not worth making ordinary planning depend on a
    per-card scan; functional effects remain mechanics guards elsewhere.
    """

    RANDOM_RANGE = (0.900, 0.9995, 1.099)

    @staticmethod
    def estimate_np(servant: Servant, wave: EnemyWave) -> DamageEstimate:
        buffs = servant.buffs
        # This remains a screening model, but its lower bound includes the exact
        # damage random range, class attack coefficient, attribute triangle and
        # explicitly supplied enemy resistance/event modifiers.
        attack_group = max(0.0, 1 + buffs.attack - wave.defense)
        card_group = max(0.0, 1 + buffs.card - wave.card_resistance)
        np_group = max(0.0, 1 + buffs.np_damage - wave.np_resistance)
        special_group = max(0.0, 1 + buffs.special - wave.special_resistance)
        base = (
            (servant.attack + servant.craft_essence_attack)
            * 0.23
            * servant.noble_phantasm_multiplier
            * CLASS_ATTACK_COEFFICIENT.get(servant.class_name, 1.0)
            * class_multiplier(servant.class_name, wave.class_name)
            * attribute_multiplier(servant.attribute, wave.attribute)
            * attack_group
            * card_group
            * np_group
            * special_group
            * servant.event_damage_multiplier
            * wave.damage_received_multiplier
        )
        target = max(wave.hp)
        minimum, expected, maximum = (round(base * random) for random in TeamPlanner.RANDOM_RANGE)
        return DamageEstimate(minimum, expected, maximum, target, minimum >= target)

    def rank(self, roster: list[Servant], quest: Quest, limit: int = 10) -> list[TeamCandidate]:
        aoe = [
            servant
            for servant in roster
            if servant.aoe and servant.np_charge + servant.starting_np >= 100
        ]
        if len(aoe) < min(3, len(quest.waves)):
            return []
        candidates: list[TeamCandidate] = []
        for team in combinations(aoe, min(3, len(quest.waves))):
            estimates = tuple(
                self.estimate_np(team[index], wave) for index, wave in enumerate(quest.waves)
            )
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
