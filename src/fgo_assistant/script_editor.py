from __future__ import annotations

import queue
import threading
from pathlib import Path
from tkinter import (
    BOTH,
    END,
    LEFT,
    Button,
    Entry,
    IntVar,
    Label,
    StringVar,
    Text,
    Toplevel,
    X,
    filedialog,
    messagebox,
    ttk,
)

import yaml

from .adb import ADBClient
from .layout import BattleLayout
from .mechanics import BattleSnapshot, MechanicsEngine, MechanicsKnowledgeBase
from .mechanics_observer import MechanicsObserver, ObservationProfile
from .script_dsl import ScriptValidationError, parse_script
from .script_runner import ManualScriptRunner
from .script_service import ScriptConflictError, ScriptDocument, ScriptLibrary
from .support_selector import SupportLayout, SupportSearchLibrary, SupportSelector
from .task_control import TaskGate
from .vision import Vision

EXAMPLE_SCRIPT = """@name 新建三面周回
@runs 1
@max_steps 200
@max_runtime 1800

# 所有位置从 1 开始，先校验、静态演练，再启用真实执行。
wait battle_command timeout=20
wave 1
skill 1.a
attack np=1 cards=buster

wave 2
skill 2.a target=1
attack np=2 cards=arts

wave 3
master 1 target=3
attack np=3 cards=buster

finish result=result_next repeat=repeat_quest
"""


