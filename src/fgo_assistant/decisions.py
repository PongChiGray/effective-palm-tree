from __future__ import annotations

from dataclasses import dataclass

from .planner import TeamPlanner
from .types import Quest, Servant, TeamCandidate


@dataclass(frozen=True)
class StoryOption:
    """One player-facing dialogue option and its verified battle consequence."""

    id: str
    label: str
    quest: Quest
    mooncell_page: str
    notes: str = ""


@dataclass(frozen=True)
class StoryRecommendation:
    option: StoryOption
    candidate: TeamCandidate | None
    explanation: str


class StoryAdvisor:
    """Ranks known dialogue branches against the current local account roster."""

    def __init__(self, planner: TeamPlanner | None = None) -> None:
        self.planner = planner or TeamPlanner()

    def recommend(
        self, options: list[StoryOption], roster: list[Servant]
    ) -> list[StoryRecommendation]:
        recommendations: list[StoryRecommendation] = []
        for option in options:
            candidates = self.planner.rank(roster, option.quest, limit=1)
            candidate = candidates[0] if candidates else None
            if candidate:
                names = " / ".join(servant.name for servant in candidate.servants)
                text = f"最低随机伤害也可清场；候选：{names}。"
            else:
                text = "当前账号没有可确认稳定清场的三面宝具队；不要自动选择此分支。"
            if option.notes:
                text = f"{text} {option.notes}"
            recommendations.append(StoryRecommendation(option, candidate, text))
        return sorted(
            recommendations,
            key=lambda result: result.candidate.score if result.candidate else float("-inf"),
            reverse=True,
        )
