from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path

import cv2
import numpy as np


class AdbError(RuntimeError):
    pass


class ADBClient:
    """Small explicit wrapper around ADB; all screen input is visible shell input."""

    DEFAULT_MUMU_PORTS = (16384, 16385, 16416, 16448, 7555)
    DEFAULT_LEIDIAN_PORTS = (5555, 5557, 5559, 5561, 5585, 5755)

    def __init__(
        self,
        adb_path: str | None = None,
        serial: str | None = None,
        emulator: str = "leidian",
    ) -> None:
        if emulator not in {"mumu", "leidian"}:
            raise ValueError("emulator must be 'mumu' or 'leidian'")
        self.emulator = emulator
        self.adb_path = self._resolve_adb(adb_path, emulator=emulator)
        self.serial = serial

    @staticmethod
    def _resolve_adb(adb_path: str | None, *, emulator: str = "mumu") -> str:
        candidates = [adb_path, shutil.which("adb")]
        paths = (
            (
                Path(r"C:\Program Files (x86)\Nemu\vmonitor\bin\adb_server.exe"),
                Path(r"C:\Program Files\Netease\MuMuPlayerGlobal-12.0\shell\adb.exe"),
                Path(r"D:\MuMuPlayer\nx_main\adb.exe"),
                Path(r"D:\MuMuPlayer\nx_device\12.0\shell\adb.exe"),
                Path(r"D:\MuMuPlayer\nx_device\15.0\shell\adb.exe"),
            )
            if emulator == "mumu"
            else (
                Path(r"C:\LDPlayer\adb.exe"),
                Path(r"C:\leidian\LDPlayer9\adb.exe"),
                Path(r"C:\Program Files\LDPlayer\LDPlayer9\adb.exe"),
                Path(r"D:\LDPlayer\adb.exe"),
                Path(r"D:\leidian\LDPlayer9\adb.exe"),
                Path(r"D:\leidian\LDPlayer14\adb.exe"),
            )
        )
        candidates.extend(str(path) for path in paths if path.exists())
        for candidate in candidates:
            if candidate:
                return candidate
        raise AdbError(
            "未找到 adb。请安装 Android platform-tools 或在界面中指定 MuMu 的 adb_server.exe。"
        )

    def _command(self, *args: str, include_serial: bool = True) -> list[str]:
        command = [self.adb_path]
        if include_serial and self.serial:
            command.extend(["-s", self.serial])
        command.extend(args)
        return command

    def _run(
        self, *args: str, binary: bool = False, timeout: float = 15, include_serial: bool = True
    ):
        completed = subprocess.run(
            self._command(*args, include_serial=include_serial),
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        if completed.returncode:
            message = completed.stderr.decode("utf-8", "replace").strip()
            raise AdbError(message or f"ADB 命令失败: {' '.join(args)}")
        return completed.stdout if binary else completed.stdout.decode("utf-8", "replace")

    @classmethod
    def devices(cls, adb_path: str | None = None) -> list[str]:
        client = cls(adb_path=adb_path)
        output = client._run("devices", include_serial=False)
        return [
            line.split()[0]
            for line in output.splitlines()[1:]
            if len(line.split()) >= 2 and line.split()[1] == "device"
        ]

    def connect(self, ports: Iterable[int] | None = None) -> str:
        ports = ports or (
            self.DEFAULT_LEIDIAN_PORTS if self.emulator == "leidian" else self.DEFAULT_MUMU_PORTS
        )
        for port in ports:
            address = f"127.0.0.1:{port}"
            try:
                response = self._run("connect", address, include_serial=False).lower()
            except AdbError:
                continue
            if "connected" in response or "already connected" in response:
                self.serial = address
                return address
        name = "雷电" if self.emulator == "leidian" else "MuMu"
        raise AdbError(f"无法连接{name}模拟器。请启动模拟器，并确认 ADB 端口。")

    def connect_mumu(self, ports: Iterable[int] | None = None) -> str:
        """Backward-compatible MuMu connector."""
        self.emulator = "mumu"
        return self.connect(ports)

    def ensure_ready(self) -> str:
        if not self.serial:
            devices = self.devices(self.adb_path)
            if len(devices) == 1:
                self.serial = devices[0]
            elif not devices:
                self.connect()
            else:
                raise AdbError(f"检测到多个设备，请指定 serial：{', '.join(devices)}")
        state = self._run("get-state").strip()
        if state != "device":
            raise AdbError(f"设备 {self.serial} 未就绪：{state}")
        return self.serial

    def screenshot(self) -> np.ndarray:
        self.ensure_ready()
        last_error: Exception | None = None
        # A transient LDPlayer `exec-out screencap` failure must not abort a
        # long, otherwise read-only scan.  Retrying changes no game state.
        for attempt in range(3):
            try:
                encoded = self._run("exec-out", "screencap", "-p", binary=True)
                image = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_COLOR)
                if image is not None:
                    return image
                last_error = AdbError("ADB screenshot decode failed")
            except AdbError as error:
                last_error = error
            if attempt < 2:
                time.sleep(0.35 * (attempt + 1))
        # LDPlayer occasionally interrupts `exec-out` while its compositor is
        # changing screens.  A device-side capture followed by `pull` uses a
        # separate ADB transfer path and keeps a long scan from failing for a
        # single malformed PNG stream.
        remote_path = f"/sdcard/fgo-assistant-{int(time.time() * 1000)}.png"
        local_path: Path | None = None
        try:
            self._run("shell", "screencap", "-p", remote_path, timeout=20)
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as temporary:
                local_path = Path(temporary.name)
            completed = subprocess.run(
                self._command("pull", remote_path, str(local_path)),
                capture_output=True,
                timeout=20,
                check=False,
            )
            if completed.returncode == 0:
                image = cv2.imread(str(local_path), cv2.IMREAD_COLOR)
                if image is not None:
                    return image
            detail = completed.stderr.decode("utf-8", "replace").strip()
            last_error = AdbError(detail or "ADB screenshot pull failed")
        except (AdbError, OSError, subprocess.SubprocessError) as error:
            last_error = error
        finally:
            try:
                self._run("shell", "rm", "-f", remote_path, timeout=10)
            except AdbError:
                pass
            if local_path is not None:
                try:
                    local_path.unlink(missing_ok=True)
                except OSError:
                    pass
        raise AdbError(f"ADB screenshot failed after retries: {last_error}") from last_error

    def tap(self, x: int, y: int, delay: float = 0.15) -> None:
        self.ensure_ready()
        self._run("shell", "input", "tap", str(x), str(y))
        if delay:
            self._run("shell", "sleep", str(delay))

    def swipe(self, start: tuple[int, int], end: tuple[int, int], duration_ms: int = 400) -> None:
        self.ensure_ready()
        self._run(
            "shell",
            "input",
            "swipe",
            str(start[0]),
            str(start[1]),
            str(end[0]),
            str(end[1]),
            str(duration_ms),
        )

    def save_screenshot(self, output: Path) -> Path:
        image = self.screenshot()
        output.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(output), image):
            raise AdbError(f"无法写入截图：{output}")
        return output
