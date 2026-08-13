from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml


class MechanicsValidationError(ValueError):
    pass


_AUTHORITIES = {"official", "mooncell", "bilibili", "local"}
_SOURCE_USES = {"fact", "strategy", "example", "opinion"}
_TRIGGERS = {
    "any",
    "battle_start",
    "wave_start",
    "turn_start",
    "before_action",
    "after_action",
    "on_attack",
    "on_hit",
    "on_skill",
    "on_np",
    "on_break",
    "on_death",
    "turn_end",
    "observed",
}
_SEVERITIES = {"info", "warning", "hard_block"}
_OPERATORS = {
    "eq",
    "ne",
    "gt",
    "gte",
    "lt",
    "lte",
    "contains",
    "not_contains",
    "intersects",
    "not_intersects",
    "exists",
    "truthy",
    "falsy",
}
_ABILITY_KINDS = {
    "skill",
    "np",
    "passive",
    "craft_essence",
    "command_code",
    "mystic_code",
}
_EQUIPMENT_KINDS = {"craft_essence", "command_code", "mystic_code"}
_COUNTER_COVERAGE = {"none", "planned_attackers", "affected_allies", "selected_enemy"}
_SERVER_SCOPES = {"all", "jp", "cn", "na", "tw", "kr", "unspecified"}


def _mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise MechanicsValidationError(f"{label} 必须是映射。")
    return dict(value)


