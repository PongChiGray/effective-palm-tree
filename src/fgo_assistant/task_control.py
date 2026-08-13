from __future__ import annotations

import os
import threading
from pathlib import Path


class TaskGate:
    """Allow one ADB-mutating/scanning task per application process."""

    def __init__(self, lock_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._active: str | None = None
        self._lock_path = lock_path

    def _acquire_process_lock(self) -> bool:
        """Prevent two application windows from issuing ADB input together."""
        if self._lock_path is None:
            return True
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(self._lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        except FileExistsError:
            try:
                owner = int(self._lock_path.read_text(encoding="utf-8").strip())
                os.kill(owner, 0)
            except (OSError, ValueError):
                # A prior crash left a stale marker.  Clearing it is safe only
                # after the owner PID is confirmed absent.
                self._lock_path.unlink(missing_ok=True)
                return self._acquire_process_lock()
            return False
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
        return True

    def _release_process_lock(self) -> None:
        if self._lock_path is None:
            return
        try:
            owner = int(self._lock_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return
        if owner == os.getpid():
            self._lock_path.unlink(missing_ok=True)

    @property
    def active(self) -> str | None:
        with self._lock:
            return self._active

    def acquire(self, name: str) -> bool:
        with self._lock:
            if self._active is not None:
                return False
            if not self._acquire_process_lock():
                return False
            self._active = name
            return True

    def release(self, name: str) -> None:
        with self._lock:
            if self._active == name:
                self._active = None
                self._release_process_lock()
