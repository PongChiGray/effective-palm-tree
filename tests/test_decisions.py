from fgo_assistant.decisions import StoryAdvisor, StoryOption
from fgo_assistant.types import Buffs, ClassName, EnemyWave, Quest, Servant


def test_story_advisor_prefers_the_route_the_roster_can_clear() -> None:
    archer = Servant(
        id="archer",
        name="archer",
        class_name=ClassName.ARCHER,
        attack=20000,
        noble_phantasm_multiplier=8,
        np_charge=100,
        buffs=Buffs(attack=1, card=0.5, np_damage=0.5),
    )
    unavailable_route = Quest(
        "rider-route", "rider route", (EnemyWave((300000,), ClassName.RIDER),)
    )
    clear_route = Quest("saber-route", "saber route", (EnemyWave((100000,), ClassName.SABER),))
    advice = StoryAdvisor().recommend(
        [
            StoryOption("rider", "Rider option", unavailable_route, "rider page"),
            StoryOption("saber", "Saber option", clear_route, "saber page"),
        ],
        [archer],
    )
    assert advice[0].option.id == "saber"
    assert advice[0].candidate is not None
