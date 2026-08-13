from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np
import pytest

from fgo_assistant.engine import AutomationStopped
from fgo_assistant.mechanics import (
    BattleSnapshot,
    MechanicsEngine,
    MechanicsKnowledgeBase,
    PartyMember,
)
from fgo_assistant.mechanics_observer import ObservationResult
from fgo_assistant.script_dsl import parse_script
from fgo_assistant.script_runner import ManualScriptPaused, ManualScriptRunner


class FakeADB:
    def __init__(self) -> None:
        self.ensure_calls = 0

    def ensure_ready(self) -> str:
        self.ensure_calls += 1
        raise AssertionError("preflight/dry-run must not connect to ADB")


def template(directory: Path, name: str) -> None:
    image = np.zeros((12, 12), dtype=np.uint8)
    image[3:9, 3:9] = 255
    assert cv2.imwrite(str(directory / f"{name}.png"), image)


def test_static_trace_never_connects_or_clicks(tmp_path: Path) -> None:
    template(tmp_path, "battle")
    template(tmp_path, "result")
    script = parse_script("wait battle\nfinish result=result")
    adb = FakeADB()
    messages: list[str] = []
    ManualScriptRunner(adb, tmp_path, dry_run=True, log=messages.append).run_script(script)
    assert adb.ensure_calls == 0
    assert any("静态演练" in message for message in messages)


def test_missing_template_is_reported_before_adb_connection(tmp_path: Path) -> None:
    script = parse_script("wait missing")
    adb = FakeADB()
    with pytest.raises(ValueError, match="不存在的模板"):
        ManualScriptRunner(adb, tmp_path, dry_run=False).run_script(script)
    assert adb.ensure_calls == 0


def test_repeated_script_requires_verified_finish_boundary(tmp_path: Path) -> None:
    template(tmp_path, "battle")
    script = parse_script("wait battle")
    with pytest.raises(ValueError, match="必须包含 finish"):
        ManualScriptRunner(FakeADB(), tmp_path, dry_run=True).run_script(script, runs=2)


class LiveFakeADB:
    def __init__(self) -> None:
        self.screen = np.zeros((900, 1600, 3), dtype=np.uint8)
        self.taps: list[tuple[int, int]] = []

    def ensure_ready(self) -> str:
        return "fake"

    def screenshot(self) -> np.ndarray:
        return self.screen.copy()

    def tap(self, x: int, y: int) -> None:
        self.taps.append((x, y))


class FixedObserver:
    def __init__(self, snapshot: BattleSnapshot, *, evidence: str | None = None) -> None:
        self.snapshot = snapshot
        self.evidence = evidence
        self.calls = 0

    def preflight(self) -> None:
        pass

    def observe(self, _screen: np.ndarray, _snapshot: BattleSnapshot) -> ObservationResult:
        self.calls += 1
        if self.calls == 1:
            return ObservationResult(self.snapshot, ())
        additions = (
            {"party.verified_ability_effects": [self.evidence]}
            if self.evidence
            else {}
        )
        return ObservationResult(_snapshot.with_facts(additions), ())


def adaptive_environment(*, duplicate_rule: bool = False):
    rules = [
        {
            "id": "invincible",
            "name": "敌方无敌",
            "severity": "hard_block",
            "when": [{"fact": "enemy.statuses", "op": "contains", "value": "invincible"}],
            "requires_any": ["ignore_invincible"],
            "counters": [{"capability": "ignore_invincible", "priority": 100}],
            "sources": ["source"],
        }
    ]
    if duplicate_rule:
        rules.append({**rules[0], "id": "invincible_again", "name": "第二条无敌规则"})
    knowledge = MechanicsKnowledgeBase.from_dict(
        {
            "schema_version": 1,
            "sources": [
                {
                    "id": "source",
                    "title": "Mooncell",
                    "url": "https://fgo.wiki/w/test",
                    "authority": "mooncell",
                    "use": "fact",
                    "checked_at": datetime.now(UTC).date().isoformat(),
                    "server": "all",
                }
            ],
            "rules": rules,
            "characters": [
                {
                    "id": "hero",
                    "name": "测试角色",
                    "sources": ["source"],
                    "abilities": [
                        {
                            "id": "pierce",
                            "name": "贯通",
                            "kind": "skill",
                            "slot": 1,
                            "target": "self",
                            "capabilities": ["ignore_invincible"],
                            "sources": ["source"],
                        }
                    ],
                }
            ],
        }
    )
    snapshot = BattleSnapshot(
        "observed",
        {
            "enemy.statuses": ["invincible"],
            "party.1.skill.1.available": True,
        },
        (PartyMember("hero", 1),),
    )
    return (
        MechanicsEngine(knowledge),
        snapshot,
        FixedObserver(snapshot, evidence="servant:hero:1:pierce"),
    )


