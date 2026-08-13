from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from .layout import BattleLayout
from .script_dsl import ManualScript, load_script

if TYPE_CHECKING:
    from .adb import ADBClient
    from .mechanics import BattleSnapshot, MechanicsEngine
    from .mechanics_observer import MechanicsObserver
    from .script_runner import ScriptEvent
    from .support_selector import SupportSearchLibrary, SupportSelector


@dataclass(frozen=True)
class QueueTask:
    id: str
    script_path: Path
    script: ManualScript
    runs: int
    note: str = ""


@dataclass(frozen=True)
class ScriptQueuePlan:
    path: Path
    name: str
    tasks: tuple[QueueTask, ...]
    max_total_runs: int
    max_session_minutes: int
    plan_hash: str


def load_queue(path: Path) -> ScriptQueuePlan:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if int(raw.get("schema_version", 0)) != 1:
        raise ValueError("任务队列 schema_version 必须是 1。")
    safety = raw.get("safety", {})
    max_total_runs = int(safety.get("max_total_runs", 100))
    max_session_minutes = int(safety.get("max_session_minutes", 120))
    if not 1 <= max_total_runs <= 10000:
        raise ValueError("max_total_runs 必须在 1..10000。")
    if not 1 <= max_session_minutes <= 1440:
        raise ValueError("max_session_minutes 必须在 1..1440。")
    tasks: list[QueueTask] = []
    seen: set[str] = set()
    digest_items: list[dict[str, object]] = []
    for item in raw.get("tasks", []):
        if item.get("enabled", True) is False:
            continue
        task_id = str(item["id"])
        if not task_id or task_id in seen:
            raise ValueError(f"任务 id 为空或重复：{task_id!r}。")
        seen.add(task_id)
        script_path = (path.parent / str(item["script"])).resolve()
        runs = int(item["runs"])
        if runs < 1:
            raise ValueError(f"任务 {task_id} 的 runs 必须至少为 1。")
        text = script_path.read_text(encoding="utf-8")
        script = load_script(script_path)
        if not any(instruction.opcode == "finish" for instruction in script.instructions):
            raise ValueError(f"队列任务 {task_id} 的脚本缺少 finish，无法确认单场结算边界。")
        tasks.append(QueueTask(task_id, script_path, script, runs, str(item.get("note", ""))))
        digest_items.append(
            {
                "id": task_id,
                "script": str(script_path),
                "script_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "runs": runs,
            }
        )
    if not tasks:
        raise ValueError("任务队列没有启用的 tasks。")
    total_runs = sum(task.runs for task in tasks)
    if total_runs > max_total_runs:
        raise ValueError(f"队列共 {total_runs} 场，超过 max_total_runs={max_total_runs}。")
    canonical = json.dumps(
        {
            "schema_version": 1,
            "name": str(raw.get("name", path.stem)),
            "max_total_runs": max_total_runs,
            "max_session_minutes": max_session_minutes,
            "tasks": digest_items,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    plan_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return ScriptQueuePlan(
        path.resolve(),
        str(raw.get("name", path.stem)),
        tuple(tasks),
        max_total_runs,
        max_session_minutes,
        plan_hash,
    )


class QueueStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.connection = sqlite3.connect(path, timeout=3, check_same_thread=False)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS progress (
                plan_hash TEXT NOT NULL,
                task_id TEXT NOT NULL,
                completed_runs INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                last_error TEXT,
                updated_at REAL NOT NULL,
                PRIMARY KEY (plan_hash, task_id)
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plan_hash TEXT NOT NULL,
                task_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runner_locks (
                plan_hash TEXT PRIMARY KEY,
                owner TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            """
        )
        self.connection.commit()
        self._mutex = threading.Lock()

    def progress(self, plan_hash: str, task_id: str) -> tuple[int, str]:
        row = self.connection.execute(
            "SELECT completed_runs, status FROM progress WHERE plan_hash=? AND task_id=?",
            (plan_hash, task_id),
        ).fetchone()
        return (int(row[0]), str(row[1])) if row else (0, "pending")

    def set_status(
        self, plan_hash: str, task_id: str, status: str, error: str | None = None
    ) -> None:
        with self._mutex, self.connection:
            completed, _ = self.progress(plan_hash, task_id)
            self.connection.execute(
                """
                INSERT INTO progress(plan_hash, task_id, completed_runs, status, last_error, updated_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(plan_hash, task_id) DO UPDATE SET
                    status=excluded.status, last_error=excluded.last_error, updated_at=excluded.updated_at
                """,
                (plan_hash, task_id, completed, status, error, time.time()),
            )

    def commit_run(self, plan_hash: str, task_id: str, message: str) -> None:
        with self._mutex, self.connection:
            completed, _ = self.progress(plan_hash, task_id)
            self.connection.execute(
                """
                INSERT INTO progress(plan_hash, task_id, completed_runs, status, last_error, updated_at)
                VALUES(?, ?, ?, 'running', NULL, ?)
                ON CONFLICT(plan_hash, task_id) DO UPDATE SET
                    completed_runs=excluded.completed_runs, status='running', last_error=NULL,
                    updated_at=excluded.updated_at
                """,
                (plan_hash, task_id, completed + 1, time.time()),
            )
            self.connection.execute(
                "INSERT INTO events(plan_hash, task_id, kind, message, created_at) VALUES(?, ?, 'run_completed', ?, ?)",
                (plan_hash, task_id, message, time.time()),
            )

    def acquire(self, plan: ScriptQueuePlan) -> str:
        owner = uuid.uuid4().hex
        now = time.time()
        expires_at = now + plan.max_session_minutes * 60 + 300
        with self._mutex, self.connection:
            self.connection.execute("DELETE FROM runner_locks WHERE expires_at < ?", (now,))
            try:
                self.connection.execute(
                    "INSERT INTO runner_locks(plan_hash, owner, expires_at) VALUES(?, ?, ?)",
                    (plan.plan_hash, owner, expires_at),
                )
            except sqlite3.IntegrityError as error:
                raise RuntimeError(
                    "同一任务队列已有执行器运行；请勿同时从 GUI 和 CLI 启动。"
                ) from error
        return owner

    def release(self, plan_hash: str, owner: str) -> None:
        with self._mutex, self.connection:
            self.connection.execute(
                "DELETE FROM runner_locks WHERE plan_hash=? AND owner=?",
                (plan_hash, owner),
            )

    def close(self) -> None:
        self.connection.close()


class ScriptQueueRunner:
    """Resume only at run boundaries; a mid-battle failure needs anchor confirmation."""

    def __init__(
        self,
        adb: ADBClient,
        templates: Path,
        store: QueueStore,
        *,
        layout: BattleLayout | None = None,
        dry_run: bool = True,
        stop_event: threading.Event | None = None,
        log: Callable[[str], None] | None = None,
        mechanics_engine: MechanicsEngine | None = None,
        mechanics_snapshot: BattleSnapshot | None = None,
        mechanics_observer: MechanicsObserver | None = None,
        support_selector: SupportSelector | None = None,
        support_searches: SupportSearchLibrary | None = None,
    ) -> None:
        self.adb = adb
        self.templates = templates
        self.store = store
        self.layout = layout or BattleLayout()
        self.dry_run = dry_run
        self.stop_event = stop_event or threading.Event()
        self.log = log or print
        self.mechanics_engine = mechanics_engine
        self.mechanics_snapshot = mechanics_snapshot
        self.mechanics_observer = mechanics_observer
        self.support_selector = support_selector
        self.support_searches = support_searches

    def run(
        self, plan: ScriptQueuePlan, *, approval: str | None = None, confirm_anchor: bool = False
    ) -> None:
        from .script_runner import ManualScriptRunner

        if not self.dry_run and approval != plan.plan_hash:
            raise PermissionError(f"真实执行需要 --approve {plan.plan_hash}。")
        owner = self.store.acquire(plan)
        try:
            task_state: list[tuple[QueueTask, int, str]] = []
            for task in plan.tasks:
                completed, status = self.store.progress(plan.plan_hash, task.id)
                if completed > task.runs:
                    raise RuntimeError(
                        f"任务 {task.id} 的已完成次数超过计划次数，数据库需要人工检查。"
                    )
                if (
                    status in {"running", "failed", "paused"}
                    and completed < task.runs
                    and not confirm_anchor
                ):
                    raise RuntimeError(
                        f"任务 {task.id} 上次在执行中停止。请先回到脚本起始页面，再使用 --confirm-anchor 恢复。"
                    )
                task_state.append((task, completed, status))

            # Compile and verify every template before the first live click.
            for task, completed, _ in task_state:
                remaining = task.runs - completed
                if remaining:
                    ManualScriptRunner(
                        self.adb,
                        self.templates,
                        layout=self.layout,
                        dry_run=True,
                        stop_event=self.stop_event,
                        log=self.log,
                        mechanics_engine=self.mechanics_engine,
                        mechanics_snapshot=self.mechanics_snapshot,
                        mechanics_observer=self.mechanics_observer,
                        support_selector=self.support_selector,
                        support_searches=self.support_searches,
                    ).preflight_templates(task.script, remaining)

            if self.dry_run:
                self.log(f"队列静态演练：{plan.name}；批准哈希 {plan.plan_hash}")
                for task, completed, _ in task_state:
                    remaining = task.runs - completed
                    self.log(
                        f"任务 {task.id}：总计 {task.runs}，已完成 {completed}，剩余 {remaining}。"
                    )
                return

            started = time.monotonic()
            for task, completed, _ in task_state:
                remaining = task.runs - completed
                if remaining <= 0:
                    continue
                if time.monotonic() - started > plan.max_session_minutes * 60:
                    raise TimeoutError("任务队列超过 max_session_minutes。")
                self.store.set_status(plan.plan_hash, task.id, "running")

                def event_handler(event: ScriptEvent, *, task_id=task.id) -> None:
                    if event.kind == "run_completed":
                        self.store.commit_run(plan.plan_hash, task_id, event.message)

                runner = ManualScriptRunner(
                    self.adb,
                    self.templates,
                    layout=self.layout,
                    dry_run=False,
                    stop_event=self.stop_event,
                    log=self.log,
                    on_event=event_handler,
                    mechanics_engine=self.mechanics_engine,
                    mechanics_snapshot=self.mechanics_snapshot,
                    mechanics_observer=self.mechanics_observer,
                    support_selector=self.support_selector,
                    support_searches=self.support_searches,
                )
                try:
                    runner.run_script(task.script, runs=remaining)
                    self.store.set_status(plan.plan_hash, task.id, "completed")
                except Exception as error:
                    self.store.set_status(plan.plan_hash, task.id, "failed", str(error))
                    raise
        finally:
            self.store.release(plan.plan_hash, owner)
