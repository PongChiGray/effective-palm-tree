from __future__ import annotations

import re

AUTO_FORMATION_RULE = (
    "安全规则：永远不使用 FGO 的‘自动编成’；请选择已保存的手动编队，或逐个配置队伍成员。"
)

_AUTO_FORMATION_MARKERS = (
    "自动编成",
    "自动组队",
    "自动配队",
    "一键编成",
    "autoformation",
    "automaticformation",
    "autoparty",
    "automaticparty",
    "autoteam",
)


def is_auto_formation_reference(value: object) -> bool:
    """Return whether a label/template explicitly refers to automatic formation."""
    normalized = re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", str(value).casefold())
    return any(marker in normalized for marker in _AUTO_FORMATION_MARKERS)


def forbid_auto_formation(value: object, *, context: str = "操作") -> None:
    """Enforce the project-wide rule before an input can reach ADB."""
    if is_auto_formation_reference(value):
        raise ValueError(f"{AUTO_FORMATION_RULE}（{context}：{value}）")
