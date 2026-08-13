from datetime import date
from pathlib import Path

import pytest

from fgo_assistant.mechanics import (
    BattleSnapshot,
    MechanicsEngine,
    MechanicsKnowledgeBase,
    MechanicsValidationError,
    PartyMember,
    SourceReference,
)


def knowledge(*, with_character: bool = True, trigger: str = "observed") -> MechanicsKnowledgeBase:
    characters = []
    if with_character:
        characters.append(
            {
                "id": "piercer",
                "name": "贯通角色",
                "traits": ["servant"],
                "capabilities": [],
                "sources": ["mooncell"],
                "abilities": [
                    {
                        "id": "pierce_skill",
                        "name": "无敌贯通技能",
                        "kind": "skill",
                        "slot": 1,
                        "target": "self",
                        "capabilities": ["ignore_invincible"],
                        "effects": [
                            {
                                "kind": "ignore_invincible",
                                "target": "self",
                                "duration_turns": 1,
                            }
                        ],
                        "sources": ["mooncell"],
                    }
                ],
            }
        )
    return MechanicsKnowledgeBase.from_dict(
        {
            "schema_version": 1,
            "sources": [
                {
                    "id": "mooncell",
                    "title": "状态一览",
                    "url": "https://fgo.wiki/w/status",
                    "authority": "mooncell",
                    "use": "fact",
                },
                {
                    "id": "video",
                    "title": "打法示例",
                    "url": "https://www.bilibili.com/video/test/",
                    "authority": "bilibili",
                    "use": "strategy",
                },
            ],
            "rules": [
                {
                    "id": "invincible",
                    "name": "敌方无敌",
                    "trigger": trigger,
                    "severity": "hard_block",
                    "when": [{"fact": "enemy.statuses", "op": "contains", "value": "invincible"}],
                    "requires_any": ["ignore_invincible"],
                    "counters": [{"capability": "ignore_invincible", "priority": 100}],
                    "sources": ["mooncell", "video"],
                }
            ],
            "characters": characters,
        }
    )


def snapshot(*, party: tuple[PartyMember, ...] = ()) -> BattleSnapshot:
    return BattleSnapshot(
        "observed",
        {
            "enemy.statuses": ["invincible"],
            "party.1.skill.1.available": True,
        },
        party,
    )


def test_blocks_when_party_has_no_countermeasure() -> None:
    report = MechanicsEngine(knowledge(with_character=False)).analyze(snapshot())
    assert report.blocked
    assert "至少需要一种" in report.blockers[0]


def test_character_mechanic_satisfies_rule_and_generates_script_action() -> None:
    report = MechanicsEngine(knowledge()).analyze(snapshot(party=(PartyMember("piercer", 1),)))
    assert not report.blocked
    assert report.actions[0].capability == "ignore_invincible"
    assert report.actions[0].command == "skill 1.1"
    assert any("fgo.wiki" in url for url in report.source_urls)


def test_explicit_skill_unavailable_restores_hard_block() -> None:
    value = snapshot(party=(PartyMember("piercer", 1),)).with_facts(
        {"party.1.skill.1.available": False}
    )
    report = MechanicsEngine(knowledge()).analyze(value)
    assert report.blocked
    assert report.actions == ()


def test_observed_snapshot_evaluates_event_trigger_rules() -> None:
    report = MechanicsEngine(knowledge(trigger="on_break")).analyze(
        snapshot(party=(PartyMember("piercer", 1),))
    )
    assert report.matched_rules == ("invincible",)


def test_bilibili_cannot_be_declared_as_game_fact() -> None:
    with pytest.raises(MechanicsValidationError, match="不能单独定义游戏事实"):
        SourceReference.from_dict(
            {
                "id": "bad",
                "title": "攻略",
                "url": "https://www.bilibili.com/video/test/",
                "authority": "bilibili",
                "use": "fact",
            },
            "source",
        )