class ScriptEditorWindow:
    def __init__(
        self,
        parent,
        project_root: Path,
        *,
        adb_path: str = "",
        serial: str = "",
        templates: str = "",
        task_gate: TaskGate | None = None,
        container=None,
    ) -> None:
        self.embedded = container is not None
        self.window = container or Toplevel(parent)
        if not self.embedded:
            self.window.title("FGO 手写脚本服务")
            self.window.geometry("1180x820")
        self.window.configure(background="#E7ECF2")
        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure("Studio.TButton", padding=(12, 7), background="#FFFFFF", foreground="#25324A")
        style.configure("StudioPrimary.TButton", padding=(14, 8), background="#1F73F1", foreground="#FFFFFF")
        self.project_root = project_root
        self.library = ScriptLibrary(project_root / "scripts")
        self.adb_path = adb_path
        self.serial = serial
        self.templates = templates or str(project_root / "assets" / "templates")
        self.name = StringVar(value="new_script.fgo")
        self.runs = IntVar(value=1)
        self.live = IntVar(value=0)
        self.layout_path = StringVar(value="")
        self.mechanics_path = StringVar(
            value=str(project_root / "knowledge" / "mechanics" / "core.example.yaml")
        )
        self.battle_path = StringVar(
            value=str(project_root / "strategies" / "mechanics_battle.example.yaml")
        )
        self.observations_path = StringVar(
            value=str(project_root / "profiles" / "mechanics_observation.example.yaml")
        )
        self.support_searches_path = StringVar(
            value=str(project_root / "profiles" / "support_search.example.yaml")
        )
        self.support_layout_path = StringVar(
            value=str(project_root / "profiles" / "support_layout.example.yaml")
        )
        self.document: ScriptDocument | None = None
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.events: queue.Queue[str] = queue.Queue()
        self.running = False
        self.task_gate = task_gate or TaskGate()
        self._form()
        self.window.after(120, self._drain)

    def _form(self) -> None:
        toolbar = ttk.Frame(self.window, padding=(22, 16))
        toolbar.pack(fill=X)
        Label(toolbar, text="脚本").pack(side=LEFT)
        Entry(toolbar, textvariable=self.name, width=32).pack(side=LEFT, padx=5)
        Button(toolbar, text="新建", command=self._new).pack(side=LEFT)
        Button(toolbar, text="打开", command=self._open).pack(side=LEFT, padx=4)
        Button(toolbar, text="保存", command=self._save).pack(side=LEFT)
        Button(toolbar, text="另存为", command=self._save_as).pack(side=LEFT, padx=4)
        Label(toolbar, text="次数").pack(side=LEFT, padx=(12, 2))
        Entry(toolbar, textvariable=self.runs, width=5).pack(side=LEFT)
        Button(toolbar, text="校验", command=self._validate).pack(side=LEFT, padx=(12, 4))
        Button(toolbar, text="静态演练", command=lambda: self._run(False)).pack(side=LEFT)
        Button(toolbar, text="真实执行", command=lambda: self._run(True)).pack(side=LEFT, padx=4)
        Button(toolbar, text="暂停", command=self._pause).pack(side=LEFT)
        Button(toolbar, text="继续", command=self._resume).pack(side=LEFT, padx=4)
        Button(toolbar, text="停止", command=self.stop_event.set).pack(side=LEFT)

        options = ttk.Frame(self.window, padding=(22, 0))
        options.pack(fill=X)
        Label(options, text="坐标布局（可选）").pack(side=LEFT)
        Entry(options, textvariable=self.layout_path).pack(side=LEFT, fill=X, expand=True, padx=5)
        Button(options, text="选择", command=self._browse_layout).pack(side=LEFT)

        for label, variable, initial in (
            ("助战条件", self.support_searches_path, self.project_root / "profiles"),
            ("助战布局", self.support_layout_path, self.project_root / "profiles"),
            ("机制库", self.mechanics_path, self.project_root / "knowledge" / "mechanics"),
            ("战斗事实", self.battle_path, self.project_root / "strategies"),
            ("观察模板", self.observations_path, self.project_root / "profiles"),
        ):
            row = ttk.Frame(self.window, padding=(22, 0))
            row.pack(fill=X)
            Label(row, text=label, width=9, anchor="w").pack(side=LEFT)
            Entry(row, textvariable=variable).pack(side=LEFT, fill=X, expand=True, padx=5)
            Button(
                row,
                text="选择",
                command=lambda target=variable, directory=initial: self._browse_yaml(
                    target, directory
                ),
            ).pack(side=LEFT)

        palette = ttk.Frame(self.window, padding=(22, 8))
        palette.pack(fill=X)
        Label(palette, text="插入命令").pack(side=LEFT)
        for label, snippet in (
            ("从者技能", "skill 1.a\n"),
            ("御主技能", "master 1 target=1\n"),
            ("换人", "change 1 4\n"),
            ("攻击", "attack np=1 cards=buster\n"),
            ("下一波", "\nwave 2\n"),
            ("等待模板", "wait battle_command timeout=20\n"),
            ("条件分支", "if template_name goto found else=retry\n"),
            ("机制建议", "adapt mode=advise\n"),
            ("机制技能", "adapt mode=skills max_actions=2\n"),
            ("助战配置", "support castoria_any_ce\n"),
            ("行内助战", 'support servant="阿尔托莉雅·卡斯特" skills_min=10,*,*\n'),
            ("结算", "finish result=result_next repeat=repeat_quest\n"),
        ):
            Button(palette, text=label, command=lambda value=snippet: self._insert(value)).pack(
                side=LEFT, padx=(5, 0)
            )

        body = ttk.Frame(self.window, padding=(22, 0))
        body.pack(fill=BOTH, expand=True)
        self.editor = Text(body, wrap="none", undo=True, font=("Consolas", 11))
        self.editor.pack(fill=BOTH, expand=True)
        self.editor.insert("1.0", EXAMPLE_SCRIPT)
        Label(self.window, text="校验与运行日志", anchor="w", padx=10).pack(fill=X, pady=(6, 0))
        self.output = Text(self.window, height=10, wrap="word", padx=8, pady=6)
        self.output.pack(fill=X, padx=10, pady=(0, 10))

    def _drain(self) -> None:
        while True:
            try:
                message = self.events.get_nowait()
            except queue.Empty:
                break
            self.output.insert(END, f"{message}\n")
            self.output.see(END)
        if self.window.winfo_exists():
            self.window.after(120, self._drain)

    def _text(self) -> str:
        return self.editor.get("1.0", "end-1c")

    def _insert(self, text: str) -> None:
        self.editor.insert("insert", text)
        self.editor.focus_set()

    def _browse_layout(self) -> None:
        selected = filedialog.askopenfilename(
            parent=self.window,
            initialdir=self.library.root.parent / "profiles",
            filetypes=[("YAML", "*.yaml *.yml")],
        )
        if selected:
            self.layout_path.set(selected)

    def _browse_yaml(self, variable: StringVar, initialdir: Path) -> None:
        selected = filedialog.askopenfilename(
            parent=self.window,
            initialdir=initialdir,
            filetypes=[("YAML", "*.yaml *.yml")],
        )
        if selected:
            variable.set(selected)

    def _new(self) -> None:
        self.document = None
        self.name.set("new_script.fgo")
        self.editor.delete("1.0", END)
        self.editor.insert("1.0", EXAMPLE_SCRIPT)

    def _open(self) -> None:
        selected = filedialog.askopenfilename(
            parent=self.window,
            initialdir=self.library.root,
            filetypes=[("FGO script", "*.fgo")],
        )
        if not selected:
            return
        try:
            self.document = self.library.load(Path(selected).name)
        except Exception as error:  # noqa: BLE001 - editor boundary reports file/parse failures
            messagebox.showerror("无法打开", str(error), parent=self.window)
            return
        self.name.set(self.document.path.name)
        self.editor.delete("1.0", END)
        self.editor.insert("1.0", self.document.text)

    def _save_document(self, name: str) -> bool:
        try:
            self.document = self.library.save(
                name,
                self._text(),
                expected_modified_ns=self.document.modified_ns if self.document else None,
                expected_sha256=self.document.content_sha256 if self.document else None,
            )
            self.name.set(self.document.path.name)
            self.events.put(f"已保存：{self.document.path}")
            return True
        except (ScriptValidationError, ScriptConflictError, ValueError) as error:
            messagebox.showerror("保存失败", str(error), parent=self.window)
            return False

    def _save(self) -> bool:
        return self._save_document(self.name.get())

    def _save_as(self) -> None:
        selected = filedialog.asksaveasfilename(
            parent=self.window,
            initialdir=self.library.root,
            initialfile=self.name.get(),
            defaultextension=".fgo",
            filetypes=[("FGO script", "*.fgo")],
        )
        if not selected:
            return
        self.document = None
        self._save_document(Path(selected).name)

    def _validate(self) -> bool:
        try:
            script = parse_script(self._text(), source_name=Path(self.name.get()).stem)
            self.events.put(f"校验通过：{script.name}，{len(script.instructions)} 条指令。")
            return True
        except ScriptValidationError as error:
            first = error.diagnostics[0]
            self.events.put(str(error))
            if first.line:
                self.editor.mark_set("insert", f"{first.line}.0")
                self.editor.see(f"{first.line}.0")
            return False

    def _pause(self) -> None:
        self.pause_event.set()
        self.events.put("已请求在当前安全检查点暂停。")

    def _resume(self) -> None:
        self.pause_event.clear()
        self.events.put("已继续执行。")

    def _run(self, live: bool) -> None:
        if self.running:
            messagebox.showinfo("任务正在运行", "请先停止或等待当前脚本结束。", parent=self.window)
            return
        task_name = "手写脚本执行"
        if not self.task_gate.acquire(task_name):
            messagebox.showinfo(
                "任务正在运行", f"请先停止或等待：{self.task_gate.active}", parent=self.window
            )
            return
        try:
            script = parse_script(self._text(), source_name=Path(self.name.get()).stem)
            runs = int(self.runs.get())
        except (ScriptValidationError, ValueError) as error:
            self.task_gate.release(task_name)
            messagebox.showerror("脚本无效", str(error), parent=self.window)
            return
        if live and not messagebox.askyesno(
            "确认真实执行",
            f"将向 MuMu 发送真实点击。\n脚本：{script.name}\n次数：{runs}\n\n是否继续？",
            parent=self.window,
        ):
            self.task_gate.release(task_name)
            return
        # Snapshot every Tk value on the UI thread before starting work.
        adb_path, serial, templates = self.adb_path, self.serial, self.templates
        layout_path = self.layout_path.get()
        mechanics_paths = (
            self.mechanics_path.get().strip(),
            self.battle_path.get().strip(),
            self.observations_path.get().strip(),
        )
        support_paths = (
            self.support_searches_path.get().strip(),
            self.support_layout_path.get().strip(),
        )
        if layout_path:
            try:
                raw_layout = yaml.safe_load(Path(layout_path).read_text(encoding="utf-8")) or {}
                layout = BattleLayout.from_dict(raw_layout.get("layout", raw_layout))
            except (OSError, TypeError, ValueError, yaml.YAMLError) as error:
                self.task_gate.release(task_name)
                messagebox.showerror("布局无效", str(error), parent=self.window)
                return
        else:
            layout = BattleLayout()
        mechanics_options = {}
        if any(mechanics_paths) and not all(mechanics_paths):
            self.task_gate.release(task_name)
            messagebox.showerror(
                "机制配置不完整",
                "机制库、战斗事实和观察模板必须同时提供。",
                parent=self.window,
            )
            return
        if all(mechanics_paths):
            try:
                knowledge = MechanicsKnowledgeBase.from_yaml(Path(mechanics_paths[0]))
                mechanics_options = {
                    "mechanics_engine": MechanicsEngine(knowledge),
                    "mechanics_snapshot": BattleSnapshot.from_yaml(Path(mechanics_paths[1])),
                    "mechanics_observer": MechanicsObserver(
                        Vision(Path(templates)),
                        ObservationProfile.from_yaml(Path(mechanics_paths[2])),
                    ),
                }
            except (OSError, TypeError, ValueError, yaml.YAMLError) as error:
                self.task_gate.release(task_name)
                messagebox.showerror("机制配置无效", str(error), parent=self.window)
                return
        try:
            support_searches = SupportSearchLibrary.from_yaml(Path(support_paths[0]))
            support_layout = SupportLayout.from_yaml(Path(support_paths[1]))
        except (OSError, TypeError, ValueError, yaml.YAMLError) as error:
            self.task_gate.release(task_name)
            messagebox.showerror("助战配置无效", str(error), parent=self.window)
            return
        self.stop_event.clear()
        self.pause_event.clear()
        self.running = True

        def work() -> None:
            try:
                client = ADBClient(adb_path or None, serial or None)
                runner = ManualScriptRunner(
                    client,
                    Path(templates),
                    layout=layout,
                    dry_run=not live,
                    stop_event=self.stop_event,
                    pause_event=self.pause_event,
                    log=self.events.put,
                    support_selector=SupportSelector(
                        client,
                        Path(templates),
                        support_layout,
                        self.project_root / ".fgo-assistant" / "support-catalog",
                        self.project_root / "assets" / "digit_catalog",
                        stop_event=self.stop_event,
                        log=self.events.put,
                    ),
                    support_searches=support_searches,
                    **mechanics_options,
                )
                runner.run_script(script, runs=runs)
            except Exception as error:  # noqa: BLE001 - worker must return all failures to UI
                self.events.put(f"脚本停止：{error}")
            finally:
                self.running = False
                self.task_gate.release(task_name)

        threading.Thread(target=work, daemon=True).start()