def _list(value: Any, label: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise MechanicsValidationError(f"{label} 必须是数组。")
    return value


def _only(value: dict[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise MechanicsValidationError(f"{label} 包含未知字段：{', '.join(unknown)}。")


def _strings(value: Any, label: str) -> tuple[str, ...]:
    values = _list(value, label)
    if any(not isinstance(item, str) or not item.strip() for item in values):
        raise MechanicsValidationError(f"{label} 只能包含非空字符串。")
    return tuple(dict.fromkeys(item.strip() for item in values))


def _date(value: Any, label: str) -> date | None:
    if value in {None, ""}:
        return None
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise MechanicsValidationError(f"{label} 必须是 YYYY-MM-DD 日期。")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise MechanicsValidationError(f"{label} 必须是 YYYY-MM-DD 日期。") from error


@dataclass(frozen=True)
class SourceReference:
    id: str
    title: str
    url: str
    authority: str
    use: str
    notes: str = ""
    creator: str = ""
    published_at: date | None = None
    checked_at: date | None = None
    server: str = "unspecified"
    game_version: str = ""
    effective_from: date | None = None
    effective_until: date | None = None
    assumptions: tuple[str, ...] = ()
    video_timestamp: str = ""
    verified_against: tuple[str, ...] = ()
    supersedes: tuple[str, ...] = ()

    @classmethod
    def from_dict(
        cls,
        value: dict[str, Any],
        label: str,
        *,
        strict_provenance: bool = False,
    ) -> SourceReference:
        _only(
            value,
            {
                "id",
                "title",
                "url",
                "authority",
                "use",
                "notes",
                "creator",
                "published_at",
                "checked_at",
                "server",
                "game_version",
                "effective_from",
                "effective_until",
                "assumptions",
                "video_timestamp",
                "verified_against",
                "supersedes",
            },
            label,
        )
        authority = str(value.get("authority", ""))
        use = str(value.get("use", ""))
        if authority not in _AUTHORITIES:
            raise MechanicsValidationError(f"{label}.authority 无效：{authority!r}。")
        if use not in _SOURCE_USES:
            raise MechanicsValidationError(f"{label}.use 无效：{use!r}。")
        url = str(value.get("url", ""))
        if not url.startswith("https://"):
            raise MechanicsValidationError(f"{label}.url 必须是 HTTPS 地址。")
        if authority == "bilibili" and use == "fact":
            raise MechanicsValidationError(
                f"{label}：Bilibili 内容只能作为 strategy/example/opinion，"
                "不能单独定义游戏事实。"
            )
        server = str(value.get("server", "unspecified"))
        if server not in _SERVER_SCOPES:
            raise MechanicsValidationError(f"{label}.server 无效：{server!r}。")
        published_at = _date(value.get("published_at"), f"{label}.published_at")
        checked_at = _date(value.get("checked_at"), f"{label}.checked_at")
        effective_from = _date(value.get("effective_from"), f"{label}.effective_from")
        effective_until = _date(value.get("effective_until"), f"{label}.effective_until")
        if effective_from and effective_until and effective_from > effective_until:
            raise MechanicsValidationError(
                f"{label}.effective_from 不能晚于 effective_until。"
            )
        verified_against = _strings(
            value.get("verified_against", []), f"{label}.verified_against"
        )
        if strict_provenance and checked_at is None:
            raise MechanicsValidationError(f"{label}.checked_at 在 schema_version 2 中必填。")
        if strict_provenance and authority == "bilibili":
            if published_at is None:
                raise MechanicsValidationError(
                    f"{label}.published_at 对 Bilibili 来源必填。"
                )
            if server == "unspecified":
                raise MechanicsValidationError(f"{label}.server 对 Bilibili 来源必填。")
            if not verified_against:
                raise MechanicsValidationError(
                    f"{label}.verified_against 必须引用 official/Mooncell 的事实来源。"
                )
        return cls(
            id=str(value.get("id", "")).strip(),
            title=str(value.get("title", "")).strip(),
            url=url,
            authority=authority,
            use=use,
            notes=str(value.get("notes", "")),
            creator=str(value.get("creator", "")).strip(),
            published_at=published_at,
            checked_at=checked_at,
            server=server,
            game_version=str(value.get("game_version", "")).strip(),
            effective_from=effective_from,
            effective_until=effective_until,
            assumptions=_strings(value.get("assumptions", []), f"{label}.assumptions"),
            video_timestamp=str(value.get("video_timestamp", "")).strip(),
            verified_against=verified_against,
            supersedes=_strings(value.get("supersedes", []), f"{label}.supersedes"),
        )

    def freshness_issue(
        self,
        *,
        as_of: date,
        strategy_max_age_days: int = 180,
        target_server: str | None = None,
    ) -> str | None:
        if self.checked_at is None:
            return f"来源 {self.id} 尚未记录复核日期"
        if self.checked_at > as_of:
            return f"来源 {self.id} 的复核日期晚于分析日期"
        if self.effective_from and as_of < self.effective_from:
            return f"来源 {self.id} 在 {self.effective_from.isoformat()} 前尚未生效"
        if self.effective_until and as_of > self.effective_until:
            return f"来源 {self.id} 已于 {self.effective_until.isoformat()} 失效"
        if (
            target_server
            and target_server in _SERVER_SCOPES
            and self.server not in {"all", "unspecified", target_server}
        ):
            return f"来源 {self.id} 面向 {self.server}，当前目标是 {target_server}"
        if self.use in {"strategy", "example", "opinion"}:
            age = (as_of - self.checked_at).days
            if age > strategy_max_age_days:
                return f"策略来源 {self.id} 已 {age} 天未复核"
        return None


@dataclass(frozen=True)
class Predicate:
    fact: str
    op: str
    value: Any = None

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> Predicate:
        _only(value, {"fact", "op", "value"}, label)
        fact = str(value.get("fact", "")).strip()
        op = str(value.get("op", "eq"))
        if not fact:
            raise MechanicsValidationError(f"{label}.fact 不能为空。")
        if op not in _OPERATORS:
            raise MechanicsValidationError(f"{label}.op 无效：{op!r}。")
        if op not in {"exists", "truthy", "falsy"} and "value" not in value:
            raise MechanicsValidationError(f"{label}.{op} 需要 value。")
        return cls(fact, op, value.get("value"))

    def matches(self, facts: dict[str, Any], *, position: int | None = None) -> bool:
        key = self.fact.replace("{position}", str(position)) if position is not None else self.fact
        exists = key in facts
        actual = facts.get(key)
        if self.op == "exists":
            return exists
        if self.op == "truthy":
            return bool(actual)
        if self.op == "falsy":
            return exists and not bool(actual)
        if not exists:
            return False
        if self.op == "eq":
            return actual == self.value
        if self.op == "ne":
            return actual != self.value
        if self.op == "gt":
            return actual > self.value
        if self.op == "gte":
            return actual >= self.value
        if self.op == "lt":
            return actual < self.value
        if self.op == "lte":
            return actual <= self.value
        if self.op in {"contains", "not_contains"}:
            try:
                result = self.value in actual
            except TypeError:
                result = False
            return result if self.op == "contains" else not result
        if self.op in {"intersects", "not_intersects"}:
            try:
                result = bool(set(actual) & set(self.value))
            except TypeError:
                result = False
            return result if self.op == "intersects" else not result
        return False


@dataclass(frozen=True)
class EffectSpec:
    kind: str
    target: str
    value: Any = None
    duration_turns: int | None = None
    uses: int | None = None
    chance: float = 1.0
    stack_group: str = ""
    traits: tuple[str, ...] = ()
    notes: str = ""

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> EffectSpec:
        _only(
            value,
            {
                "kind",
                "target",
                "value",
                "duration_turns",
                "uses",
                "chance",
                "stack_group",
                "traits",
                "notes",
            },
            label,
        )
        kind = str(value.get("kind", "")).strip()
        target = str(value.get("target", "")).strip()
        if not kind or not target:
            raise MechanicsValidationError(f"{label} 必须提供 kind 和 target。")
        duration = value.get("duration_turns")
        uses = value.get("uses")
        chance = float(value.get("chance", 1.0))
        if duration is not None and int(duration) < 0:
            raise MechanicsValidationError(f"{label}.duration_turns 不能小于 0。")
        if uses is not None and int(uses) < 1:
            raise MechanicsValidationError(f"{label}.uses 必须至少为 1。")
        if not 0 <= chance <= 1:
            raise MechanicsValidationError(f"{label}.chance 必须在 0..1。")
        return cls(
            kind=kind,
            target=target,
            value=value.get("value"),
            duration_turns=int(duration) if duration is not None else None,
            uses=int(uses) if uses is not None else None,
            chance=chance,
            stack_group=str(value.get("stack_group", "")),
            traits=_strings(value.get("traits", []), f"{label}.traits"),
            notes=str(value.get("notes", "")),
        )


@dataclass(frozen=True)
class Countermeasure:
    capability: str
    priority: int = 50
    notes: str = ""
    coverage: str = "none"
    positions_fact: str = ""
    removable_fact: str = ""
    affected_enemy_fact: str = ""

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> Countermeasure:
        _only(
            value,
            {
                "capability",
                "priority",
                "notes",
                "coverage",
                "positions_fact",
                "removable_fact",
                "affected_enemy_fact",
            },
            label,
        )
        capability = str(value.get("capability", "")).strip()
        priority = int(value.get("priority", 50))
        coverage = str(value.get("coverage", "none"))
        if not capability:
            raise MechanicsValidationError(f"{label}.capability 不能为空。")
        if not 0 <= priority <= 1000:
            raise MechanicsValidationError(f"{label}.priority 必须在 0..1000。")
        if coverage not in _COUNTER_COVERAGE:
            raise MechanicsValidationError(f"{label}.coverage 无效：{coverage!r}。")
        positions_fact = str(value.get("positions_fact", "")).strip()
        if coverage in {"planned_attackers", "affected_allies"} and not positions_fact:
            raise MechanicsValidationError(
                f"{label}.coverage={coverage} 时必须提供 positions_fact。"
            )
        return cls(
            capability,
            priority,
            str(value.get("notes", "")),
            coverage,
            positions_fact,
            str(value.get("removable_fact", "")).strip(),
            str(value.get("affected_enemy_fact", "")).strip(),
        )


@dataclass(frozen=True)
class MechanicRule:
    id: str
    name: str
    trigger: str
    severity: str
    when: tuple[Predicate, ...]
    consequences: tuple[EffectSpec, ...]
    requires_all: tuple[str, ...]
    requires_any: tuple[str, ...]
    counters: tuple[Countermeasure, ...]
    sources: tuple[str, ...]
    notes: str = ""

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> MechanicRule:
        _only(
            value,
            {
                "id",
                "name",
                "trigger",
                "severity",
                "when",
                "consequences",
                "requires_all",
                "requires_any",
                "counters",
                "sources",
                "notes",
            },
            label,
        )
        trigger = str(value.get("trigger", "observed"))
        severity = str(value.get("severity", "warning"))
        if trigger not in _TRIGGERS:
            raise MechanicsValidationError(f"{label}.trigger 无效：{trigger!r}。")
        if severity not in _SEVERITIES:
            raise MechanicsValidationError(f"{label}.severity 无效：{severity!r}。")
        return cls(
            id=str(value.get("id", "")).strip(),
            name=str(value.get("name", "")).strip(),
            trigger=trigger,
            severity=severity,
            when=tuple(
                Predicate.from_dict(
                    _mapping(item, f"{label}.when[{index}]"), f"{label}.when[{index}]"
                )
                for index, item in enumerate(_list(value.get("when", []), f"{label}.when"), 1)
            ),
            consequences=tuple(
                EffectSpec.from_dict(
                    _mapping(item, f"{label}.consequences[{index}]"),
                    f"{label}.consequences[{index}]",
                )
                for index, item in enumerate(
                    _list(value.get("consequences", []), f"{label}.consequences"), 1
                )
            ),
            requires_all=_strings(value.get("requires_all", []), f"{label}.requires_all"),
            requires_any=_strings(value.get("requires_any", []), f"{label}.requires_any"),
            counters=tuple(
                Countermeasure.from_dict(
                    _mapping(item, f"{label}.counters[{index}]"),
                    f"{label}.counters[{index}]",
                )
                for index, item in enumerate(
                    _list(value.get("counters", []), f"{label}.counters"), 1
                )
            ),
            sources=_strings(value.get("sources", []), f"{label}.sources"),
            notes=str(value.get("notes", "")),
        )


@dataclass(frozen=True)
class CharacterAbility:
    id: str
    name: str
    kind: str
    slot: int | None
    target: str
    cooldown: tuple[int, ...]
    capabilities: tuple[str, ...]
    effects: tuple[EffectSpec, ...]
    when: tuple[Predicate, ...]
    costs: tuple[str, ...]
    sources: tuple[str, ...]
    notes: str = ""

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> CharacterAbility:
        _only(
            value,
            {
                "id",
                "name",
                "kind",
                "slot",
                "target",
                "cooldown",
                "capabilities",
                "effects",
                "when",
                "costs",
                "sources",
                "notes",
            },
            label,
        )
        kind = str(value.get("kind", "skill"))
        if kind not in _ABILITY_KINDS:
            raise MechanicsValidationError(f"{label}.kind 无效：{kind!r}。")
        slot_value = value.get("slot")
        slot = int(slot_value) if slot_value is not None else None
        if kind in {"skill", "mystic_code"} and slot not in {1, 2, 3}:
            raise MechanicsValidationError(f"{label}.slot 对技能必须是 1、2 或 3。")
        if kind == "np" and slot is not None:
            raise MechanicsValidationError(f"{label}.slot 对宝具必须省略。")
        cooldown = tuple(
            int(item) for item in _list(value.get("cooldown", []), f"{label}.cooldown")
        )
        if any(item < 0 for item in cooldown):
            raise MechanicsValidationError(f"{label}.cooldown 不能包含负数。")
        return cls(
            id=str(value.get("id", "")).strip(),
            name=str(value.get("name", "")).strip(),
            kind=kind,
            slot=slot,
            target=str(value.get("target", "self")),
            cooldown=cooldown,
            capabilities=_strings(value.get("capabilities", []), f"{label}.capabilities"),
            effects=tuple(
                EffectSpec.from_dict(
                    _mapping(item, f"{label}.effects[{index}]"), f"{label}.effects[{index}]"
                )
                for index, item in enumerate(_list(value.get("effects", []), f"{label}.effects"), 1)
            ),
            when=tuple(
                Predicate.from_dict(
                    _mapping(item, f"{label}.when[{index}]"), f"{label}.when[{index}]"
                )
                for index, item in enumerate(_list(value.get("when", []), f"{label}.when"), 1)
            ),
            costs=_strings(value.get("costs", []), f"{label}.costs"),
            sources=_strings(value.get("sources", []), f"{label}.sources"),
            notes=str(value.get("notes", "")),
        )

    @staticmethod
    def _status_applies(facts: dict[str, Any], status: str, position: int) -> bool:
        if status in facts.get(f"party.{position}.statuses", []):
            return True
        if status not in facts.get("party.statuses", []):
            return False
        affected = facts.get(f"party.{status}_affected_positions")
        if isinstance(affected, (list, tuple, set)):
            return position in affected
        return True

    def available(
        self,
        facts: dict[str, Any],
        position: int,
        *,
        require_confirmed: bool = False,
    ) -> bool:
        if not all(predicate.matches(facts, position=position) for predicate in self.when):
            return False
        if (
            self.kind in {"skill", "mystic_code"}
            and self.target == "single_ally"
        ):
            target = facts.get(f"targets.{self.id}")
            if not isinstance(target, int) or isinstance(target, bool) or target not in range(1, 4):
                return False
        explicit = facts.get(f"party.{position}.ability.{self.id}.available")
        if explicit is False:
            return False
        if self.kind == "skill":
            skill_ready = facts.get(f"party.{position}.skill.{self.slot}.available")
            if skill_ready is False or self._status_applies(facts, "skill_seal", position):
                return False
            if require_confirmed and explicit is not True and skill_ready is not True:
                return False
        if self.kind == "mystic_code":
            skill_ready = facts.get(f"party.mystic_code.skill.{self.slot}.available")
            if skill_ready is False:
                return False
            if require_confirmed and explicit is not True and skill_ready is not True:
                return False
        if self.kind == "np":
            if self._status_applies(facts, "np_seal", position):
                return False
            np_ready = facts.get(f"party.{position}.np.available")
            if np_ready is False:
                return False
            np_value = facts.get(f"party.{position}.np")
            has_numeric_np = isinstance(np_value, (int, float)) and not isinstance(
                np_value, bool
            )
            enough_np = has_numeric_np and np_value >= 100
            if require_confirmed:
                if has_numeric_np:
                    return enough_np
                return np_ready is True
            return True
        return True

    def _capability_targets(self, capability: str) -> set[str]:
        targets = {effect.target for effect in self.effects if effect.kind == capability}
        return targets or {self.target}

    def covers(
        self,
        counter: Countermeasure,
        facts: dict[str, Any],
        position: int,
        provider_id: str,
    ) -> bool:
        if self.kind == "command_code":
            owner = facts.get("battle.selected_card.owner")
            slot = facts.get("battle.selected_card.slot")
            card_type = facts.get("battle.selected_card.type")
            equipped = facts.get(f"party.{owner}.command_card.{slot}.command_code")
            if not (
                owner == position
                and isinstance(slot, int)
                and not isinstance(slot, bool)
                and slot in range(1, 6)
                and card_type == "normal_command_card"
                and equipped == provider_id
            ):
                return False
        if counter.coverage == "none":
            return not counter.removable_fact or facts.get(counter.removable_fact) is True
        targets = self._capability_targets(counter.capability)
        if counter.coverage in {"planned_attackers", "affected_allies"}:
            raw_positions = facts.get(counter.positions_fact)
            if not isinstance(raw_positions, (list, tuple, set)) or not raw_positions:
                return False
            if any(
                not isinstance(item, int)
                or isinstance(item, bool)
                or item not in range(1, 4)
                for item in raw_positions
            ):
                return False
            required = set(raw_positions)
            if counter.removable_fact and any(
                facts.get(counter.removable_fact.replace("{position}", str(item))) is not True
                for item in required
            ):
                return False
            if targets & {"all_allies", "party"}:
                return True
            if "self" in targets:
                return required == {position}
            if "single_ally" in targets:
                return required == {facts.get(f"targets.{self.id}")}
            if "engraved_command_card" in targets:
                return (
                    required == {position}
                    and facts.get("battle.planned_attack_scope")
                    == "selected_engraved_command_card_only"
                )
            return False
        if counter.coverage == "selected_enemy":
            selected = facts.get("battle.selected_enemy")
            affected_enemy = (
                facts.get(counter.affected_enemy_fact)
                if counter.affected_enemy_fact
                else selected
            )
            return (
                isinstance(selected, int)
                and not isinstance(selected, bool)
                and selected in range(1, 4)
                and affected_enemy == selected
                and (
                    not counter.removable_fact
                    or facts.get(
                        counter.removable_fact.replace("{enemy}", str(selected))
                    )
                    is True
                )
                and bool(targets & {"single_enemy", "all_enemies", "selected_enemy"})
            )
        return False

    def preserves_plan(self, facts: dict[str, Any], position: int) -> bool:
        consumes_all_np = any(effect.kind == "consume_all_np" for effect in self.effects)
        planned_np_positions = facts.get("battle.planned_np_positions", [])
        return not (
            consumes_all_np
            and isinstance(planned_np_positions, (list, tuple, set))
            and position in planned_np_positions
        )

    def script_command(self, position: int, facts: dict[str, Any]) -> str | None:
        if self.kind == "skill" and self.slot is not None:
            if self.target == "single_enemy":
                return None
            command = f"skill {position}.{self.slot}"
            if self.target == "single_ally":
                target = facts.get(f"targets.{self.id}")
                if target is None:
                    return None
                command += f" target={int(target)}"
            return command
        if self.kind == "np":
            return f"attack np={position}"
        if self.kind == "mystic_code" and self.slot is not None:
            command = f"master {self.slot}"
            if self.target == "single_ally":
                target = facts.get(f"targets.{self.id}")
                if target is None:
                    return None
                command += f" target={int(target)}"
            return command
        return None


@dataclass(frozen=True)
class CharacterSpec:
    id: str
    name: str
    traits: tuple[str, ...]
    capabilities: tuple[str, ...]
    abilities: tuple[CharacterAbility, ...]
    sources: tuple[str, ...]
    notes: str = ""

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> CharacterSpec:
        _only(
            value, {"id", "name", "traits", "capabilities", "abilities", "sources", "notes"}, label
        )
        abilities = tuple(
            CharacterAbility.from_dict(
                _mapping(item, f"{label}.abilities[{index}]"), f"{label}.abilities[{index}]"
            )
            for index, item in enumerate(_list(value.get("abilities", []), f"{label}.abilities"), 1)
        )
        ability_ids = [ability.id for ability in abilities]
        if len(ability_ids) != len(set(ability_ids)):
            raise MechanicsValidationError(f"{label} 中能力 id 重复。")
        invalid_kinds = sorted(
            {ability.kind for ability in abilities} - {"skill", "np", "passive"}
        )
        if invalid_kinds:
            raise MechanicsValidationError(
                f"{label}.abilities 不能包含装备类型：{', '.join(invalid_kinds)}。"
            )
        return cls(
            id=str(value.get("id", "")).strip(),
            name=str(value.get("name", "")).strip(),
            traits=_strings(value.get("traits", []), f"{label}.traits"),
            capabilities=_strings(value.get("capabilities", []), f"{label}.capabilities"),
            abilities=abilities,
            sources=_strings(value.get("sources", []), f"{label}.sources"),
            notes=str(value.get("notes", "")),
        )


@dataclass(frozen=True)
class EquipmentSpec:
    id: str
    name: str
    kind: str
    abilities: tuple[CharacterAbility, ...]
    sources: tuple[str, ...]
    notes: str = ""

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> EquipmentSpec:
        _only(value, {"id", "name", "kind", "abilities", "sources", "notes"}, label)
        kind = str(value.get("kind", ""))
        if kind not in _EQUIPMENT_KINDS:
            raise MechanicsValidationError(f"{label}.kind 无效：{kind!r}。")
        abilities = tuple(
            CharacterAbility.from_dict(
                _mapping(item, f"{label}.abilities[{index}]"),
                f"{label}.abilities[{index}]",
            )
            for index, item in enumerate(_list(value.get("abilities", []), f"{label}.abilities"), 1)
        )
        if any(ability.kind != kind for ability in abilities):
            raise MechanicsValidationError(f"{label}.abilities.kind 必须全部等于 {kind}。")
        ability_ids = [ability.id for ability in abilities]
        if len(ability_ids) != len(set(ability_ids)):
            raise MechanicsValidationError(f"{label} 中能力 id 重复。")
        item_id = str(value.get("id", "")).strip()
        name = str(value.get("name", "")).strip()
        if not item_id or not name:
            raise MechanicsValidationError(f"{label}.id/name 不能为空。")
        return cls(
            item_id,
            name,
            kind,
            abilities,
            _strings(value.get("sources", []), f"{label}.sources"),
            str(value.get("notes", "")),
        )

    def equipped_positions(self, facts: dict[str, Any]) -> tuple[int, ...]:
        if self.kind == "mystic_code":
            return (0,) if facts.get("party.mystic_code") == self.id else ()
        positions: list[int] = []
        for position in range(1, 7):
            if self.kind == "craft_essence":
                is_equipped = facts.get(f"party.{position}.craft_essence") == self.id
            else:
                is_equipped = any(
                    facts.get(f"party.{position}.command_card.{slot}.command_code") == self.id
                    for slot in range(1, 6)
                )
            if is_equipped:
                positions.append(position)
        return tuple(positions)


@dataclass(frozen=True)
class PartyMember:
    character_id: str
    position: int

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str) -> PartyMember:
        _only(value, {"character_id", "position"}, label)
        position = int(value.get("position", 0))
        if position not in range(1, 7):
            raise MechanicsValidationError(f"{label}.position 必须在 1..6。")
        character_id = str(value.get("character_id", "")).strip()
        if not character_id:
            raise MechanicsValidationError(f"{label}.character_id 不能为空。")
        return cls(character_id, position)


@dataclass(frozen=True)
class BattleSnapshot:
    trigger: str
    facts: dict[str, Any]
    party: tuple[PartyMember, ...]

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str = "battle") -> BattleSnapshot:
        _only(value, {"schema_version", "trigger", "facts", "party"}, label)
        if int(value.get("schema_version", 1)) != 1:
            raise MechanicsValidationError(f"{label}.schema_version 仅支持 1。")
        trigger = str(value.get("trigger", "observed"))
        if trigger not in _TRIGGERS:
            raise MechanicsValidationError(f"{label}.trigger 无效：{trigger!r}。")
        facts = _mapping(value.get("facts", {}), f"{label}.facts")
        party = tuple(
            PartyMember.from_dict(
                _mapping(item, f"{label}.party[{index}]"), f"{label}.party[{index}]"
            )
            for index, item in enumerate(_list(value.get("party", []), f"{label}.party"), 1)
        )
        positions = [member.position for member in party]
        if len(positions) != len(set(positions)):
            raise MechanicsValidationError(f"{label}.party 位置重复。")
        return cls(trigger, facts, party)

    @classmethod
    def from_yaml(cls, path: Path) -> BattleSnapshot:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.from_dict(_mapping(raw, str(path)), str(path))

    def with_party(self, party: tuple[PartyMember, ...]) -> BattleSnapshot:
        return replace(self, party=party)

    def with_facts(self, additions: dict[str, Any]) -> BattleSnapshot:
        merged = dict(self.facts)
        merged.update(additions)
        return replace(self, facts=merged)

    def with_added_fact_values(self, additions: dict[str, Any]) -> BattleSnapshot:
        """Union only explicitly additive collection facts; scalar values still replace."""
        merged = dict(self.facts)
        for key, value in additions.items():
            if key in merged and isinstance(merged[key], (list, tuple, set)):
                incoming = value if isinstance(value, (list, tuple, set)) else [value]
                merged[key] = sorted(set(merged[key]) | set(incoming))
            else:
                merged[key] = value
        return replace(self, facts=merged)

    def without_facts(self, *names: str) -> BattleSnapshot:
        remaining = dict(self.facts)
        for name in names:
            remaining.pop(name, None)
        return replace(self, facts=remaining)


@dataclass(frozen=True)
class ActionCandidate:
    rule_id: str
    capability: str
    character_id: str
    ability_id: str
    position: int
    priority: int
    command: str | None
    notes: str
    provider_kind: str = "servant"

    @property
    def provider_id(self) -> str:
        """Return the generic provider id while keeping character_id API compatibility."""
        return self.character_id


@dataclass(frozen=True)
class MechanicReport:
    matched_rules: tuple[str, ...]
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]
    actions: tuple[ActionCandidate, ...]
    source_urls: tuple[str, ...]
    provenance_issues: tuple[str, ...] = ()

    @property
    def blocked(self) -> bool:
        return bool(self.blockers)

    def format(self) -> str:
        if self.blocked:
            conclusion = "阻止执行"
        elif self.actions:
            conclusion = "存在可行应对，执行并验证后继续"
        else:
            conclusion = "可以继续"
        lines = [f"机制结论：{conclusion}。"]
        if self.matched_rules:
            lines.append("命中规则：" + "、".join(self.matched_rules))
        lines.extend(f"阻断：{item}" for item in self.blockers)
        lines.extend(f"警告：{item}" for item in self.warnings)
        for action in self.actions:
            command = action.command or "需要指定目标后生成命令"
            lines.append(
                f"建议[{action.priority}]：{action.provider_kind}:{action.provider_id}/"
                f"{action.ability_id} → "
                f"{action.capability}；{command}"
            )
        if self.source_urls:
            lines.append("依据：")
            lines.extend(f"- {url}" for url in self.source_urls)
        return "\n".join(lines)


