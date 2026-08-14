"""Safe cleanup of generated FGO Assistant artifacts.

The assistant keeps user-confirmed reviews and current snapshots locally.  This
module deliberately never includes those paths in a cleanup plan.  Everything
it does include can be recreated by syncing Mooncell, scanning again, or
building the executable again.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CleanupItem:
    """One vetted generated file or directory eligible for deletion."""

    path: Path
    category: str
    size_bytes: int


@dataclass(frozen=True)
class CleanupReport:
    items: tuple[CleanupItem, ...]

    @property
    def size_bytes(self) -> int:
        return sum(item.size_bytes for item in self.items)

    @property
    def count(self) -> int:
        return len(self.items)

    def summary(self) -> str:
        if not self.items:
            return "没有发现可安全清理的生成文件。"
        groups: dict[str, int] = {}
        for item in self.items:
            groups[item.category] = groups.get(item.category, 0) + 1
        categories = "；".join(f"{name} {count} 项" for name, count in groups.items())
        return f"可清理 {self.count} 项，约 {format_size(self.size_bytes)}（{categories}）。"


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


class CleanupManager:
    """Build and execute a conservative, workspace-bound cleanup plan."""

    _ASSET_CATALOGS = (
        "battle_style_catalog",
        "card_type_catalog",
        "command_code_catalog",
        "craft_essence_catalog",
        "limit_break_catalog",
        "material_catalog",
        "mystic_code_catalog",
        "support_catalog",
        "servant_catalog",
    )
    _CACHE_DIRS = (
        "material-catalog",
        "mechanics-reference",
        "review-smoke",
        "test-card-check",
        "test-roster-review",
        "test-servant-catalog",
        "video-review",
    )
    _ROOT_DEBUG_FILES = (
        "after-item-close.png",
        "append-first-level.png",
        "append-list.png",
        "append-selector.png",
        "bad-current.png",
        "c1.png",
        "enhance-after-append-close.png",
        "enhance-menu.png",
        "enhance-skill-menu-2.png",
        "enhance-skill-menu-3.png",
        "enhance-skill-menu-top2.png",
        "enhance-skill-menu-top3.png",
        "enhance-skill-menu.png",
        "fgo_after_tap.png",
        "fgo_test.png",
        "game-menu-start.png",
        "items-view.png",
        "live-before-skill.png",
        "menu.png",
        "party.png",
        "roster-after-swipe.png",
        "roster_live.png",
        "scan-current.png",
        "servant-tab.png",
        "servant-tap2.png",
        "skill-list.png",
        "skill-menu-top.png",
        "skill-selector.png",
        "skills-first-level.png",
        "tap3.png",
        "FgoMuMuAssistant.spec",
    )

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.resolve()

    def inspect(self) -> CleanupReport:
        items: dict[Path, CleanupItem] = {}

        def add(path: Path, category: str) -> None:
            if not path.exists() and not path.is_symlink():
                return
            resolved = path.resolve()
            if resolved == self.project_root or self.project_root not in resolved.parents:
                return
            items[path] = CleanupItem(path, category, self._size(path))

        for path in self.project_root.iterdir():
            if path.is_dir() and (path.name == "build" or path.name == "dist" or path.name.startswith(("build-", "dist-"))):
                add(path, "历史打包文件")
        for name in self._ROOT_DEBUG_FILES:
            add(self.project_root / name, "调试文件")

        add(self.project_root / "captures", "调试截图")
        add(self.project_root / ".pytest_cache", "测试缓存")
        add(self.project_root / ".ruff_cache", "测试缓存")
        add(self.project_root / "src" / "fgo_assistant" / "__pycache__", "Python 缓存")
        add(self.project_root / "src" / "fgo_mumu_assistant.egg-info", "Python 缓存")
        add(self.project_root / "tests" / "__pycache__", "Python 缓存")

        for name in self._ASSET_CATALOGS:
            add(self.project_root / "assets" / name, "可重新同步的图鉴")
        for name in self._CACHE_DIRS:
            add(self.project_root / ".fgo-assistant" / name, "可重新同步的缓存")

        cache_root = self.project_root / ".fgo-assistant"
        if cache_root.exists():
            for path in cache_root.iterdir():
                if path.is_file() and (
                    path.suffix in {".png", ".log", ".py"} or ".invalid-" in path.name
                ):
                    add(path, "调试文件或失效快照")

        return CleanupReport(tuple(sorted(items.values(), key=lambda item: str(item.path))))

    def clean(self, report: CleanupReport | None = None) -> CleanupReport:
        report = report or self.inspect()
        for item in report.items:
            path = item.path
            resolved = path.resolve()
            if resolved == self.project_root or self.project_root not in resolved.parents:
                raise ValueError(f"Refusing to delete outside project: {path}")
            if not path.exists() and not path.is_symlink():
                continue
            if path.is_symlink() or path.is_file():
                path.unlink(missing_ok=True)
            else:
                shutil.rmtree(path)
        return report

    @staticmethod
    def _size(path: Path) -> int:
        if path.is_symlink() or path.is_file():
            try:
                return path.stat().st_size
            except OSError:
                return 0
        total = 0
        try:
            for child in path.rglob("*"):
                if child.is_file() and not child.is_symlink():
                    try:
                        total += child.stat().st_size
                    except OSError:
                        continue
        except OSError:
            return total
        return total
