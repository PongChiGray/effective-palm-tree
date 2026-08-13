from datetime import UTC, date, datetime

from fgo_assistant.mooncell import MooncellArticle, MooncellPageRevision
from fgo_assistant.quest_catalog import QuestCatalogService


class FakeMooncell:
    def __init__(self, text: str, *, revision_id: int = 1) -> None:
        self.text = text
        self.revision_id = revision_id

    def search(self, query: str, limit: int = 12) -> list[MooncellArticle]:
        return [MooncellArticle("测试关卡", 42, "测试", "https://fgo.wiki/w/测试关卡")]

    def page_revision(self, article: MooncellArticle) -> MooncellPageRevision:
        return MooncellPageRevision(
            article.title,
            article.page_id,
            article.url,
            self.revision_id,
            datetime(2026, 8, 11, tzinfo=UTC),
            self.text,
        )


def test_sync_tracks_cn_and_jp_dates_without_fixed_offset(tmp_path) -> None:
    client = FakeMooncell("国服开放时间：2026年8月10日；日服开放时间：2025年8月3日")
    service = QuestCatalogService(tmp_path, client)  # type: ignore[arg-type]

    result = service.sync("测试", today=date(2026, 8, 11))

    record = result.records[0]
    assert record.cn_status == "available"
    assert record.jp_status == "available"
    assert record.cn_start == "2026-08-10"
    assert record.jp_start == "2025-08-03"
    assert record.review_status == "review-required"
    assert [change.kind for change in result.changes] == ["added"]


def test_sync_reports_page_revision_changes(tmp_path) -> None:
    client = FakeMooncell("国服开放时间：2026年8月10日", revision_id=1)
    service = QuestCatalogService(tmp_path, client)  # type: ignore[arg-type]
    service.sync("测试", today=date(2026, 8, 11))

    client.revision_id = 2
    client.text = "国服开放时间：2026年8月10日；日服开放时间：2025年8月3日"
    changed = service.sync("测试", today=date(2026, 8, 11))

    assert [(change.kind, change.title) for change in changed.changes] == [("updated", "测试关卡")]


def test_missing_cn_date_stays_unknown_instead_of_being_predicted(tmp_path) -> None:
    client = FakeMooncell("日服开放时间：2026年9月1日")
    service = QuestCatalogService(tmp_path, client)  # type: ignore[arg-type]

    result = service.sync("测试", today=date(2026, 8, 11))

    assert result.records[0].cn_status == "unknown"
    assert result.records[0].jp_status == "scheduled"
    assert "JP forecast" in result.format("both")