def test_hard_block_requires_official_or_mooncell_fact_source() -> None:
    raw = {
        "schema_version": 1,
        "sources": [
            {
                "id": "local",
                "title": "本地猜测",
                "url": "https://example.com/guess",
                "authority": "local",
                "use": "example",
            }
        ],
        "rules": [
            {
                "id": "guess",
                "name": "猜测规则",
                "severity": "hard_block",
                "sources": ["local"],
            }
        ],
        "characters": [],
    }
    with pytest.raises(MechanicsValidationError, match="必须有 official/Mooncell"):
        MechanicsKnowledgeBase.from_dict(raw)


def test_schema_two_requires_dated_cross_checked_bilibili_source() -> None:
    raw = {
        "schema_version": 2,
        "sources": [
            {
                "id": "fact",
                "title": "官方事实",
                "url": "https://example.com/fact",
                "authority": "official",
                "use": "fact",
                "checked_at": "2026-08-10",
                "server": "all",
            },
            {
                "id": "video",
                "title": "打法",
                "url": "https://www.bilibili.com/video/test/",
                "authority": "bilibili",
                "use": "strategy",
                "published_at": "2026-08-01",
                "checked_at": "2026-08-10",
                "server": "cn",
            },
        ],
        "rules": [],
        "characters": [],
    }
    with pytest.raises(MechanicsValidationError, match="verified_against"):
        MechanicsKnowledgeBase.from_dict(raw)
    raw["sources"][1]["verified_against"] = ["fact"]
    assert MechanicsKnowledgeBase.from_dict(raw).sources["video"].server == "cn"


def test_source_freshness_reports_stale_and_cross_server_strategy() -> None:
    kb = MechanicsKnowledgeBase.from_dict(
        {
            "schema_version": 2,
            "sources": [
                {
                    "id": "fact",
                    "title": "事实",
                    "url": "https://example.com/fact",
                    "authority": "official",
                    "use": "fact",
                    "checked_at": "2026-01-01",
                    "server": "all",
                },
                {
                    "id": "video",
                    "title": "日服旧打法",
                    "url": "https://www.bilibili.com/video/test/",
                    "authority": "bilibili",
                    "use": "strategy",
                    "published_at": "2025-01-01",
                    "checked_at": "2026-01-01",
                    "server": "jp",
                    "verified_against": ["fact"],
                },
            ],
            "rules": [],
            "characters": [],
        }
    )
    issues = kb.source_issues(
        as_of=date(2026, 8, 10), strategy_max_age_days=180, target_server="cn"
    )
    assert any("当前目标是 cn" in issue for issue in issues)


def test_current_example_covers_stateful_card_control_characters() -> None:
    kb = MechanicsKnowledgeBase.from_yaml(
        Path(__file__).parents[1] / "knowledge" / "mechanics" / "core.example.yaml"
    )
    assert {"aoko_aozaki", "ciel", "kishinami_hakuno", "u_olgamarie"} <= set(
        kb.characters
    )
    hakuno = kb.characters["kishinami_hakuno"]
    ability = next(item for item in hakuno.abilities if item.id == "sparks_route_infinity")
    assert ability.available({"party.1.np": 10}, 1)
    assert not ability.available({"party.1.np": 9}, 1)


def example_knowledge() -> MechanicsKnowledgeBase:
    return MechanicsKnowledgeBase.from_yaml(
        Path(__file__).parents[1] / "knowledge" / "mechanics" / "core.example.yaml"
    )


def test_functional_capability_can_come_from_servant_skill() -> None:
    value = BattleSnapshot(
        "before_action",
        {
            "enemy.statuses": ["invincible"],
            "party.1.strengthening.saint_oath": True,
            "party.1.skill.3.available": True,
            "battle.selected_enemy": 1,
            "enemy.invincible.position": 1,
            "enemy.1.invincible.removable": True,
        },
        (PartyMember("martha_rider", 1),),
    )
    report = MechanicsEngine(example_knowledge()).analyze(value)
    assert not report.blocked
    action = next(item for item in report.actions if item.ability_id == "saint_oath")
    assert action.provider_kind == "servant"
    assert action.command is None  # 敌方目标动作尚未安全编译，必须人工确认。


