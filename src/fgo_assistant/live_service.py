from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .account_scan import RosterEndReached, RosterHit, RosterScanner, ScanLayout
from .adb import ADBClient
from .mooncell import MooncellArticle, MooncellClient
from .planner import TeamPlanner
from .recipe import load_recipe, load_roster


@dataclass(frozen=True)
class AccountSnapshot:
    created_at: str
    serial: str
    width: int
    height: int
    pages_scanned: int
    identified_servants: tuple[str, ...]
    unknown_fingerprints: tuple[str, ...]
    hits: tuple[RosterHit, ...]

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        return path


@dataclass(frozen=True)
class LiveTaskAnalysis:
    query: str
    requested_runs: int
    mooncell_matches: tuple[MooncellArticle, ...]
    account_snapshot: AccountSnapshot | None
    recommended_team: tuple[str, ...]
    summary: str


class LiveAccountService:
    """Coordinates an on-device roster scan and a read-only quest preflight.

    This service deliberately stays outside the game process: it obtains normal
    ADB screenshots, sends normal scroll input only when a full scan is requested,
    and writes its private cache below `.fgo-assistant/`.
    """

    def __init__(
        self,
        adb: ADBClient,
        scanner: RosterScanner,
        layout: ScanLayout,
        cache_dir: Path,
        mooncell: MooncellClient | None = None,
    ) -> None:
        self.adb = adb
        self.scanner = scanner
        self.layout = layout
        self.cache_dir = cache_dir
        self.mooncell = mooncell or MooncellClient()

    @staticmethod
    def _page_key(screen: np.ndarray, layout: ScanLayout) -> bytes:
        """Fingerprint just the scanned grid, not the scrollbar or chrome."""
        gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        height, width = gray.shape[:2]
        x, y, grid_width, grid_height = layout.grid.pixels(width, height)
        gray = gray[y : y + grid_height, x : x + grid_width]
        # A small thresholded image tolerates blinking cursors and resource counters.
        reduced = cv2.resize(gray, (32, 18), interpolation=cv2.INTER_AREA)
        return (reduced > int(reduced.mean())).astype(np.uint8).tobytes()

    def scan(
        self,
        *,
        pages: int = 1,
        scroll: bool = False,
        stop_event: threading.Event | None = None,
        progress: Callable[[int, int, int, int], None] | None = None,
    ) -> AccountSnapshot:
        if pages < 1:
            raise ValueError("扫描页数必须至少为 1。")
        if pages > 1 and not scroll:
            raise ValueError("多页扫描会滑动从者列表；请显式启用 scroll。")
        serial = self.adb.ensure_ready()
        identified: set[str] = set()
        unknown: set[str] = set()
        hits: list[RosterHit] = []
        seen_pages: set[bytes] = set()
        no_new_pages = 0
        seen_fingerprints: set[str] = set()
        dimensions = (0, 0)
        completed_pages = 0
        reached_end = False

        for page in range(pages):
            if stop_event and stop_event.is_set():
                raise RuntimeError("用户已停止账号扫描。")
            screen = self.adb.screenshot()
            dimensions = (screen.shape[1], screen.shape[0])
            self.scanner.validate_screen(screen, self.layout)
            page_key = self._page_key(screen, self.layout)
            if page_key in seen_pages:
                break
            seen_pages.add(page_key)
            try:
                page_hits = self.scanner.scan_visible(screen, self.layout)
            except RosterEndReached:
                # Stop normally and keep every preceding page. Never swipe
                # again once the scan has crossed into another card category.
                reached_end = True
                break
            new_items = 0
            for hit in page_hits:
                if hit.fingerprint in seen_fingerprints:
                    continue
                seen_fingerprints.add(hit.fingerprint)
                hits.append(hit)
                if hit.servant_id:
                    before = len(identified)
                    identified.add(hit.servant_id)
                    new_items += len(identified) - before
                else:
                    before = len(unknown)
                    unknown.add(hit.fingerprint)
                    new_items += len(unknown) - before
            completed_pages += 1
            if progress:
                progress(completed_pages, pages, len(identified), len(unknown))
            no_new_pages = no_new_pages + 1 if new_items == 0 else 0
            if page == pages - 1 or no_new_pages >= 2:
                break
            width, height = dimensions
            self.adb.swipe(
                (width // 2, round(height * 0.82)), (width // 2, round(height * 0.28)), 550
            )
            time.sleep(0.7)

        if reached_end and not hits:
            raise ValueError("当前页没有可采集的从者；请切回从者一览顶部后重新扫描。")

        return AccountSnapshot(
            created_at=datetime.now(UTC).isoformat(),
            serial=serial,
            width=dimensions[0],
            height=dimensions[1],
            pages_scanned=completed_pages,
            identified_servants=tuple(sorted(identified)),
            unknown_fingerprints=tuple(sorted(unknown)),
            hits=tuple(hits),
        )

    def scan_and_save(
        self,
        *,
        pages: int = 1,
        scroll: bool = False,
        stop_event: threading.Event | None = None,
        progress: Callable[[int, int, int, int], None] | None = None,
    ) -> tuple[AccountSnapshot, Path]:
        snapshot = self.scan(
            pages=pages, scroll=scroll, stop_event=stop_event, progress=progress
        )
        path = self.cache_dir / "account-snapshot.json"
        return snapshot, snapshot.save(path)

    def analyze(
        self,
        query: str,
        runs: int,
        *,
        snapshot: AccountSnapshot | None = None,
        profile_path: Path | None = None,
        recipe_path: Path | None = None,
    ) -> LiveTaskAnalysis:
        if not query.strip():
            raise ValueError("请输入关卡或剧情节点名称。")
        if runs < 1:
            raise ValueError("执行次数必须至少为 1。")
        matches = tuple(self.mooncell.search(query))
        team_names: tuple[str, ...] = ()
        profile_servants = []
        if profile_path and profile_path.exists():
            profile_servants = load_roster(profile_path)
            if snapshot is not None:
                detected = set(snapshot.identified_servants)
                profile_servants = [
                    servant for servant in profile_servants if servant.id in detected
                ]
        if profile_servants and recipe_path and recipe_path.exists():
            candidates = TeamPlanner().rank(
                profile_servants, load_recipe(recipe_path).quest, limit=1
            )
            if candidates:
                team_names = tuple(servant.name for servant in candidates[0].servants)

        scan_text = "尚未扫描账号。"
        if snapshot:
            scan_text = f"账号扫描：已识别 {len(snapshot.identified_servants)} 名，待确认 {len(snapshot.unknown_fingerprints)} 张。"
        profile_text = (
            f"已用 {len(profile_servants)} 名实时确认的角色参与计算。"
            if profile_servants
            else "尚未得到可用于精确计算的实时确认角色与练度数据。"
        )
        plan_text = (
            f"稳定候选：{' / '.join(team_names)}。" if team_names else "尚未取得可验证的稳定配队。"
        )
        return LiveTaskAnalysis(
            query, runs, matches, snapshot, team_names, f"{scan_text} {profile_text} {plan_text}"
        )
