from pathlib import Path

import pytest

from fgo_assistant.script_queue import QueueStore, load_queue


def make_plan(tmp_path: Path) -> Path:
    (tmp_path / "farm.fgo").write_text(
        "@name farm\nwait battle\nfinish result=result repeat=repeat\n",
        encoding="utf-8",
    )
    queue = tmp_path / "queue.yaml"
    queue.write_text(
        """schema_version: 1
name: test
safety: {max_total_runs: 5, max_session_minutes: 10}
tasks:
  - {id: proof, script: farm.fgo, runs: 2}
""",
        encoding="utf-8",
    )
    return queue


def test_queue_hash_includes_script_and_limits(tmp_path: Path) -> None:
    path = make_plan(tmp_path)
    first = load_queue(path)
    (tmp_path / "farm.fgo").write_text(
        "@name changed\nwait battle\nfinish result=result repeat=repeat\n",
        encoding="utf-8",
    )
    second = load_queue(path)
    assert first.plan_hash != second.plan_hash
    assert first.tasks[0].runs == 2


def test_queue_refuses_run_count_over_budget(tmp_path: Path) -> None:
    path = make_plan(tmp_path)
    path.write_text(
        path.read_text(encoding="utf-8").replace("runs: 2", "runs: 6"), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="max_total_runs"):
        load_queue(path)


def test_queue_store_commits_each_run_transactionally(tmp_path: Path) -> None:
    store = QueueStore(tmp_path / "queue.sqlite3")
    store.set_status("hash", "proof", "running")
    store.commit_run("hash", "proof", "run 1")
    store.commit_run("hash", "proof", "run 2")
    assert store.progress("hash", "proof") == (2, "running")
    store.set_status("hash", "proof", "completed")
    assert store.progress("hash", "proof") == (2, "completed")
    store.close()