@dataclass(frozen=True)
class MechanicsKnowledgeBase:
    sources: dict[str, SourceReference]
    rules: tuple[MechanicRule, ...]
    characters: dict[str, CharacterSpec]
    equipment: dict[str, EquipmentSpec]

    @classmethod
    def from_dict(cls, value: dict[str, Any], label: str = "mechanics") -> MechanicsKnowledgeBase:
        _only(value, {"schema_version", "sources", "rules", "characters", "equipment"}, label)
        schema_version = int(value.get("schema_version", 0))
        if schema_version not in {1, 2}:
            raise MechanicsValidationError(f"{label}.schema_version 仅支持 1 或 2。")
        source_items = [
            SourceReference.from_dict(
                _mapping(item, f"{label}.sources[{index}]"),
                f"{label}.sources[{index}]",
                strict_provenance=schema_version >= 2,
            )
            for index, item in enumerate(_list(value.get("sources", []), f"{label}.sources"), 1)
        ]
        sources = {source.id: source for source in source_items}
        if any(not source.id or not source.title for source in source_items):
            raise MechanicsValidationError(f"{label}.sources 的 id/title 不能为空。")
        if len(sources) != len(source_items):
            raise MechanicsValidationError(f"{label}.sources id 重复。")
        for source in source_items:
            missing_verified = sorted(set(source.verified_against) - set(sources))
            if missing_verified:
                raise MechanicsValidationError(
                    f"来源 {source.id}.verified_against 引用了未知来源："
                    f"{', '.join(missing_verified)}。"
                )
            invalid_verified = [
                source_id
                for source_id in source.verified_against
                if sources[source_id].use != "fact"
                or sources[source_id].authority not in {"official", "mooncell"}
            ]
            if invalid_verified:
                raise MechanicsValidationError(
                    f"来源 {source.id}.verified_against 只能引用 official/Mooncell 的 fact："
                    f"{', '.join(invalid_verified)}。"
                )
            missing_superseded = sorted(set(source.supersedes) - set(sources))
            if missing_superseded:
                raise MechanicsValidationError(
                    f"来源 {source.id}.supersedes 引用了未知来源："
                    f"{', '.join(missing_superseded)}。"
                )
        rules = tuple(
            MechanicRule.from_dict(
                _mapping(item, f"{label}.rules[{index}]"), f"{label}.rules[{index}]"
            )
            for index, item in enumerate(_list(value.get("rules", []), f"{label}.rules"), 1)
        )
        rule_ids = [rule.id for rule in rules]
        if any(not rule.id or not rule.name for rule in rules):
            raise MechanicsValidationError(f"{label}.rules 的 id/name 不能为空。")
        if len(rule_ids) != len(set(rule_ids)):
            raise MechanicsValidationError(f"{label}.rules id 重复。")
        character_items = [
            CharacterSpec.from_dict(
                _mapping(item, f"{label}.characters[{index}]"),
                f"{label}.characters[{index}]",
            )
            for index, item in enumerate(
                _list(value.get("characters", []), f"{label}.characters"), 1
            )
        ]
        characters = {character.id: character for character in character_items}
        if any(not character.id or not character.name for character in character_items):
            raise MechanicsValidationError(f"{label}.characters 的 id/name 不能为空。")
        if len(characters) != len(character_items):
            raise MechanicsValidationError(f"{label}.characters id 重复。")
        equipment_items = [
            EquipmentSpec.from_dict(
                _mapping(item, f"{label}.equipment[{index}]"),
                f"{label}.equipment[{index}]",
            )
            for index, item in enumerate(
                _list(value.get("equipment", []), f"{label}.equipment"), 1
            )
        ]
        equipment = {item.id: item for item in equipment_items}
        if len(equipment) != len(equipment_items):
            raise MechanicsValidationError(f"{label}.equipment id 重复。")

        def validate_sources(owner: str, source_ids: tuple[str, ...]) -> None:
            missing = sorted(set(source_ids) - set(sources))
            if missing:
                raise MechanicsValidationError(f"{owner} 引用了未知来源：{', '.join(missing)}。")

        for rule in rules:
            validate_sources(f"规则 {rule.id}", rule.sources)
            if rule.severity == "hard_block":
                factual = [
                    sources[source_id]
                    for source_id in rule.sources
                    if sources[source_id].use == "fact"
                    and sources[source_id].authority in {"official", "mooncell"}
                ]
                if not factual:
                    raise MechanicsValidationError(
                        f"硬阻断规则 {rule.id} 必须有 official/Mooncell 的 fact 来源。"
                    )
        for character in character_items:
            validate_sources(f"角色 {character.id}", character.sources)
            for ability in character.abilities:
                validate_sources(f"角色 {character.id} 能力 {ability.id}", ability.sources)
        for item in equipment_items:
            validate_sources(f"装备 {item.id}", item.sources)
            for ability in item.abilities:
                validate_sources(f"装备 {item.id} 能力 {ability.id}", ability.sources)
        return cls(sources, rules, characters, equipment)

    @classmethod
    def from_yaml(cls, path: Path) -> MechanicsKnowledgeBase:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.from_dict(_mapping(raw, str(path)), str(path))

    def source_issues(
        self,
        *,
        as_of: date | None = None,
        strategy_max_age_days: int = 180,
        target_server: str | None = None,
        source_ids: set[str] | None = None,
    ) -> tuple[str, ...]:
        if strategy_max_age_days < 1:
            raise MechanicsValidationError("strategy_max_age_days 必须至少为 1。")
        analysis_date = as_of or datetime.now(UTC).astimezone().date()
        selected = self.sources.values()
        if source_ids is not None:
            selected = (
                source for source_id, source in self.sources.items() if source_id in source_ids
            )
        issues = [
            issue
            for source in selected
            if (
                issue := source.freshness_issue(
                    as_of=analysis_date,
                    strategy_max_age_days=strategy_max_age_days,
                    target_server=target_server,
                )
            )
        ]
        return tuple(dict.fromkeys(issues))


