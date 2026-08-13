from fgo_assistant.planner import TeamPlanner, attribute_multiplier, class_multiplier
from fgo_assistant.types import Buffs, ClassName, EnemyWave, Quest, Servant


def servant(identifier: str, class_name: ClassName) -> Servant:
    return Servant(
        id=identifier,
        name=identifier,
        class_name=class_name,
        attack=12000,
        noble_phantasm_multiplier=6,
        np_charge=100,
        buffs=Buffs(attack=0.2, card=0.3, np_damage=0.2),
    )


def test_class_advantage() -> None:
    assert class_multiplier(ClassName.ARCHER, ClassName.SABER) == 2
    assert class_multiplier(ClassName.ARCHER, ClassName.LANCER) == 0.5
    assert class_multiplier(ClassName.BERSERKER, ClassName.SABER) == 1.5
    assert class_multiplier(ClassName.BERSERKER, ClassName.FOREIGNER) == 0.5
    assert class_multiplier(ClassName.SABER, ClassName.BERSERKER) == 2
    assert class_multiplier(ClassName.ALTER_EGO, ClassName.RIDER) == 1.5
    assert class_multiplier(ClassName.PRETENDER, ClassName.SABER) == 1.5
    assert class_multiplier(ClassName.ARCHER, ClassName.RULER) == 0.5


def test_attribute_triangle_is_distinct_from_alignment_and_traits() -> None:
    assert attribute_multiplier("sky", "earth") == 1.1
    assert attribute_multiplier("earth", "man") == 1.1
    assert attribute_multiplier("man", "sky") == 1.1
    assert attribute_multiplier("sky", "man") == 0.9
    assert attribute_multiplier("star", "earth") == 1.0


def test_damage_screening_includes_ce_attack_and_enemy_resistance() -> None:
    attacker = servant("archer", ClassName.ARCHER)
    normal = TeamPlanner.estimate_np(attacker, EnemyWave((1,), ClassName.SABER))
    attacker.craft_essence_attack = 2000
    boosted = TeamPlanner.estimate_np(attacker, EnemyWave((1,), ClassName.SABER))
    resisted = TeamPlanner.estimate_np(
        attacker, EnemyWave((1,), ClassName.SABER, defense=0.5)
    )
    assert boosted.minimum > normal.minimum
    assert resisted.minimum < boosted.minimum


def test_rank_prefers_matching_classes() -> None:
    quest = Quest(
        "q",
        "test",
        (
            EnemyWave((30000,), ClassName.SABER),
            EnemyWave((30000,), ClassName.LANCER),
            EnemyWave((30000,), ClassName.CASTER),
        ),
    )
    roster = [
        servant("archer", ClassName.ARCHER),
        servant("saber", ClassName.SABER),
        servant("rider", ClassName.RIDER),
    ]
    result = TeamPlanner().rank(roster, quest)
    assert result
    assert all(estimate.clears for estimate in result[0].wave_estimates)
