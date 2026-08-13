"""Revision-aware, read-only Mooncell quest catalogue.

This module separates a page being visible on the CN server from it being
safe to automate. It never sends ADB input, edits Mooncell, or invents a CN
date by applying a fixed offset to a JP date.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Iterable

from .mooncell import MooncellArticle, MooncellClient, MooncellPageRevision


_DATE_RE = re.compile(
    r"(?P<year>20\d{2})\s*(?:年|[-/.])\s*(?P<month>\d{1,2})\s*(?:月|[-/.])\s*(?P<day>\d{1,2})\s*日?"
)
_CN_MARKERS = ("国服", "简中", "中文服务器", "cn")
_JP_MARKERS = ("日服", "日版", "日本服务器", "jp")
_END_MARKERS = ("结束", "关闭", "截止", "end")


@dataclass(frozen=True)
class QuestRecord:
    title: str
    page_id: int
    url: str
    revision_id: int
    revised_at: str | None
    content_hash: str
    snippet: str
    cn_start: str | None
    cn_end: str | None
    jp_start: str | None
    jp_end: str | None
    cn_status: str
    jp_status: str
    review_status: str
    release_source_url: str

    @property
    def cn_selectable(self) -> bool:
        """A catalogue filter only; this is never an automation approval."""
        return self.cn_status == "available"


@dataclass(frozen=True)
class QuestChange:
    kind: str
    title: str
    detail: str


@dataclass(frozen=True)
class QuestSyncResult:
    query: str
    fetched_at: str
    records: tuple[QuestRecord, ...]
    changes: tuple[QuestChange, ...]
    cache_path: Path

    def format(self, server: str = "both") -> str:
        if server not in {"cn", "jp", "both"}:
            raise ValueError("server must be cn, jp, or both")
        lines = [f"Mooncell quest sync: {self.query}", f"cache: {self.cache_path}"]
        if self.changes:
            lines.append("changes:")
            lines.extend(
                f"- [{change.kind}] {change.title}: {change.detail}" for change in self.changes
            )
        else:
            lines.append("changes: no page revision or availability changes")
        if server in {"cn", "both"}:
            lines.append("CN:")
            lines.extend(_format_record(record, "cn") for record in self.records)
        if server in {"jp", "both"}:
            lines.append("JP forecast:")
            lines.extend(_format_record(record, "jp") for record in self.records)
        lines.append(
            "available only reflects a parsed page date. Pages remain review-required and cannot approve automation."
        )
        return "\n".join(lines)


def _format_record(record: QuestRecord, server: str) -> str:
    status = record.cn_status if server == "cn" else record.jp_status
    start = record.cn_start if server == "cn" else record.jp_start
    return (
        f"- {record.title} [{status}] start: {start or 'not parsed'}; "
        f"quest: {record.url}; release source: {record.release_source_url}"
    )


class QuestCatalogService:
    """Synchronise query results while retaining an auditable local diff."""

    def __init__(self, cache_directory: Path, client: MooncellClient | None = None) -> None:
        self.cache_directory = cache_directory
        self.client = client or MooncellClient()

    def sync(
        self,
        query: str,
        *,
        limit: int = 12,
        today: date | None = None,
    ) -> QuestSyncResult:
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("quest query must not be empty")
        if not 1 <= limit <= 50:
            raise ValueError("limit must be between 1 and 50")
        current_day = today or datetime.now(UTC).date()
        path = self.cache_path_for(normalized_query)
        previous = self._load(path)
        records = tuple(
            self._record(article, self.client.page_revision(article), current_day)
            for article in self.client.search(normalized_query, limit=limit)
        )
        result = QuestSyncResult(
            query=normalized_query,
            fetched_at=datetime.now(UTC).isoformat(),
            records=records,
            changes=self._diff(previous, records),
            cache_path=path,
        )
        self._save(result)
        return result

    def cache_path_for(self, query: str) -> Path:
        digest = hashlib.sha256(query.encode("utf-8")).hexdigest()[:16]
        return self.cache_directory / f"{digest}.json"

    def _record(
        self, article: MooncellArticle, revision: MooncellPageRevision, today: date
    ) -> QuestRecord:
        release_revision, windows = self._release_windows(article, revision)
        cn_start, cn_end = windows["cn"]
        jp_start, jp_end = windows["jp"]
        return QuestRecord(
            title=revision.title,
            page_id=revision.page_id,
            url=revision.url,
            revision_id=revision.revision_id,
            revised_at=revision.revised_at.isoformat() if revision.revised_at else None,
            content_hash=hashlib.sha256(
                (revision.wikitext + "\n" + release_revision.wikitext).encode("utf-8")
            ).hexdigest(),
            snippet=article.snippet,
            cn_start=_date_text(cn_start),
            cn_end=_date_text(cn_end),
            jp_start=_date_text(jp_start),
            jp_end=_date_text(jp_end),
            cn_status=_availability(cn_start, cn_end, today),
            jp_status=_availability(jp_start, jp_end, today),
            review_status="review-required",
            release_source_url=release_revision.url,
        )

    def _release_windows(
        self, article: MooncellArticle, revision: MooncellPageRevision
    ) -> tuple[MooncellPageRevision, dict[str, tuple[date | None, date | None]]]:
        windows = _extract_release_windows(revision.wikitext)
        if windows["cn"][0] is not None or windows["jp"][0] is not None or "/" not in article.title:
            return revision, windows
        parent_title = article.title.rsplit("/", 1)[0]
        parent = next(
            (candidate for candidate in self.client.search(parent_title, limit=12) if candidate.title == parent_title),
            None,
        )
        if parent is None:
            return revision, windows
        parent_revision = self.client.page_revision(parent)
        parent_windows = _extract_release_windows(parent_revision.wikitext)
        return parent_revision, parent_windows

    def _load(self, path: Path) -> tuple[QuestRecord, ...]:
        if not path.exists():
            return ()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("schema_version") != 2:
                return ()
            return tuple(QuestRecord(**item) for item in payload.get("records", []))
        except (OSError, ValueError, TypeError):
            return ()

    def _save(self, result: QuestSyncResult) -> None:
        self.cache_directory.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 2,
            "query": result.query,
            "fetched_at": result.fetched_at,
            "records": [asdict(record) for record in result.records],
        }
        temporary = result.cache_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(result.cache_path)

    @staticmethod
    def _diff(previous: Iterable[QuestRecord], current: Iterable[QuestRecord]) -> tuple[QuestChange, ...]:
        old_by_id = {record.page_id: record for record in previous}
        new_by_id = {record.page_id: record for record in current}
        changes: list[QuestChange] = []
        for page_id, record in new_by_id.items():
            old = old_by_id.get(page_id)
            if old is None:
                changes.append(QuestChange("added", record.title, "first local snapshot"))
            elif old.content_hash != record.content_hash or old.revision_id != record.revision_id:
                changes.append(QuestChange("updated", record.title, "Mooncell page revision changed"))
            elif (old.cn_status, old.jp_status) != (record.cn_status, record.jp_status):
                changes.append(QuestChange("availability", record.title, "date status changed"))
        for page_id, record in old_by_id.items():
            if page_id not in new_by_id:
                changes.append(QuestChange("no-longer-matched", record.title, "not returned by this query"))
        return tuple(changes)


def _extract_release_windows(text: str) -> dict[str, tuple[date | None, date | None]]:
    values: dict[str, dict[str, date | None]] = {
        "cn": {"start": None, "end": None},
        "jp": {"start": None, "end": None},
    }
    lowered = text.lower()
    for match in _DATE_RE.finditer(text):
        parsed = date(int(match["year"]), int(match["month"]), int(match["day"]))
        # Server labels on Mooncell are normally written before their date.
        # Looking past this date could accidentally attribute it to the next
        # server label in the same sentence (for example CN ... ; JP ...).
        context = lowered[max(0, match.start() - 100) : match.start()]
        server = _server_from_context(context)
        if server is None:
            continue
        kind = "end" if any(marker in context for marker in _END_MARKERS) else "start"
        existing = values[server][kind]
        if existing is None or (kind == "start" and parsed < existing) or (kind == "end" and parsed > existing):
            values[server][kind] = parsed
    return {server: (entry["start"], entry["end"]) for server, entry in values.items()}


def _server_from_context(context: str) -> str | None:
    cn_index = max((context.rfind(marker) for marker in _CN_MARKERS), default=-1)
    jp_index = max((context.rfind(marker) for marker in _JP_MARKERS), default=-1)
    if cn_index < 0 and jp_index < 0:
        return None
    return "cn" if cn_index > jp_index else "jp"


def _availability(start: date | None, end: date | None, today: date) -> str:
    if start is None:
        return "unknown"
    if today < start:
        return "scheduled"
    if end is not None and today > end:
        return "ended"
    return "available"


def _date_text(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None