class MechanicsEngine:
    def __init__(self, knowledge: MechanicsKnowledgeBase) -> None:
        self.knowledge = knowledge

    def _verified_abilities(
        self, snapshot: BattleSnapshot
    ) -> list[tuple[int, str, str, CharacterAbility]]:
        raw = snapshot.facts.get("party.verified_ability_effects", [])
        if not isinstance(raw, (list, tuple, set)):
            return []
        members = {member.position: member for member in snapshot.party}
        verified: list[tuple[int, str, str, CharacterAbility]] = []
        for evidence in raw:
            if not isinstance(evidence, str):
                continue
            parts = evidence.split(":")
            if len(parts) != 4:
                continue
            provider_kind, provider_id, raw_position, ability_id = parts
            try:
                position = int(raw_position)
            except ValueError:
                continue
            if provider_kind == "servant":
                member = members.get(position)
                character = self.knowledge.characters.get(provider_id)
                if member is None or member.character_id != provider_id or character is None:
                    continue
                ability = next(
                    (item for item in character.abilities if item.id == ability_id), None
                )
            else:
                item = self.knowledge.equipment.get(provider_id)
                if item is None or item.kind != provider_kind:
                    continue
                if position not in item.equipped_positions(snapshot.facts):
                    continue
                ability = next((item for item in item.abilities if item.id == ability_id), None)
            if ability is not None:
                verified.append((position, provider_id, provider_kind, ability))
        return verified

    def analyze(self, snapshot: BattleSnapshot) -> MechanicReport:
        active_capabilities = set(snapshot.facts.get("party.active_capabilities", []))
        capabilities: set[str] = set(active_capabilities)
        abilities: list[tuple[int, str, str, CharacterAbility]] = []
        warnings: list[str] = []
        used_sources: set[str] = set()
        for member in snapshot.party:
            # PartyMember positions 4..6 are roster/backline positions.  The current
            # runner can only address the three on-field servant slots, so a backline
            # provider must never satisfy a current-turn mechanic.
            if member.position not in range(1, 4):
                continue
            character = self.knowledge.characters.get(member.character_id)
            if character is None:
                warnings.append(
                    f"队伍位置 {member.position} 的角色 {member.character_id} 没有机制数据。"
                )
                continue
            used_sources.update(character.sources)
            for ability in character.abilities:
                if ability.available(
                    snapshot.facts,
                    member.position,
                    require_confirmed=True,
                ) and ability.preserves_plan(snapshot.facts, member.position):
                    abilities.append((member.position, character.id, "servant", ability))

        # Functional counters are capabilities, not command-code-only features.  A
        # servant skill/NP, equipped CE, Mystic Code, or the exact selected engraved
        # card may provide them.  Equipment predicates keep each effect scoped to its
        # actual holder and activation timing.
        party_positions = {
            member.position for member in snapshot.party if member.position in range(1, 4)
        }
        for item in self.knowledge.equipment.values():
            positions = tuple(
                position
                for position in item.equipped_positions(snapshot.facts)
                if position == 0 or position in party_positions
            )
            if not positions:
                continue
            used_sources.update(item.sources)
            for position in positions:
                for ability in item.abilities:
                    if not ability.available(
                        snapshot.facts,
                        position,
                        require_confirmed=True,
                    ) or not ability.preserves_plan(snapshot.facts, position):
                        continue
                    used_sources.update(ability.sources)
                    abilities.append((position, item.id, item.kind, ability))
        verified_abilities = self._verified_abilities(snapshot)

        matched: list[str] = []
        blockers: list[str] = []
        actions: list[ActionCandidate] = []
        for rule in self.knowledge.rules:
            accepted_triggers = (
                _TRIGGERS
                if snapshot.trigger == "observed"
                else {"any", "observed", snapshot.trigger}
            )
            if rule.trigger not in accepted_triggers:
                continue
            if not all(predicate.matches(snapshot.facts) for predicate in rule.when):
                continue
            matched.append(rule.id)
            used_sources.update(rule.sources)
            scoped_capabilities = {
                counter.capability
                for counter in rule.counters
                if counter.coverage != "none"
            }
            rule_capabilities = set(capabilities) - scoped_capabilities
            eligible: dict[str, list[tuple[int, str, str, CharacterAbility]]] = {}
            verified_capabilities: set[str] = set()
            for counter in rule.counters:
                if counter.coverage in {"planned_attackers", "affected_allies"}:
                    required_positions = snapshot.facts.get(counter.positions_fact)
                    if (
                        not isinstance(required_positions, (list, tuple, set))
                        or not required_positions
                        or any(
                            not isinstance(item, int)
                            or isinstance(item, bool)
                            or item not in range(1, 4)
                            for item in required_positions
                        )
                        or not set(required_positions).issubset(party_positions)
                    ):
                        continue
                matches = [
                    (position, provider_id, provider_kind, ability)
                    for position, provider_id, provider_kind, ability in abilities
                    if counter.capability in ability.capabilities
                    and ability.covers(
                        counter,
                        snapshot.facts,
                        position,
                        provider_id,
                    )
                ]
                if matches:
                    eligible[counter.capability] = matches
                    rule_capabilities.add(counter.capability)
                if any(
                    counter.capability in ability.capabilities
                    and ability.covers(counter, snapshot.facts, position, provider_id)
                    for position, provider_id, _provider_kind, ability in verified_abilities
                ):
                    verified_capabilities.add(counter.capability)
                    rule_capabilities.add(counter.capability)
            missing_all = sorted(set(rule.requires_all) - rule_capabilities)
            any_met = not rule.requires_any or bool(
                set(rule.requires_any) & rule_capabilities
            )
            if rule.severity == "hard_block" and (missing_all or not any_met):
                details: list[str] = []
                if missing_all:
                    details.append("缺少全部能力：" + "、".join(missing_all))
                if not any_met:
                    details.append("至少需要一种：" + "、".join(rule.requires_any))
                blockers.append(f"{rule.name}（{'；'.join(details)}）")
            elif rule.severity in {"warning", "hard_block"}:
                warnings.append(rule.name + (f"：{rule.notes}" if rule.notes else ""))

            for counter in sorted(rule.counters, key=lambda item: item.priority, reverse=True):
                if counter.capability in verified_capabilities or (
                    counter.coverage == "none"
                    and counter.capability in active_capabilities
                ):
                    continue
                for position, provider_id, provider_kind, ability in eligible.get(
                    counter.capability, []
                ):
                    if ability.kind in {"passive", "craft_essence", "command_code"}:
                        continue
                    actions.append(
                        ActionCandidate(
                            rule.id,
                            counter.capability,
                            provider_id,
                            ability.id,
                            position,
                            counter.priority,
                            ability.script_command(position, snapshot.facts),
                            counter.notes or ability.notes,
                            provider_kind,
                        )
                    )
        deduplicated: dict[tuple[str, str, str, str, int], ActionCandidate] = {}
        for action in actions:
            key = (
                action.rule_id,
                action.provider_kind,
                action.character_id,
                action.ability_id,
                action.position,
            )
            previous = deduplicated.get(key)
            if previous is None or action.priority > previous.priority:
                deduplicated[key] = action
        source_urls = tuple(
            self.knowledge.sources[source_id].url
            for source_id in sorted(used_sources)
            if source_id in self.knowledge.sources
        )
        provenance_issues = self.knowledge.source_issues(
            target_server=str(snapshot.facts.get("game.server", "")) or None,
            source_ids=used_sources,
        )
        warnings.extend(provenance_issues)
        return MechanicReport(
            tuple(matched),
            tuple(dict.fromkeys(blockers)),
            tuple(dict.fromkeys(warnings)),
            tuple(sorted(deduplicated.values(), key=lambda item: item.priority, reverse=True)),
            tuple(dict.fromkeys(source_urls)),
            provenance_issues,
        )
