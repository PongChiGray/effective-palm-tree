from __future__ import annotations

import queue
import threading
from pathlib import Path
from tkinter import BOTH, END, LEFT, RIGHT, X, Button, Entry, Frame, Label, StringVar, Text, Tk
from tkinter import filedialog, messagebox

from .adb import ADBClient
from .engine import AutomationRunner
from .recipe import load_recipe


class AssistantApp:
    def __init__(self, root: Tk, project_root: Path) -> None:
        self.root = root
        self.project_root = project_root
        self.stop_event = threading.Event()
        self.events: queue.Queue[str] = queue.Queue()
        root.title("FGO MuMu Assistant")
        root.geometry("780x490")

        self.adb_path = StringVar(value="")
        self.serial = StringVar(value="")
        self.recipe = StringVar(value=str(project_root / "strategies" / "example_farm.yaml"))
        self.template_dir = StringVar(value=str(project_root / "assets" / "templates"))
        self.dry_run = StringVar(value="1")
        self._form()
        self.root.after(150, self._drain_events)

    def _row(self, parent: Frame, label: str, variable: StringVar, browse: bool = False) -> None:
        row = Frame(parent)
        row.pack(fill=X, pady=4)
        Label(row, text=label, width=13, anchor="w").pack(side=LEFT)
        Entry(row, textvariable=variable).pack(side=LEFT, fill=X, expand=True)
        if browse:
            Button(row, text="选择", command=lambda: self._browse(variable)).pack(side=RIGHT, padx=(6, 0))

    def _form(self) -> None:
        form = Frame(self.root, padx=12, pady=10)
        form.pack(fill=X)
        self._row(form, "ADB 路径（可选）", self.adb_path)
        self._row(form, "设备 serial（可选）", self.serial)
        self._row(form, "策略 YAML", self.recipe, browse=True)
        self._row(form, "模板目录", self.template_dir, browse=True)
        buttons = Frame(form)
        buttons.pack(fill=X, pady=(8, 0))
        Button(buttons, text="连接 MuMu", command=self._connect).pack(side=LEFT)
        Button(buttons, text="校验策略", command=self._validate).pack(side=LEFT, padx=6)
        Button(buttons, text="开始（默认演练）", command=self._start).pack(side=LEFT)
        Button(buttons, text="立即停止", command=self.stop_event.set).pack(side=LEFT, padx=6)
        Label(buttons, text="演练模式：只识别与记录，不发送点击。取消演练需在 CLI 使用 --live。", anchor="w").pack(side=LEFT, padx=8)
        self.output = Text(self.root, wrap="word", state="normal")
        self.output.pack(fill=BOTH, expand=True, padx=12, pady=(0, 12))

    def _browse(self, variable: StringVar) -> None:
        selected = filedialog.askopenfilename() if variable is self.recipe else filedialog.askdirectory()
        if selected:
            variable.set(selected)

    def _drain_events(self) -> None:
        while True:
            try:
                message = self.events.get_nowait()
            except queue.Empty:
                break
            self.output.insert(END, f"{message}\n")
            self.output.see(END)
        self.root.after(150, self._drain_events)

    def _client(self) -> ADBClient:
        return ADBClient(self.adb_path.get() or None, self.serial.get() or None)

    def _connect(self) -> None:
        try:
            client = self._client()
            serial = client.ensure_ready()
            self.serial.set(serial)
            self.events.put(f"已连接：{serial}")
        except Exception as error:
            messagebox.showerror("连接失败", str(error))

    def _validate(self) -> None:
        try:
            recipe = load_recipe(Path(self.recipe.get()))
            self.events.put(f"策略有效：{recipe.name}，{len(recipe.quest.waves)} 波，{len(recipe.turns)} 回合。")
        except Exception as error:
            messagebox.showerror("策略无效", str(error))

    def _start(self) -> None:
        self.stop_event.clear()

        def work() -> None:
            try:
                runner = AutomationRunner(
                    self._client(), Path(self.template_dir.get()), dry_run=True,
                    stop_event=self.stop_event, log=self.events.put,
                )
                runner.run(load_recipe(Path(self.recipe.get())))
                self.events.put("执行完成。")
            except Exception as error:
                self.events.put(f"已停止：{error}")

        threading.Thread(target=work, daemon=True).start()


def launch(project_root: Path) -> None:
    root = Tk()
    AssistantApp(root, project_root)
    root.mainloop()
