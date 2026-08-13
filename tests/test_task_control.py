from fgo_assistant.task_control import TaskGate


def test_task_gate_rejects_concurrent_execution() -> None:
    gate = TaskGate()
    assert gate.acquire("scan")
    assert not gate.acquire("run")
    assert gate.active == "scan"
    gate.release("scan")
    assert gate.acquire("run")


def test_task_gate_rejects_another_application_instance(tmp_path) -> None:
    lock = tmp_path / "active-adb-task.lock"
    first = TaskGate(lock)
    second = TaskGate(lock)

    assert first.acquire("material scan")
    assert not second.acquire("roster scan")
    first.release("material scan")
    assert second.acquire("roster scan")
    second.release("roster scan")
    assert not lock.exists()
