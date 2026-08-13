from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field


@dataclass(frozen=True)
class QuestNode:
    """A stable navigation layer; leaves are resolved from Mooncell at runtime."""

    id: str
    label: str
    mooncell_query: str = ""
    children: tuple[QuestNode, ...] = field(default_factory=tuple)

    def walk(self) -> Iterator[QuestNode]:
        yield self
        for child in self.children:
            yield from child.walk()


def quest_tree() -> QuestNode:
    """The complete FGO content taxonomy, independent of release schedule.

    A concrete quest is deliberately a runtime Mooncell result rather than a
    hard-coded claim: events, chapter progressions and CN availability change.
    """

    main_story = QuestNode(
        "main",
        "主线物语",
        "主线物语 关卡配置",
        (
            QuestNode(
                "part1",
                "第一部：特异点",
                "主线 特异点 关卡配置",
                (
                    QuestNode("fuyuki", "特异点 F：冬木", "燃烧污染都市 冬木 关卡配置"),
                    QuestNode(
                        "orleans", "第一特异点：奥尔良", "第一特异点 邪龙百年战争 奥尔良 关卡配置"
                    ),
                    QuestNode(
                        "septem", "第二特异点：七丘", "第二特异点 永续疯狂帝国 七丘之城 关卡配置"
                    ),
                    QuestNode(
                        "okeanos",
                        "第三特异点：俄刻阿诺斯",
                        "第三特异点 封锁终局四海 俄刻阿诺斯 关卡配置",
                    ),
                    QuestNode(
                        "london", "第四特异点：伦敦", "第四特异点 死界魔雾都市 伦敦 关卡配置"
                    ),
                    QuestNode(
                        "america", "第五特异点：北美", "第五特异点 北美神话大战 合众为一 关卡配置"
                    ),
                    QuestNode(
                        "camelot", "第六特异点：卡美洛", "第六特异点 神圣圆桌领域 卡美洛 关卡配置"
                    ),
                    QuestNode(
                        "babylonia",
                        "第七特异点：巴比伦尼亚",
                        "第七特异点 绝对魔兽战线 巴比伦尼亚 关卡配置",
                    ),
                    QuestNode(
                        "solomon",
                        "终局特异点：冠位时间神殿",
                        "终局特异点 冠位时间神殿 所罗门 关卡配置",
                    ),
                ),
            ),
            QuestNode(
                "epic",
                "1.5 部：亚种特异点",
                "亚种特异点 关卡配置",
                (
                    QuestNode("shinjuku", "恶性隔绝魔境：新宿", "恶性隔绝魔境 新宿 关卡配置"),
                    QuestNode("agartha", "传承地底世界：雅戈泰", "传承地底世界 雅戈泰 关卡配置"),
                    QuestNode("shimousa", "尸山血河舞台：下总国", "尸山血河舞台 下总国 关卡配置"),
                    QuestNode("salem", "禁忌降临庭园：塞勒姆", "禁忌降临庭园 塞勒姆 关卡配置"),
                ),
            ),
            QuestNode(
                "lostbelt",
                "第二部：异闻带",
                "异闻带 关卡配置",
                (
                    QuestNode("lb1", "Lostbelt No.1", "Lostbelt No.1 关卡配置"),
                    QuestNode("lb2", "Lostbelt No.2", "Lostbelt No.2 关卡配置"),
                    QuestNode("lb3", "Lostbelt No.3", "Lostbelt No.3 关卡配置"),
                    QuestNode("lb4", "Lostbelt No.4", "Lostbelt No.4 关卡配置"),
                    QuestNode("lb5", "Lostbelt No.5", "Lostbelt No.5 关卡配置"),
                    QuestNode("lb6", "Lostbelt No.6", "Lostbelt No.6 关卡配置"),
                    QuestNode("lb7", "Lostbelt No.7", "Lostbelt No.7 关卡配置"),
                ),
            ),
            QuestNode("interludes", "第二部后篇 / 主线物语", "主线物语 关卡配置"),
            QuestNode("ordeal", "奏章 / Ordeal Call", "Ordeal Call 关卡配置"),
            QuestNode("final", "终章 / 人理终点", "终章 关卡配置"),
        ),
    )
    repeatable = QuestNode(
        "repeatable",
        "周回与常驻",
        "关卡配置",
        (
            QuestNode("free", "自由关卡", "自由关卡 关卡配置"),
            QuestNode("daily", "每日关卡 / 修炼场", "每日关卡 修炼场 关卡配置"),
            QuestNode("whitepaper", "白纸化地球", "白纸化地球 关卡配置"),
            QuestNode("grand", "冠位戴冠战", "冠位戴冠战 关卡配置"),
            QuestNode("main-interlude", "主线物语 / Main Interlude", "主线物语 关卡配置"),
        ),
    )
    events = QuestNode(
        "events",
        "活动与限时内容",
        "活动 关卡配置",
        (
            QuestNode("current-event", "当期活动", "FGO 国服 活动 关卡配置"),
            QuestNode("rerun", "复刻 / 往期活动", "活动 关卡配置"),
            QuestNode("lottery", "无限池 / 箱子活动", "无限池 关卡配置"),
            QuestNode("raid", "团体战 / Raid", "Raid 关卡配置"),
            QuestNode("challenge", "高难 / 超高难", "高难 关卡配置"),
            QuestNode("grail-front", "圣杯战线", "圣杯战线 关卡配置"),
        ),
    )
    servant_content = QuestNode(
        "servant",
        "从者相关",
        "从者关卡",
        (
            QuestNode("interlude", "幕间物语", "幕间物语 关卡配置"),
            QuestNode("rankup", "强化关卡", "强化关卡 关卡配置"),
            QuestNode("trial", "体验关卡", "体验关卡 关卡配置"),
        ),
    )
    return QuestNode(
        "fgo", "FGO 全关卡", "关卡配置", (main_story, repeatable, events, servant_content)
    )