def test_equipped_ce_only_covers_its_planned_attacker() -> None:
    base = BattleSnapshot(
        "before_action",
        {
            "enemy.statuses": ["invincible"],
            "party.1.craft_essence": "sweet_crystal",
            "battle.planned_attacker_positions": [1],
        },
        (PartyMember("unknown_holder", 1),),
    )
    blocked = MechanicsEngine(example_knowledge()).analyze(base)
    assert blocked.blocked

    covered = MechanicsEngine(example_knowledge()).analyze(
        base.with_facts({"party.1.is_planned_attacker": True})
    )
    assert not covered.blocked
    assert covered.actions == ()  # 礼装效果已生效，不生成点击动作。


def test_mystic_code_is_a_clickable_cleanse_provider() -> None:
    value_without_target = BattleSnapshot(
        "before_action",
        {
            "party.statuses": ["skill_seal"],
            "party.mystic_code": "atlas_academy_uniform",
            "party.mystic_code.skill.2.available": True,
            "party.skill_seal_affected_positions": [1],
            "party.1.skill_seal.removable": True,
        },
        (PartyMember("unknown_holder", 1),),
    )
    assert MechanicsEngine(example_knowledge()).analyze(value_without_target).blocked

    value = value_without_target.with_facts({"targets.rain_of_isis": 1})
    report = MechanicsEngine(example_knowledge()).analyze(value)
    assert not report.blocked
    action = next(item for item in report.actions if item.ability_id == "rain_of_isis")
    assert action.provider_kind == "mystic_code"
    assert action.command == "master 2 target=1"


def test_command_code_requires_the_exact_equipped_normal_card() -> None:
    base = BattleSnapshot(
        "before_action",
        {
            "enemy.statuses": ["invincible"],
            "party.1.command_card.2.command_code": "narrow_forged_sword",
            "party.1.is_planned_attacker": True,
            "battle.planned_attacker_positions": [1],
            "battle.selected_card.owner": 1,
            "battle.selected_card.slot": 2,
            "battle.selected_card.type": "normal_command_card",
        },
        (PartyMember("unknown_holder", 1),),
    )
    engine = MechanicsEngine(example_knowledge())
    assert engine.analyze(base.with_facts({"battle.planned_attack_scope": "np"})).blocked
    assert not engine.analyze(
        base.with_facts(
            {"battle.planned_attack_scope": "selected_engraved_command_card_only"}
        )
    ).blocked


def test_partial_command_code_effect_is_not_promoted_to_full_cleanse() -> None:
    value = BattleSnapshot(
        "before_action",
        {
            "party.statuses": ["skill_seal"],
            "party.skill_seal_affected_positions": [1],
            "party.1.skill_seal.removable": True,
            "party.1.command_card.4.command_code": "white_vessel_command_seal",
            "battle.selected_card.owner": 1,
            "battle.selected_card.slot": 4,
            "battle.selected_card.type": "normal_command_card",
        },
        (PartyMember("unknown_holder", 1),),
    )
    report = MechanicsEngine(example_knowledge()).analyze(value)
    assert report.blocked
    assert not any(item.capability == "cleanse_debuff" for item in report.actions)


def test_backline_servant_cannot_satisfy_current_turn_mechanic() -> None:
    value = BattleSnapshot(
        "observed",
        {
            "enemy.statuses": ["invincible"],
            "party.4.skill.1.available": True,
        },
        (PartyMember("piercer", 4),),
    )
    report = MechanicsEngine(knowledge()).analyze(value)
    assert report.blocked
    assert report.actions == ()


def test_unknown_skill_readiness_fails_closed() -> None:
    value = BattleSnapshot(
        "observed",
        {"enemy.statuses": ["invincible"]},
        (PartyMember("piercer", 1),),
    )
    assert MechanicsEngine(knowledge()).analyze(value).blocked


def test_sealed_servant_cannot_cleanse_its_own_skill_seal() -> None:
    value = BattleSnapshot(
        "observed",
        {
            "party.statuses": ["skill_seal"],
            "party.skill_seal_affected_positions": [1],
            "party.1.skill_seal.removable": True,
            "party.1.skill.2.available": True,
        },
        (PartyMember("martha_rider", 1),),
    )
    assert MechanicsEngine(example_knowledge()).analyze(value).blocked


