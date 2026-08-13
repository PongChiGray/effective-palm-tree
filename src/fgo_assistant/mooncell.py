from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from html import unescape
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class MooncellError(RuntimeError):
    pass


@dataclass(frozen=True)
class MooncellArticle:
    title: str
    page_id: int
    snippet: str
    url: str


@dataclass(frozen=True)
class MooncellPageRevision:
    """One immutable, read-only Mooncell page revision."""

    title: str
    page_id: int
    url: str
    revision_id: int
    revised_at: datetime | None
    wikitext: str


class MooncellClient:
    """Small read-only MediaWiki client for fresh Mooncell references.

    The client never submits edits or account data. It deliberately returns raw
    page text alongside search results: quest parsers must remain reviewable,
    because a prose page may contain route-specific caveats that a generic parser
    cannot safely infer.
    """

    API_URL = "https://fgo.wiki/api.php"

    def __init__(self, timeout: float = 15) -> None:
        self.timeout = timeout

    def _get(self, parameters: dict[str, Any]) -> dict[str, Any]:
        query = urlencode({"format": "json", "formatversion": "2", **parameters})
        request = Request(
            f"{self.API_URL}?{query}",
            headers={"User-Agent": "FgoMuMuAssistant/0.1 (local personal assistant)"},
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
            raise MooncellError(f"Mooncell 查询失败：{error}") from error

    def search(self, query: str, limit: int = 8) -> list[MooncellArticle]:
        data = self._get({"action": "query", "list": "search", "srsearch": query, "srlimit": limit})
        return [
            MooncellArticle(
                title=item["title"],
                page_id=int(item["pageid"]),
                snippet=item.get("snippet", ""),
                url=f"https://fgo.wiki/w/{item['title'].replace(' ', '_')}",
            )
            for item in data.get("query", {}).get("search", [])
        ]

    def page_revision(self, article: MooncellArticle) -> MooncellPageRevision:
        """Fetch page metadata and source text in one read-only request."""
        data = self._get(
            {
                "action": "query",
                "pageids": article.page_id,
                "prop": "info|revisions",
                "inprop": "url",
                "rvprop": "ids|timestamp|content",
                "rvslots": "main",
            }
        )
        pages = data.get("query", {}).get("pages", [])
        if not pages or pages[0].get("missing"):
            raise MooncellError(f"Mooncell page not found: {article.title}")
        page = pages[0]
        revisions = page.get("revisions", [])
        if not revisions:
            raise MooncellError(f"Mooncell page has no revision: {article.title}")
        revision = revisions[0]
        content = revision.get("slots", {}).get("main", {}).get("content")
        if content is None:
            raise MooncellError(f"Mooncell page has no source text: {article.title}")
        timestamp = revision.get("timestamp")
        return MooncellPageRevision(
            title=str(page.get("title", article.title)),
            page_id=int(page.get("pageid", article.page_id)),
            url=str(page.get("fullurl", article.url)),
            revision_id=int(revision["revid"]),
            revised_at=datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
            if timestamp
            else None,
            wikitext=str(content),
        )

    def wikitext(self, title: str) -> str:
        data = self._get({"action": "parse", "page": title, "prop": "wikitext"})
        try:
            return str(data["parse"]["wikitext"])
        except KeyError as error:
            raise MooncellError(f"Mooncell 未返回页面《{title}》的文本。") from error

    def rendered_html(self, title: str) -> str:
        """Return Mooncell's rendered page for tables maintained by templates.

        Material drop efficiencies are expanded by Mooncell templates and are
        therefore absent from raw wikitext.  This remains a read-only request;
        callers retain the material page URL in every recommendation so the
        user can review data that may change with a game update.
        """
        data = self._get({"action": "parse", "page": title, "prop": "text"})
        try:
            return str(data["parse"]["text"])
        except KeyError as error:
            raise MooncellError(f"Mooncell 未返回页面《{title}》的渲染内容。") from error

    def material_icon_url(self, title: str) -> str:
        """Locate the primary material icon from a rendered material page."""
        html = self.rendered_html(title)
        match = re.search(r"<img[^>]+\bsrc=[\"']([^\"']+)[\"']", html, re.IGNORECASE)
        if not match:
            raise MooncellError(f"Mooncell 未在《{title}》中提供可下载的材料图标。")
        url = unescape(match.group(1))
        if url.startswith("//"):
            return f"https:{url}"
        if url.startswith("/"):
            return f"https://fgo.wiki{url}"
        return url

    def page_image_url(self, title: str) -> str:
        """Return the first rendered page image; useful for gallery-style reference scans."""
        html = self.rendered_html(title)
        matches = re.findall(r"<img[^>]+\bsrc=[\"']([^\"']+)[\"']", html, re.IGNORECASE)
        for raw_url in matches:
            url = unescape(raw_url)
            if url.lower().endswith(".svg") or ".svg?" in url.lower():
                continue
            if "thumb/" not in url or "/300px-" not in url:
                continue
            if url.startswith("//"):
                return f"https:{url}"
            if url.startswith("/"):
                return f"https://fgo.wiki{url}"
            return url
        if matches:
            url = unescape(matches[0])
            if url.startswith("//"):
                return f"https:{url}"
            if url.startswith("/"):
                return f"https://fgo.wiki{url}"
            return url
        raise MooncellError(f"Mooncell 未在《{title}》中提供可下载的页面图片。")

    def download_bytes(self, url: str) -> bytes:
        """Download one public Mooncell media asset without sending account data."""
        request = Request(
            url,
            headers={"User-Agent": "FgoMuMuAssistant/0.1 (local personal assistant)"},
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return response.read()
        except (HTTPError, URLError, TimeoutError) as error:
            raise MooncellError(f"Mooncell 素材下载失败：{error}") from error

    def page_url(self, title: str) -> str:
        return f"https://fgo.wiki/w/{title.replace(' ', '_')}"