def test_adapt_skills_executes_one_verified_countermeasure(tmp_path: Path) -> None:
    engine, snapshot, observer = adaptive_environment()
    adb = LiveFakeADB()
    runner = ManualScriptRunner(
        adb,
        tmp_path,
        mechanics_engine=engine,
        mechanics_snapshot=snapshot,
        mechanics_observer=observer,  # type: ignore[arg-type]
    )
    runner.run_script(parse_script("adapt mode=skills max_actions=1"))
    assert len(adb.taps) == 1
    assert "servant:hero:1:pierce" in runner.mechanics_snapshot.facts[
        "party.verified_ability_effects"
    ]


def test_adapt_advice_pauses_before_clicking(tmp_path: Path) -> None:
    engine, snapshot, observer = adaptive_environment()
    adb = LiveFakeADB()
    runner = ManualScriptRunner(
        adb,
        tmp_path,
        mechanics_engine=engine,
        mechanics_snapshot=snapshot,
        mechanics_observer=observer,  # type: ignore[arg-type]
    )
    with pytest.raises(ManualScriptPaused, match="确认后继续"):
        runner.run_script(parse_script("adapt mode=advise"))
    assert adb.taps == []


def test_adapt_stops_without_observed_skill_effect(tmp_path: Path) -> None:
    engine, snapshot, _observer = adaptive_environment()
    runner = ManualScriptRunner(
        LiveFakeADB(),
        tmp_path,
        mechanics_engine=engine,
        mechanics_snapshot=snapshot,
        mechanics_observer=FixedObserver(snapshot),  # type: ignore[arg-type]
    )
    with pytest.raises(AutomationStopped, match="未观察到能力生效证据"):
        runner.run_script(parse_script("adapt mode=skills max_actions=1"))


def test_one_verified_skill_is_not_clicked_twice_for_two_rules(tmp_path: Path) -> None:
    engine, snapshot, observer = adaptive_environment(duplicate_rule=True)
    adb = LiveFakeADB()
    runner = ManualScriptRunner(
        adb,
        tmp_path,
        mechanics_engine=engine,
        mechanics_snapshot=snapshot,
        mechanics_observer=observer,  # type: ignore[arg-type]
    )
    runner.run_script(parse_script("adapt mode=skills max_actions=2"))
    assert len(adb.taps) == 1


class FakeSupportSelector:
    def __init__(self) -> None:
        self.preflight_calls = 0
        self.select_calls = 0

    def preflight(self, _search) -> None:
        self.preflight_calls += 1

    def select(self, _search) -> None:
        self.select_calls += 1


def test_support_is_preflighted_but_never_selected_in_dry_run(tmp_path: Path) -> None:
    selector = FakeSupportSelector()
    runner = ManualScriptRunner(
        FakeADB(),
        tmp_path,
        dry_run=True,
        support_selector=selector,  # type: ignore[arg-type]
    )

    runner.run_script(parse_script("support mode=first"))

    assert selector.preflight_calls == 1
    assert selector.select_calls == 0


def test_live_support_instruction_uses_bounded_selector(tmp_path: Path) -> None:
    selector = FakeSupportSelector()
    adb = LiveFakeADB()
    runner = ManualScriptRunner(
        adb,
        tmp_path,
        support_selector=selector,  # type: ignore[arg-type]
    )

    runner.run_script(parse_script('support servant="术呆" refreshes=0 fallback=stop'))

    assert selector.preflight_calls == 1
    assert selector.select_calls == 1