def test_single_target_cleanse_must_cover_the_affected_ally() -> None:
    value = BattleSnapshot(
        "observed",
        {
            "party.statuses": ["skill_seal"],
            "party.skill_seal_affected_positions": [1],
            "party.1.skill_seal.removable": True,
            "party.mystic_code": "atlas_academy_uniform",
            "party.mystic_code.skill.2.available": True,
            "targets.rain_of_isis": 2,
        },
        (PartyMember("unknown_holder", 1), PartyMember("unknown_holder", 2)),
    )
    assert MechanicsEngine(example_knowledge()).analyze(value).blocked


def test_unremovable_invincible_is_not_solved_by_buff_removal() -> None:
    value = BattleSnapshot(
        "observed",
        {
            "enemy.statuses": ["invincible"],
            "enemy.invincible.position": 1,
            "enemy.1.invincible.removable": False,
            "battle.selected_enemy": 1,
            "party.1.strengthening.saint_oath": True,
            "party.1.skill.3.available": True,
        },
        (PartyMember("martha_rider", 1),),
    )
    assert MechanicsEngine(example_knowledge()).analyze(value).blocked


def test_self_only_ce_does_not_cover_multiple_planned_attackers() -> None:
    value = BattleSnapshot(
        "observed",
        {
            "enemy.statuses": ["invincible"],
            "party.1.craft_essence": "sweet_crystal",
            "party.1.is_planned_attacker": True,
            "battle.planned_attacker_positions": [1, 2],
        },
        (PartyMember("unknown_holder", 1), PartyMember("unknown_holder", 2)),
    )
    assert MechanicsEngine(example_knowledge()).analyze(value).blocked


@pytest.mark.parametrize(
    ("changed_fact", "value"),
    [
        ("battle.selected_card.owner", 2),
        ("battle.selected_card.slot", 3),
        ("battle.selected_card.type", "np"),
        ("battle.planned_attack_scope", "np"),
    ],
)
def test_command_code_rejects_inconsistent_selected_card(
    changed_fact: str, value: object
) -> None:
    facts = {
        "enemy.statuses": ["invincible"],
        "party.1.command_card.2.command_code": "narrow_forged_sword",
        "party.1.is_planned_attacker": True,
        "battle.planned_attacker_positions": [1],
        "battle.selected_card.owner": 1,
        "battle.selected_card.slot": 2,
        "battle.selected_card.type": "normal_command_card",
        "battle.planned_attack_scope": "selected_engraved_command_card_only",
    }
    facts[changed_fact] = value
    snapshot_value = BattleSnapshot(
        "observed",
        facts,
        (PartyMember("unknown_holder", 1), PartyMember("unknown_holder", 2)),
    )
    assert MechanicsEngine(example_knowledge()).analyze(snapshot_value).blocked


def test_character_schema_rejects_equipment_ability_kind() -> None:
    raw = {
        "schema_version": 1,
        "sources": [
            {
                "id": "mooncell",
                "title": "事实",
                "url": "https://fgo.wiki/",
                "authority": "mooncell",
                "use": "fact",
            }
        ],
        "rules": [],
        "characters": [
            {
                "id": "bad",
                "name": "错误角色",
                "traits": [],
                "capabilities": [],
                "sources": ["mooncell"],
                "abilities": [
                    {
                        "id": "bad_ce",
                        "name": "错误礼装能力",
                        "kind": "craft_essence",
                        "capabilities": ["ignore_invincible"],
                        "sources": ["mooncell"],
                    }
                ],
            }
        ],
    }
    with pytest.raises(MechanicsValidationError, match="不能包含装备类型"):
        MechanicsKnowledgeBase.from_dict(raw)


