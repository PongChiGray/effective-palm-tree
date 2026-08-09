from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np


class AdbError(RuntimeError):
    pass


class ADBClient:
    """Small explicit wrapper around ADB; all screen input is visible shell input."""

    DEFAULT_MUMU_PORTS = (16384, 16385, 16416, 16448, 7555)

    def __init__(self, adb_path: str | None = None, serial: str | None = None) -> None:
        self.adb_path = self._resolve_adb(adb_path)
        self.serial = serial

    @staticmethod
    def _resolve_adb(adb_path: str | None) -> str:
        candidates = [adb_path, shutil.which("adb")]
        candidates.extend(
            str(path)
            for path in (
                Path(r"C:\Program Files (x86)\Nemu\vmonitor\bin\adb_server.exe"),
                Path(r"C:\Program Files\Netease\MuMuPlayerGlobal-12.0\shell\adb.exe"),
            )
            if path.exists()
        )
        for candidate in candidates:
            if candidate:
                return candidate
        raise AdbError("未找到 adb。请安装 Android platform-tools 或在界面中指定 MuMu 的 adb_server.exe。")

    def _command(self, *args: str, include_serial: bool = True) -> list[str]:
        command = [self.adb_path]
        if include_serial and self.serial:
            command.extend(["-s", self.serial])
        command.extend(args)
        return command

    def _run(self, *args: str, binary: bool = False, timeout: float = 15, include_serial: bool = True):
        completed = subprocess.run(
            self._command(*args, include_serial=include_serial),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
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

    def connect_mumu(self, ports: Iterable[int] | None = None) -> str:
        ports = ports or self.DEFAULT_MUMU_PORTS
        for port in ports:
            address = f"127.0.0.1:{port}"
            try:
                response = self._run("connect", address, include_serial=False).lower()
            except AdbError:
                continue
            if "connected" in response or "already connected" in response:
                self.serial = address
                return address
        raise AdbError("无法连接 MuMu。请启动模拟器，并在“问题诊断”中确认 ADB 端口。")

    def ensure_ready(self) -> str:
        if not self.serial:
            devices = self.devices(self.adb_path)
            if len(devices) == 1:
                self.serial = devices[0]
            elif not devices:
                self.connect_mumu()
            else:
                raise AdbError(f"检测到多个设备，请指定 serial：{', '.join(devices)}")
        state = self._run("get-state").strip()
        if state != "device":
            raise AdbError(f"设备 {self.serial} 未就绪：{state}")
        return self.serial

    def screenshot(self) -> np.ndarray:
        self.ensure_ready()
        encoded = self._run("exec-out", "screencap", "-p", binary=True)
        image = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise AdbError("ADB 截图解码失败。")
        return image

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
