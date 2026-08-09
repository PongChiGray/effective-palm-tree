from fgo_assistant.planner import TeamPlanner, class_multiplier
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


def test_rank_prefers_matching_classes() -> None:
    quest = Quest(
        "q", "test", (
            EnemyWave((30000,), ClassName.SABER),
            EnemyWave((30000,), ClassName.LANCER),
            EnemyWave((30000,), ClassName.CASTER),
        )
    )
    roster = [servant("archer", ClassName.ARCHER), servant("saber", ClassName.SABER), servant("rider", ClassName.RIDER)]
    result = TeamPlanner().rank(roster, quest)
    assert result
    assert all(estimate.clears for estimate in result[0].wave_estimates)