def test_np_cleanse_requires_np_and_is_blocked_by_np_seal_on_provider() -> None:
    base = BattleSnapshot(
        "observed",
        {
            "party.statuses": ["np_seal"],
            "party.np_seal_affected_positions": [2],
            "party.2.np_seal.removable": True,
        },
        (PartyMember("artoria_caster", 1), PartyMember("unknown_holder", 2)),
    )
    engine = MechanicsEngine(example_knowledge())
    assert engine.analyze(base).blocked
    assert not engine.analyze(base.with_facts({"party.1.np": 100})).blocked

    provider_sealed = base.with_facts(
        {
            "party.np_seal_affected_positions": [1],
            "party.1.np_seal.removable": True,
            "party.1.np": 100,
        }
    )
    assert engine.analyze(provider_sealed).blocked
    assert engine.analyze(
        base.with_facts({"party.1.np": 100, "party.1.np.available": False})
    ).blocked
    assert engine.analyze(
        base.with_facts({"party.1.np": 0, "party.1.np.available": True})
    ).blocked


def test_unscoped_active_capability_cannot_bypass_scoped_rule() -> None:
    base = BattleSnapshot(
        "observed",
        {
            "enemy.statuses": ["invincible"],
            "battle.planned_attacker_positions": [1],
            "party.active_capabilities": ["ignore_invincible"],
        },
        (PartyMember("unknown_holder", 1),),
    )
    engine = MechanicsEngine(example_knowledge())
    assert engine.analyze(base).blocked
    assert engine.analyze(
        base.with_facts(
            {"party.active_rule_capabilities": ["enemy_invincible:ignore_invincible"]}
        )
    ).blocked
    verified_for_rule = BattleSnapshot(
        "observed",
        {
            "enemy.statuses": ["invincible"],
            "battle.planned_attacker_positions": [1],
            "party.1.ascension_stage": 2,
            "party.verified_ability_effects": [
                "servant:u_olgamarie:1:ultimate_u_standard"
            ],
        },
        (PartyMember("u_olgamarie", 1),),
    )
    assert not engine.analyze(verified_for_rule).blocked


def test_buff_removal_must_target_the_enemy_with_the_state() -> None:
    value = BattleSnapshot(
        "observed",
        {
            "enemy.statuses": ["invincible"],
            "enemy.invincible.position": 1,
            "enemy.1.invincible.removable": True,
            "battle.selected_enemy": 2,
            "party.1.strengthening.saint_oath": True,
            "party.1.skill.3.available": True,
        },
        (PartyMember("martha_rider", 1),),
    )
    assert MechanicsEngine(example_knowledge()).analyze(value).blocked


def test_party_cleanse_requires_every_affected_debuff_to_be_removable() -> None:
    value = BattleSnapshot(
        "observed",
        {
            "party.statuses": ["skill_seal"],
            "party.skill_seal_affected_positions": [1, 2],
            "party.1.skill_seal.removable": True,
            "party.2.skill_seal.removable": False,
            "party.3.skill.2.available": True,
        },
        (
            PartyMember("unknown_holder", 1),
            PartyMember("unknown_holder", 2),
            PartyMember("martha_rider", 3),
        ),
    )
    assert MechanicsEngine(example_knowledge()).analyze(value).blocked


def test_np_consuming_counter_is_rejected_when_that_np_is_planned_for_attack() -> None:
    value = BattleSnapshot(
        "observed",
        {
            "enemy.statuses": ["invincible"],
            "battle.planned_attacker_positions": [1],
            "battle.planned_np_positions": [1],
            "party.1.np": 100,
            "party.1.ascension_stage": 2,
            "party.1.skill.3.available": True,
        },
        (PartyMember("u_olgamarie", 1),),
    )
    assert MechanicsEngine(example_knowledge()).analyze(value).blocked


def test_break_defense_requires_scoped_protection_not_global_capability() -> None:
    value = BattleSnapshot(
        "on_break",
        {
            "encounter.mechanics": ["immediate_np_on_break"],
            "enemy.break_pending": True,
            "party.break_np_affected_positions": [1],
            "party.active_capabilities": ["grant_invincible"],
        },
        (PartyMember("unknown_holder", 1),),
    )
    assert MechanicsEngine(example_knowledge()).analyze(value).blocked


def test_observation_replacement_does_not_union_stale_positions() -> None:
    value = BattleSnapshot(
        "observed",
        {"party.skill_seal_affected_positions": [1]},
        (),
    ).with_facts({"party.skill_seal_affected_positions": [2]})
    assert value.facts["party.skill_seal_affected_positions"] == [2]
