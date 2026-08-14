from __future__ import annotations

import queue
import threading
import tkinter as tk
import os
import json
import ctypes
from dataclasses import replace
from pathlib import Path
from tkinter import (
    BOTH,
    END,
    LEFT,
    RIGHT,
    Button,
    Checkbutton,
    Entry,
    Frame,
    IntVar,
    Label,
    StringVar,
    Text,
    Tk,
    X,
    filedialog,
    messagebox,
    ttk,
)

from PIL import Image, ImageTk

from .account_scan import RosterScanner, ScanLayout
from .adb import ADBClient
from .cleanup import CleanupManager, format_size
from .cultivation import CultivationGoal, CultivationPlanner, FarmingSource, LevelTarget, MaterialAmount, load_cultivation_goals
from .cultivation_review import CultivationReviewStore
from .engine import AutomationRunner
from .live_service import LiveAccountService
from .material_scan import (
    MaterialCatalogSync,
    MaterialScanLayout,
    MaterialScanner,
    MaterialSnapshot,
)
from .material_review import MaterialReviewItem, MaterialReviewStore
from .mooncell import MooncellArticle, MooncellClient
from .navigation import FgoScanNavigator
from .quest_catalog import QuestCatalogService, QuestRecord
from .quest_tree import QuestNode, quest_tree
from .recipe import load_recipe
from .roster_review import ReviewItem, RosterReviewStore
from .servant_catalog import MooncellServantCatalogSync
from .skill_training_scan import (
    SkillTrainingReviewItem,
    SkillTrainingReviewStore,
    SkillTrainingScanner,
    SkillTrainingSnapshot,
    SkillTrainingLayout,
    format_levels,
    parse_levels,
)
from .task_control import TaskGate
from .training_profile import TrainingServant, load_training_servants


class AssistantApp:
    # Hidden emergency guard only.  Normal scans always stop at a repeated
    # page or the end marker; users never need to choose a page count.
    SCAN_PAGE_SAFETY_CAP = 200

    def __init__(self, root: Tk, project_root: Path) -> None:
        self.root = root
        self.project_root = project_root
        self.log_path = project_root / ".fgo-assistant" / "app.log"
        self.stop_event = threading.Event()
        self.events: queue.Queue[str] = queue.Queue()
        self.ui_events: queue.Queue[tuple[str, object]] = queue.Queue()
        root.title("FGO自动脚本")
        root.geometry("1240x860")
        root.minsize(1040, 720)

        # Prefer the installed LDPlayer ADB immediately.  Leaving this blank
        # relies on each later service window resolving its own executable,
        # which made a working emulator look disconnected in the UI.
        try:
            default_adb_path = ADBClient(emulator="leidian").adb_path
        except Exception:  # noqa: BLE001 - connection UI may still accept a manual path
            default_adb_path = ""
        self.adb_path = StringVar(value=default_adb_path)
        self.serial = StringVar(value="")
        self.emulator = StringVar(value="雷电")
        self.connect_label = StringVar(value="连接雷电")
        self.device_status = StringVar(value="设备：未连接")
        self.recipe = StringVar(value=str(project_root / "strategies" / "example_farm.yaml"))
        self.template_dir = StringVar(value=str(project_root / "assets" / "templates"))
        self.scan_layout = StringVar(
            value=str(project_root / "profiles" / "roster_scan.example.yaml")
        )
        self.catalog_dir = StringVar(value=str(project_root / "assets" / "servant_catalog"))
        self.profile = StringVar(value=str(project_root / "profiles" / "roster.local.json"))
        self.material_scan_layout = StringVar(
            value=str(project_root / "profiles" / "material_scan.example.yaml")
        )
        self.material_catalog_dir = StringVar(
            value=str(project_root / ".fgo-assistant" / "material-catalog")
        )
        self.digit_catalog_dir = StringVar(value=str(project_root / "assets" / "digit_catalog"))
        self.skill_training_layout = StringVar(
            value=str(project_root / "profiles" / "skill_training_scan.example.yaml")
        )
        self.skill_digit_catalog_dir = StringVar(
            value=str(project_root / "assets" / "skill_digit_catalog")
        )
        self.cultivation_goals = StringVar(
            value=str(
                project_root / "profiles" / "cultivation_goals.local.yaml"
                if (project_root / "profiles" / "cultivation_goals.local.yaml").exists()
                else project_root / "profiles" / "cultivation_goals.example.yaml"
            )
        )
        self.quest_query = StringVar(value="")
        self.run_count = IntVar(value=1)
        self.live_mode = IntVar(value=0)
        self.inventory_complete = IntVar(value=0)
        # ADB works against the emulator service, not the foreground window.
        # Keep scans quiet by default so list swipes do not distract the user.
        self.background_scan = IntVar(value=1)
        self.snapshot = None
        self.material_snapshot: MaterialSnapshot | None = None
        self.skill_training_snapshots: dict[str, SkillTrainingSnapshot] = {}
        self.task_gate = TaskGate(project_root / ".fgo-assistant" / "active-adb-task.lock")
        self.quest_nodes: dict[str, QuestNode | MooncellArticle] = {}
        self.quest_records: dict[int, QuestRecord] = {}
        self.theme_mode = StringVar(value="系统默认")
        self.status_text = StringVar(value="就绪")
        self.runtime_confirmation = StringVar(value="没有需要确认的运行异常。")
        self.runtime_error_active = False
        self.progress_title = StringVar(value="暂无任务")
        self.progress_detail = StringVar(value="等待开始")
        self.progress_value = tk.DoubleVar(value=0.0)
        self.review_selection = StringVar(value="")
        self.review_search = StringVar(value="")
        self.review_level = StringVar(value="")
        self.review_items: list[ReviewItem] = []
        self.review_index = 0
        self.review_photo: ImageTk.PhotoImage | None = None
        self.material_review_selection = StringVar(value="")
        self.material_review_quantity = StringVar(value="")
        self.material_review_search = StringVar(value="")
        self.material_review_items: list[MaterialReviewItem] = []
        self.material_review_index = 0
        self.material_review_photo: ImageTk.PhotoImage | None = None
        self.skill_review_selection = StringVar(value="")
        self.skill_review_levels = StringVar(value="")
        self.skill_review_search = StringVar(value="")
        self.skill_review_temporary = IntVar(value=0)
        self.skill_review_items: list[SkillTrainingReviewItem] = []
        self.skill_review_index = 0
        self.skill_review_photo: ImageTk.PhotoImage | None = None
        self.pending_text = StringVar(value="待确认项目：0 张")
        self.training_filter = StringVar(value="")
        self.training_selected: set[str] = set()
        self.training_servants: list[TrainingServant] = []
        self.training_data_status = StringVar(value="正在读取采集状态…")
        self.training_photos: list[ImageTk.PhotoImage] = []
        self.training_ascension_start = IntVar(value=0)
        self.training_ascension_target = IntVar(value=4)
        self.training_skill_target = IntVar(value=10)
        self.training_append_target = IntVar(value=0)
        self.training_summary = StringVar(value="尚未选择从者。")
        self.cultivation_plan = None
        self.cultivation_active_material = StringVar(value="当前没有刷取材料。")
        self.cultivation_active_task = None
        self.cultivation_review_index = 0
        self.cultivation_review_issues = []
        self.cultivation_review_materials = StringVar(value="")
        self.cultivation_review_stage = StringVar(value="")
        self.cultivation_review_ap = StringVar(value="40")
        self.cultivation_review_yield = StringVar(value="1")
        self.advanced_settings_visible = False
        self._training_state_loaded = False
        self._form_new()
        self.root.after(150, self._drain_events)

    def _row(self, parent: Frame, label: str, variable: StringVar, browse: bool = False) -> None:
        row = ttk.Frame(parent)
        row.pack(fill=X, pady=4)
        ttk.Label(row, text=label, width=16, anchor="w").pack(side=LEFT)
        ttk.Entry(row, textvariable=variable).pack(side=LEFT, fill=X, expand=True)
        if browse:
            ttk.Button(row, text="选择", command=lambda: self._browse(variable)).pack(
                side=RIGHT, padx=(6, 0)
            )

    def _form(self) -> None:
        form = Frame(self.root, padx=12, pady=10)
        form.pack(fill=X)
        self._row(form, "ADB 路径（可选）", self.adb_path)
        self._row(form, "设备 serial（可选）", self.serial)
        self._row(form, "策略 YAML", self.recipe, browse=True)
        self._row(form, "模板目录", self.template_dir, browse=True)
        self._row(form, "角色扫描布局", self.scan_layout, browse=True)
        self._row(form, "角色头像目录", self.catalog_dir, browse=True)
        self._row(form, "账号练度配置", self.profile, browse=True)
        self._row(form, "材料扫描布局", self.material_scan_layout, browse=True)
        self._row(form, "材料图标目录", self.material_catalog_dir, browse=True)
        self._row(form, "数字模板目录", self.digit_catalog_dir, browse=True)
        self._row(form, "养成目标 YAML", self.cultivation_goals, browse=True)
        self._row(form, "Mooncell 关卡", self.quest_query)
        counts = Frame(form)
        counts.pack(fill=X, pady=4)
        Label(counts, text="执行次数", width=13, anchor="w").pack(side=LEFT)
        Entry(counts, textvariable=self.run_count, width=8).pack(side=LEFT)
        Checkbutton(counts, text="已覆盖完整材料库存", variable=self.inventory_complete).pack(
            side=LEFT, padx=(14, 0)
        )
        buttons = Frame(form)
        buttons.pack(fill=X, pady=(8, 0))
        Button(buttons, text="连接 MuMu", command=self._connect).pack(side=LEFT)
        Button(buttons, text="扫描账号", command=self._scan).pack(side=LEFT, padx=6)
        Button(buttons, text="实时分析", command=self._analyze).pack(side=LEFT)
        Button(buttons, text="校验策略", command=self._validate).pack(side=LEFT, padx=6)
        Button(buttons, text="执行任务", command=self._start).pack(side=LEFT)
        Button(buttons, text="立即停止", command=self.stop_event.set).pack(side=LEFT, padx=6)
        Checkbutton(buttons, text="允许真实点击", variable=self.live_mode).pack(side=LEFT, padx=6)
        cultivation_buttons = Frame(form)
        cultivation_buttons.pack(fill=X, pady=(4, 0))
        Label(cultivation_buttons, text="养成服务", width=13, anchor="w").pack(side=LEFT)
        Button(cultivation_buttons, text="扫描材料", command=self._scan_materials).pack(side=LEFT)
        Button(cultivation_buttons, text="生成养成计划", command=self._plan_cultivation).pack(
            side=LEFT, padx=6
        )
        Button(cultivation_buttons, text="打开手写脚本服务", command=self._open_script_editor).pack(
            side=LEFT
        )
        Button(cultivation_buttons, text="账号资产采集", command=self._open_asset_scanner).pack(
            side=LEFT, padx=6
        )
        workspace = Frame(self.root, padx=12, pady=(0, 12))
        workspace.pack(fill=BOTH, expand=True)
        navigator = Frame(workspace)
        navigator.pack(side=LEFT, fill=BOTH, expand=False)
        Label(navigator, text="关卡思维导图").pack(anchor="w")
        self.quest_view = ttk.Treeview(navigator, show="tree", height=20, selectmode="browse")
        self.quest_view.pack(fill=BOTH, expand=True, side=LEFT)
        scroll = ttk.Scrollbar(navigator, orient="vertical", command=self.quest_view.yview)
        scroll.pack(fill="y", side=RIGHT)
        self.quest_view.configure(yscrollcommand=scroll.set)
        self.quest_view.bind("<<TreeviewSelect>>", self._select_quest_node)
        Button(navigator, text="更新所选节点", command=self._refresh_selected_quests).pack(
            fill=X, pady=(6, 0)
        )
        self.output = Text(workspace, wrap="word", state="normal", width=62)
        self.output.pack(fill=BOTH, expand=True, side=RIGHT, padx=(12, 0))
        self._populate_quest_tree()

    def _form_new(self) -> None:
        """Build the main workbench with a clear run/asset split."""
        shell = ttk.Frame(self.root, style="Shell.TFrame")
        shell.pack(fill=BOTH, expand=True)
        sidebar = ttk.Frame(shell, style="Sidebar.TFrame", width=232, padding=(18, 22))
        sidebar.pack(side=LEFT, fill="y")
        sidebar.pack_propagate(False)
        ttk.Label(sidebar, text="FGO", style="SidebarBrand.TLabel").pack(anchor="w")
        ttk.Label(sidebar, text="自动脚本", style="SidebarSubtitle.TLabel").pack(anchor="w", pady=(0, 26))
        ttk.Label(sidebar, text="WORKSPACE", style="SidebarSection.TLabel").pack(anchor="w", pady=(0, 8))
        content = ttk.Frame(shell, style="Content.TFrame")
        content.pack(side=LEFT, fill=BOTH, expand=True)
        header = ttk.Frame(content, padding=(32, 24, 32, 14))
        header.pack(fill=X)
        ttk.Label(header, text="FGO自动脚本", style="Title.TLabel").pack(side=LEFT)
        ttk.Label(header, text="MODERN", style="Version.TLabel").pack(
            side=LEFT, padx=(10, 0), pady=(5, 0)
        )
        ttk.Label(header, text="本地战斗、扫描与养成工作台", style="Muted.TLabel").pack(
            side=LEFT, padx=(14, 0), pady=(5, 0)
        )
        ttk.Label(header, textvariable=self.status_text, style="Status.TLabel").pack(
            side=RIGHT, padx=(0, 24)
        )
        ttk.Label(header, text="主题", style="Muted.TLabel").pack(side=RIGHT, padx=(8, 0))
        theme_box = ttk.Combobox(
            header,
            textvariable=self.theme_mode,
            values=("系统默认", "浅色", "深色"),
            state="readonly",
            width=10,
        )
        theme_box.pack(side=RIGHT)
        theme_box.bind("<<ComboboxSelected>>", lambda _event: self._apply_theme())

        workspace = ttk.Frame(content, padding=(0, 0, 0, 26))
        workspace.pack(fill=BOTH, expand=True)
        run_tab = ttk.Frame(workspace, padding=16)
        assets_tab = ttk.Frame(workspace, padding=16)
        cultivation_tab = ttk.Frame(workspace, padding=16)
        self.assets_tab = assets_tab
        self.cultivation_tab = cultivation_tab
        self.run_tab = run_tab
        run_tab.place(relx=0, rely=0, relwidth=1, relheight=1)
        assets_tab.place(relx=0, rely=0, relwidth=1, relheight=1)
        cultivation_tab.place(relx=0, rely=0, relwidth=1, relheight=1)
        class _HiddenTabs:
            @staticmethod
            def add(*_args, **_kwargs):
                return None

        tabs = _HiddenTabs()
        tabs.add(run_tab, text="运行中心")
        tabs.add(assets_tab, text="扫描")
        tabs.add(cultivation_tab, text="养成计划")
        for label, index in (("首页", 0), ("运行中心", 0), ("扫描", 1)):
            ttk.Button(sidebar, text=label, style="Nav.TButton", command=lambda selected=index: tabs.select(selected)).pack(fill=X, pady=2)
        ttk.Separator(sidebar).pack(fill=X, pady=22)
        ttk.Label(sidebar, text="SERVICES", style="SidebarSection.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Button(sidebar, text="脚本编辑器", style="Nav.TButton", command=self._open_script_editor).pack(fill=X, pady=2)
        ttk.Button(sidebar, text="账号资产采集", style="Nav.TButton", command=self._open_asset_scanner).pack(fill=X, pady=2)
        sidebar_spacer = ttk.Frame(sidebar, style="Sidebar.TFrame")
        sidebar_spacer.pack(fill="both", expand=True)
        ttk.Label(sidebar, text="本地工作台", style="SidebarFooter.TLabel").pack(anchor="w")
        ttk.Label(sidebar, text="OpenCV · ADB · YAML", style="SidebarFooter.TLabel").pack(anchor="w", pady=(4, 0))
        keep_text = {"FGO", "自动脚本", "WORKSPACE", "本地工作台", "OpenCV · ADB · YAML"}
        for child in tuple(sidebar.winfo_children()):
            try:
                if child.cget("text") not in keep_text:
                    child.destroy()
            except (AttributeError, tk.TclError):
                child.destroy()
        ttk.Button(sidebar, text="运行中心", style="Nav.TButton", command=run_tab.tkraise).pack(fill=X, pady=2)
        ttk.Button(sidebar, text="扫描", style="Nav.TButton", command=assets_tab.tkraise).pack(fill=X, pady=2)
        ttk.Button(sidebar, text="养成计划", style="Nav.TButton", command=self._show_cultivation).pack(fill=X, pady=2)
        run_tab.tkraise()
        run_tab.columnconfigure(0, weight=3)
        run_tab.columnconfigure(1, weight=2)
        # The log is the primary feedback surface while a task is running.
        # Keep it readable even when the configuration, quest detail and
        # stopped-state notice all contain content.
        run_tab.rowconfigure(1, weight=4, minsize=240)
        run_tab.rowconfigure(2, weight=0, minsize=112)
        run_tab.rowconfigure(3, weight=0)

        config = ttk.LabelFrame(run_tab, text="运行配置", padding=14)
        config.grid(row=0, column=0, sticky="nsew", padx=(0, 10), pady=(0, 12))
        emulator_row = ttk.Frame(config)
        emulator_row.pack(fill=X, pady=4)
        ttk.Label(emulator_row, text="模拟器", width=16, anchor="w").pack(side=LEFT)
        ttk.Combobox(
            emulator_row,
            textvariable=self.emulator,
            values=("MuMu", "雷电"),
            state="readonly",
            width=14,
        ).pack(side=LEFT)
        self._row(config, "ADB 路径（可选）", self.adb_path)
        self._row(config, "设备 serial（可选）", self.serial)
        self._row(config, "策略 YAML", self.recipe, browse=True)
        self._row(config, "模板目录", self.template_dir, browse=True)
        self._row(config, "Mooncell 关卡", self.quest_query)
        self.emulator.trace_add("write", self._update_connect_label)
        counts = ttk.Frame(config)
        counts.pack(fill=X, pady=(8, 0))
        ttk.Label(counts, text="执行次数", width=16, anchor="w").pack(side=LEFT)
        ttk.Spinbox(counts, textvariable=self.run_count, from_=1, to=999, width=8).pack(side=LEFT)
        ttk.Checkbutton(counts, text="允许真实点击", variable=self.live_mode).pack(
            side=LEFT, padx=(18, 0)
        )
        actions = ttk.Frame(config)
        actions.pack(fill=X, pady=(14, 0))
        ttk.Button(actions, textvariable=self.connect_label, command=self._connect_async).pack(side=LEFT)
        ttk.Label(actions, textvariable=self.device_status, style="Status.TLabel").pack(side=LEFT, padx=(10, 0))
        ttk.Button(actions, text="实时分析", command=self._analyze).pack(side=LEFT, padx=6)
        ttk.Button(actions, text="校验策略", command=self._validate).pack(side=LEFT)
        ttk.Button(actions, text="执行任务", style="Accent.TButton", command=self._start).pack(
            side=LEFT, padx=6
        )
        ttk.Button(actions, text="立即停止", command=self.stop_event.set).pack(side=LEFT)

        runtime_review = ttk.LabelFrame(run_tab, text="运行异常 · 已停止等待确认", padding=10)
        runtime_review.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        runtime_review.columnconfigure(0, weight=1)
        ttk.Label(runtime_review, textvariable=self.runtime_confirmation, style="Muted.TLabel", wraplength=950).grid(row=0, column=0, sticky="w")
        runtime_actions = ttk.Frame(runtime_review)
        runtime_actions.grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Button(runtime_actions, text="打开故障截图目录", command=self._open_runtime_evidence).pack(side=LEFT)
        ttk.Button(runtime_actions, text="我已确认，返回待机", style="Accent.TButton", command=self._acknowledge_runtime_error).pack(side=LEFT, padx=8)

        navigator = ttk.LabelFrame(run_tab, text="关卡导航", padding=10)
        navigator.grid(row=0, column=1, sticky="nsew", pady=(0, 12))
        navigator.columnconfigure(0, weight=1)
        navigator.rowconfigure(0, weight=1)
        self.quest_view = ttk.Treeview(navigator, show="tree", height=10, selectmode="browse")
        self.quest_view.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(navigator, orient="vertical", command=self.quest_view.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.quest_view.configure(yscrollcommand=scroll.set)
        self.quest_view.bind("<<TreeviewSelect>>", self._select_quest_node)
        ttk.Button(navigator, text="更新所选节点", command=self._refresh_selected_quests_async).grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0)
        )

        console = ttk.LabelFrame(run_tab, text="运行日志", padding=8)
        detail = ttk.LabelFrame(run_tab, text="具体关卡信息", padding=10)
        detail.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(0, 12))
        detail.configure(style="QuestDetail.TLabelframe")
        detail.columnconfigure(0, weight=1)
        self.quest_detail = Text(detail, wrap="word", height=5, relief="flat", state="disabled")
        self.quest_detail.grid(row=0, column=0, sticky="nsew")
        detail_scroll = ttk.Scrollbar(detail, orient="vertical", command=self.quest_detail.yview)
        detail_scroll.grid(row=0, column=1, sticky="ns")
        self.quest_detail.configure(yscrollcommand=detail_scroll.set)

        console.grid(row=1, column=0, columnspan=2, sticky="nsew")
        console.rowconfigure(1, weight=1)
        console.columnconfigure(0, weight=1)
        log_actions = ttk.Frame(console)
        log_actions.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(log_actions, text="实时事件与错误会保留在本地。", style="Muted.TLabel").pack(side=LEFT)
        ttk.Button(log_actions, text="打开完整日志", command=self._open_log_file).pack(side=RIGHT)
        ttk.Button(log_actions, text="清空当前显示", command=self._clear_log_display).pack(side=RIGHT, padx=(0, 8))
        self.output = Text(console, wrap="word", state="normal", height=16, relief="flat")
        self.output.grid(row=1, column=0, sticky="nsew")
        output_scroll = ttk.Scrollbar(console, orient="vertical", command=self.output.yview)
        output_scroll.grid(row=1, column=1, sticky="ns")
        self.output.configure(yscrollcommand=output_scroll.set)

        # This is deliberately outside the scrolling body.  Every scan,
        # including the in-place craft-essence reader below, reports through
        # this *single* bar.  Keeping it fixed avoids the old behaviour where
        # the bar updated correctly but was scrolled out of view as soon as a
        # service opened its result/review panel.
        progress_card = ttk.LabelFrame(assets_tab, text="唯一任务进度", padding=12)
        progress_card.pack(fill=X, padx=16, pady=(0, 8))
        progress_heading = ttk.Frame(progress_card)
        progress_heading.pack(fill=X)
        ttk.Label(progress_heading, textvariable=self.progress_title, style="Section.TLabel").pack(side=LEFT)
        ttk.Label(progress_heading, textvariable=self.progress_detail, style="Muted.TLabel").pack(
            side=LEFT, padx=(12, 0)
        )
        ttk.Progressbar(progress_card, variable=self.progress_value, maximum=100).pack(fill=X, pady=(8, 0))
        pending_row = ttk.Frame(progress_card)
        pending_row.pack(fill=X, pady=(10, 0))
        ttk.Label(pending_row, textvariable=self.pending_text, style="Muted.TLabel").pack(side=LEFT)
        ttk.Button(pending_row, text="打开待确认目录", command=self._open_review_dir).pack(side=RIGHT)
        ttk.Button(pending_row, text="清除无效候选", command=self._discard_invalid_review).pack(side=RIGHT, padx=6)

        canvas = tk.Canvas(assets_tab, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(assets_tab, orient="vertical", command=canvas.yview)
        scroll_body = ttk.Frame(canvas)
        scroll_body.bind(
            "<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.create_window((0, 0), window=scroll_body, anchor="nw", tags="body")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side=LEFT, fill=BOTH, expand=True)
        scrollbar.pack(side=RIGHT, fill="y")

        def fit_scroll_body(event: object) -> None:
            canvas.itemconfigure("body", width=canvas.winfo_width())

        canvas.bind("<Configure>", fit_scroll_body)
        canvas.bind_all(
            "<MouseWheel>",
            lambda event: canvas.yview_scroll(-int(event.delta / 120), "units"),
        )
        debug_bar = ttk.Frame(scroll_body)
        debug_bar.pack(fill=X)
        self.advanced_settings_button = ttk.Button(
            debug_bar,
            text="调试与高级设置  ▸",
            command=self._toggle_advanced_settings,
        )
        self.advanced_settings_button.pack(anchor="w")
        advanced = ttk.LabelFrame(scroll_body, text="调试与高级设置", padding=14)
        self.advanced_settings = advanced
        self._row(advanced, "角色扫描布局", self.scan_layout, browse=True)
        self._row(advanced, "角色头像目录", self.catalog_dir, browse=True)
        self._row(advanced, "账号练度配置", self.profile, browse=True)
        self._row(advanced, "材料扫描布局", self.material_scan_layout, browse=True)
        self._row(advanced, "材料图标目录", self.material_catalog_dir, browse=True)
        self._row(advanced, "数字模板目录", self.digit_catalog_dir, browse=True)
        self._row(advanced, "技能扫描布局", self.skill_training_layout, browse=True)
        self._row(advanced, "技能数字字形目录", self.skill_digit_catalog_dir, browse=True)
        self._row(advanced, "养成目标 YAML", self.cultivation_goals, browse=True)
        scan_options = ttk.Frame(advanced)
        scan_options.pack(fill=X, pady=6)
        ttk.Label(
            scan_options,
            text="所有扫描会自动滑至末页；检测到重复页面或列表结束时立即停止。",
            style="Muted.TLabel",
        ).pack(side=LEFT)
        ttk.Checkbutton(scan_options, text="材料库已完整覆盖", variable=self.inventory_complete).pack(
            side=RIGHT
        )
        ttk.Checkbutton(
            scan_options,
            text="后台静默扫描（不置顶模拟器）",
            variable=self.background_scan,
        ).pack(side=RIGHT, padx=(0, 14))
        self.service_buttons = ttk.Frame(scroll_body)
        self.service_buttons.pack(fill=X, pady=(14, 0))
        ttk.Button(self.service_buttons, text="扫描从者至末页", command=self._scan).pack(side=LEFT)
        ttk.Button(self.service_buttons, text="同步 Mooncell 参考", command=self._sync_servant_catalog).pack(side=LEFT, padx=6)
        ttk.Button(self.service_buttons, text="扫描材料至末页", command=self._scan_materials).pack(
            side=LEFT, padx=6
        )
        ttk.Button(self.service_buttons, text="同步 Mooncell 材料", command=self._sync_material_catalog).pack(side=LEFT)
        ttk.Button(
            self.service_buttons,
            text="同步 Mooncell 礼装资料",
            command=self._sync_craft_essence_catalog,
        ).pack(side=LEFT, padx=6)
        ttk.Button(
            self.service_buttons,
            text="扫描概念礼装",
            style="Accent.TButton",
            command=self._open_craft_essence_scanner,
        ).pack(side=LEFT, padx=6)
        ttk.Button(self.service_buttons, text="扫描从者技能至末页", style="Accent.TButton", command=lambda: self._scan_skill_training("skills")).pack(side=LEFT, padx=6)
        ttk.Button(self.service_buttons, text="扫描追加技能至末页", style="Accent.TButton", command=lambda: self._scan_skill_training("append")).pack(side=LEFT, padx=6)
        ttk.Button(
            self.service_buttons,
            text="清理无用文件",
            command=self._clean_generated_files,
        ).pack(side=LEFT, padx=6)
        review = ttk.LabelFrame(scroll_body, text="低置信度从者确认", padding=12)
        review.pack(fill=X, pady=(14, 0))
        review.columnconfigure(1, weight=1)
        self.review_image = ttk.Label(review, text="暂无待确认头像", anchor="center", width=22)
        self.review_image.grid(row=0, column=0, rowspan=4, sticky="nsw", padx=(0, 14))
        self.review_info = StringVar(value="扫描后，置信度不足的头像会在这里逐一确认。")
        ttk.Label(review, textvariable=self.review_info, style="Muted.TLabel", wraplength=620).grid(row=0, column=1, columnspan=4, sticky="w")
        ttk.Label(review, text="搜索从者", width=14).grid(row=1, column=1, sticky="w", pady=(9, 0))
        search_entry = ttk.Entry(review, textvariable=self.review_search, width=32)
        search_entry.grid(row=1, column=2, sticky="ew", pady=(9, 0))
        ttk.Label(review, text="等级", width=8).grid(row=1, column=3, sticky="w", padx=(8, 0), pady=(9, 0))
        ttk.Entry(review, textvariable=self.review_level, width=12).grid(row=1, column=4, sticky="w", pady=(9, 0))
        self.review_match_list = tk.Listbox(review, height=5, exportselection=False)
        self.review_match_list.grid(row=2, column=1, columnspan=4, sticky="ew", pady=(7, 0))
        self.review_match_list.bind("<<ListboxSelect>>", self._select_review_match)
        self.review_match_list.bind("<Double-Button-1>", lambda _event: self._confirm_typed_review())
        ttk.Button(review, text="确认候选", command=self._confirm_suggested_review).grid(row=3, column=1, sticky="w", pady=(9, 0))
        ttk.Button(review, text="确认选择", style="Accent.TButton", command=self._confirm_typed_review).grid(row=3, column=2, sticky="w", padx=6, pady=(9, 0))
        ttk.Button(review, text="跳过", command=self._next_review).grid(row=3, column=3, sticky="w", pady=(9, 0))
        self.review_search.trace_add("write", self._refresh_review_matches)
        material_review = ttk.LabelFrame(scroll_body, text="低置信度材料确认", padding=12)
        material_review.pack(fill=X, pady=(14, 0))
        material_review.columnconfigure(1, weight=1)
        self.material_review_image = ttk.Label(material_review, text="暂无待确认材料", width=18, anchor="center")
        self.material_review_image.grid(row=0, column=0, rowspan=4, sticky="nsw", padx=(0, 14))
        self.material_review_info = StringVar(value="材料图标或数量无法可靠读取时，会在这里确认。")
        ttk.Label(material_review, textvariable=self.material_review_info, style="Muted.TLabel", wraplength=620).grid(row=0,column=1,columnspan=4,sticky="w")
        ttk.Label(material_review, text="搜索材料", width=12).grid(row=1,column=1,sticky="w",pady=(9,0))
        ttk.Entry(material_review,textvariable=self.material_review_search,width=28).grid(row=1,column=2,sticky="ew",pady=(9,0))
        ttk.Label(material_review,text="数量",width=8).grid(row=1,column=3,sticky="w",padx=(8,0),pady=(9,0))
        ttk.Entry(material_review,textvariable=self.material_review_quantity,width=10).grid(row=1,column=4,sticky="w",pady=(9,0))
        self.material_review_match_list = tk.Listbox(material_review,height=4,exportselection=False)
        self.material_review_match_list.grid(row=2,column=1,columnspan=4,sticky="ew",pady=(7,0))
        self.material_review_match_list.bind("<<ListboxSelect>>", self._select_material_review_match)
        self.material_review_match_list.bind("<Double-Button-1>", lambda _event: self._confirm_material_review())
        ttk.Button(material_review,text="确认材料与数量",style="Accent.TButton",command=self._confirm_material_review).grid(row=3,column=1,sticky="w",pady=(9,0))
        ttk.Button(material_review,text="跳过",command=self._next_material_review).grid(row=3,column=2,sticky="w",padx=6,pady=(9,0))
        self.material_review_search.trace_add("write", self._refresh_material_review_matches)
        skill_review = ttk.LabelFrame(scroll_body, text="低置信度技能养成确认", padding=12)
        skill_review.pack(fill=X, pady=(14, 0))
        skill_review.columnconfigure(1, weight=1)
        self.skill_review_image = ttk.Label(skill_review, text="暂无待确认技能卡", width=22, anchor="center")
        self.skill_review_image.grid(row=0, column=0, rowspan=5, sticky="nsw", padx=(0, 14))
        self.skill_review_info = StringVar(value="技能等级或从者匹配无法可靠读取时，会在这里确认。")
        ttk.Label(skill_review, textvariable=self.skill_review_info, style="Muted.TLabel", wraplength=620).grid(row=0, column=1, columnspan=4, sticky="w")
        ttk.Label(skill_review, text="搜索从者", width=12).grid(row=1, column=1, sticky="w", pady=(9, 0))
        ttk.Entry(skill_review, textvariable=self.skill_review_search, width=28).grid(row=1, column=2, sticky="ew", pady=(9, 0))
        ttk.Label(skill_review, text="等级", width=8).grid(row=1, column=3, sticky="w", padx=(8, 0), pady=(9, 0))
        ttk.Entry(skill_review, textvariable=self.skill_review_levels, width=16).grid(row=1, column=4, sticky="w", pady=(9, 0))
        self.skill_review_match_list = tk.Listbox(skill_review, height=4, exportselection=False)
        self.skill_review_match_list.grid(row=2, column=1, columnspan=4, sticky="ew", pady=(7, 0))
        self.skill_review_match_list.bind("<<ListboxSelect>>", self._select_skill_review_match)
        ttk.Checkbutton(skill_review, text="临时加入（排除，不加入养成）", variable=self.skill_review_temporary).grid(row=3, column=1, columnspan=3, sticky="w", pady=(7, 0))
        ttk.Button(skill_review, text="确认从者与等级", style="Accent.TButton", command=self._confirm_skill_review).grid(row=4, column=1, sticky="w", pady=(9, 0))
        ttk.Button(skill_review, text="跳过", command=self._next_skill_review).grid(row=4, column=2, sticky="w", padx=6, pady=(9, 0))
        self.skill_review_search.trace_add("write", self._refresh_skill_review_matches)
        skill_inventory = ttk.LabelFrame(scroll_body, text="待养成技能统计", padding=12)
        skill_inventory.pack(fill=X, pady=(14, 0))
        self.skill_training_inventory = ttk.Frame(skill_inventory)
        self.skill_training_inventory.pack(fill=X)
        inventory = ttk.LabelFrame(scroll_body, text="材料库存统计", padding=12)
        inventory.pack(fill=X, pady=(14, 0))
        self.material_inventory = ttk.Frame(inventory)
        self.material_inventory.pack(fill=X)
        self.assets_canvas = canvas
        self.service_host = ttk.LabelFrame(scroll_body, text="礼装扫描与低置信度确认", padding=12)
        self.service_host.pack(fill=BOTH, expand=True, pady=(14, 0))
        self.service_host_placeholder = ttk.Label(
            self.service_host,
            text="点击上方“扫描概念礼装”后，这里会显示礼装扫描、候选搜索、等级输入和“确认候选 / 确认选择 / 跳过”。",
            style="Muted.TLabel",
            wraplength=900,
        )
        self.service_host_placeholder.pack(anchor="w", padx=10, pady=10)
        self._apply_theme()
        self._populate_quest_tree()
        self._reload_roster_review()
        self._reload_material_review()
        self._reload_skill_review()
        snapshot_path = self.project_root / ".fgo-assistant" / "material-snapshot.json"
        if snapshot_path.exists():
            try:
                self.material_snapshot = MaterialSnapshot.load(snapshot_path)
                self._render_material_inventory(self.material_snapshot)
            except (OSError, ValueError, TypeError, KeyError):
                pass
        for kind in ("skills", "append"):
            path = self.project_root / ".fgo-assistant" / f"{kind}-training-snapshot.json"
            if path.exists():
                try:
                    self.skill_training_snapshots[kind] = SkillTrainingSnapshot.load(path)
                except (OSError, ValueError, TypeError, KeyError):
                    continue
        self._render_skill_training_inventory()
        self._build_cultivation_tab(cultivation_tab)

    def _show_cultivation(self) -> None:
        self._reload_training_servants()
        self._refresh_training_data_status()
        self.cultivation_tab.tkraise()

    def _build_cultivation_tab(self, tab: ttk.Frame) -> None:
        """Independent cultivation workspace; all targets are explicit and reviewable."""
        # This page contains both a portrait grid and a farming queue.  Keep
        # the grid readable on shorter windows by scrolling the whole page
        # instead of allowing later sections to collapse it to one text line.
        self.cultivation_canvas = tk.Canvas(
            tab, highlightthickness=0, borderwidth=0, background="#000000"
        )
        cultivation_scroll = ttk.Scrollbar(
            tab,
            orient="vertical",
            command=self.cultivation_canvas.yview,
            style="Modern.Vertical.TScrollbar",
        )
        body = ttk.Frame(self.cultivation_canvas)
        body.bind(
            "<Configure>",
            lambda _event: self.cultivation_canvas.configure(
                scrollregion=self.cultivation_canvas.bbox("all")
            ),
        )
        self.cultivation_canvas.create_window((0, 0), window=body, anchor="nw", tags="body")
        self.cultivation_canvas.configure(yscrollcommand=cultivation_scroll.set)
        self.cultivation_canvas.pack(side=LEFT, fill=BOTH, expand=True)
        cultivation_scroll.pack(side=RIGHT, fill="y")
        self.cultivation_canvas.bind(
            "<Configure>",
            lambda _event: self.cultivation_canvas.itemconfigure(
                "body", width=self.cultivation_canvas.winfo_width()
            ),
        )
        tab = body
        tab.columnconfigure(0, weight=3)
        tab.columnconfigure(1, weight=2)
        tab.rowconfigure(2, weight=1, minsize=300)
        tab.rowconfigure(3, minsize=230)
        heading = ttk.Frame(tab)
        heading.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        ttk.Label(heading, text="养成计划", style="Title.TLabel").pack(side=LEFT)
        ttk.Label(
            heading,
            text="从已确认扫描结果建立目标；缺失练度不会被猜测。",
            style="Muted.TLabel",
        ).pack(side=LEFT, padx=(12, 0), pady=(5, 0))
        ttk.Button(heading, text="刷新扫描结果", command=self._reload_training_servants).pack(side=RIGHT)

        confirmed = ttk.LabelFrame(tab, text="已确认扫描数据", padding=12)
        confirmed.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        ttk.Label(confirmed, textvariable=self.training_data_status, style="Muted.TLabel", wraplength=960).pack(anchor="w")
        confirmed_actions = ttk.Frame(confirmed)
        confirmed_actions.pack(fill=X, pady=(10, 0))
        ttk.Button(confirmed_actions, text="前往扫描", style="Accent.TButton", command=self._show_scan).pack(side=LEFT, padx=8)
        ttk.Label(
            confirmed_actions,
            text="从者、材料、普通技能与追加技能均在“扫描”页面采集和确认。",
            style="Muted.TLabel",
        ).pack(side=LEFT, padx=(10, 0))

        roster = ttk.LabelFrame(tab, text="已拥有从者 · 点击头像多选", padding=12)
        roster.grid(row=2, column=0, sticky="nsew", padx=(0, 10))
        roster.columnconfigure(0, weight=1)
        roster.rowconfigure(1, weight=1)
        filter_row = ttk.Frame(roster)
        filter_row.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Label(filter_row, text="筛选").pack(side=LEFT)
        ttk.Entry(filter_row, textvariable=self.training_filter, width=26).pack(side=LEFT, padx=(8, 0))
        ttk.Label(filter_row, textvariable=self.training_summary, style="Muted.TLabel").pack(side=RIGHT)
        self.training_filter.trace_add("write", lambda *_args: self._render_training_servants())
        self.training_canvas = tk.Canvas(
            roster, highlightthickness=0, borderwidth=0, background="#000000"
        )
        self.training_scroll = ttk.Scrollbar(
            roster, orient="vertical", command=self.training_canvas.yview,
            style="Modern.Vertical.TScrollbar",
        )
        self.training_cards = ttk.Frame(self.training_canvas, style="TrainingCards.TFrame")
        self.training_cards.bind(
            "<Configure>", lambda _event: self.training_canvas.configure(scrollregion=self.training_canvas.bbox("all"))
        )
        self.training_canvas.create_window((0, 0), window=self.training_cards, anchor="nw", tags="cards")
        self.training_canvas.configure(yscrollcommand=self.training_scroll.set)
        self.training_canvas.grid(row=1, column=0, sticky="nsew")
        self.training_scroll.grid(row=1, column=1, sticky="ns")
        self.training_canvas.bind(
            "<Configure>", lambda _event: self.training_canvas.itemconfigure("cards", width=self.training_canvas.winfo_width())
        )

        controls = ttk.LabelFrame(tab, text="养成起点与终点", padding=14)
        controls.grid(row=2, column=1, sticky="nsew")
        ttk.Label(controls, text="这些设置会应用到已选中的全部从者。", style="Muted.TLabel", wraplength=320).pack(anchor="w", pady=(0, 12))
        self._training_spin_row(controls, "灵基起点（0–4）", self.training_ascension_start, 0, 4)
        self._training_spin_row(controls, "灵基终点（0–4）", self.training_ascension_target, 0, 4)
        self._training_spin_row(controls, "技能终点（1–10）", self.training_skill_target, 1, 10)
        self._training_spin_row(controls, "追加终点（0–10）", self.training_append_target, 0, 10)
        ttk.Separator(controls).pack(fill=X, pady=14)
        ttk.Button(controls, text="计算材料与推荐关卡", style="Accent.TButton", command=self._plan_selected_cultivation).pack(fill=X)
        ttk.Label(
            controls,
            text="计算会读取本地材料库存，并从 Mooncell 查询各材料的推荐关卡与期望次数。",
            style="Muted.TLabel",
            wraplength=320,
        ).pack(anchor="w", pady=(10, 0))

        result = ttk.LabelFrame(tab, text="材料缺口与刷取队列", padding=12)
        result.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=(12, 0))
        result.columnconfigure(0, weight=1)
        result.rowconfigure(0, weight=1)
        self.cultivation_output = Text(
            result,
            height=10,
            wrap="word",
            relief="flat",
            state="disabled",
            background="#000000",
            foreground="#f5f5f5",
            insertbackground="#f5f5f5",
            selectbackground="#60a5fa",
            selectforeground="#ffffff",
        )
        self.cultivation_output.grid(row=0, column=0, sticky="nsew")
        result_scroll = ttk.Scrollbar(
            result, orient="vertical", command=self.cultivation_output.yview,
            style="Modern.Vertical.TScrollbar",
        )
        result_scroll.grid(row=0, column=1, sticky="ns")
        self.cultivation_output.configure(yscrollcommand=result_scroll.set)
        result_actions = ttk.Frame(result)
        result_actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(result_actions, text="开始当前材料刷取", style="Accent.TButton", command=self._send_farm_to_runner).pack(side=LEFT)
        ttk.Button(result_actions, text="刷完后重新扫描材料", command=self._refresh_farming_progress).pack(side=LEFT, padx=8)
        ttk.Label(result_actions, textvariable=self.cultivation_active_material, style="Muted.TLabel").pack(side=LEFT, padx=(4, 0))
        review = ttk.LabelFrame(tab, text="Mooncell 解析失败 · 人工确认", padding=12)
        review.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        review.columnconfigure(1, weight=1)
        self.cultivation_review_info = StringVar(value="没有待确认的 Mooncell 解析项目。")
        ttk.Label(review, textvariable=self.cultivation_review_info, style="Muted.TLabel", wraplength=820).grid(row=0, column=0, columnspan=5, sticky="w")
        ttk.Label(review, text="材料需求（名称:数量，用逗号分隔）", width=26).grid(row=1, column=0, sticky="w", pady=(10, 0))
        ttk.Entry(review, textvariable=self.cultivation_review_materials).grid(row=1, column=1, columnspan=4, sticky="ew", pady=(10, 0))
        ttk.Label(review, text="推荐关卡", width=12).grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(review, textvariable=self.cultivation_review_stage).grid(row=2, column=1, sticky="ew", pady=(8, 0))
        ttk.Label(review, text="AP").grid(row=2, column=2, sticky="e", padx=(10, 4), pady=(8, 0))
        ttk.Entry(review, textvariable=self.cultivation_review_ap, width=7).grid(row=2, column=3, sticky="w", pady=(8, 0))
        ttk.Label(review, text="每场期望掉落").grid(row=2, column=4, sticky="w", padx=(10, 4), pady=(8, 0))
        ttk.Entry(review, textvariable=self.cultivation_review_yield, width=8).grid(row=2, column=5, sticky="w", pady=(8, 0))
        actions = ttk.Frame(review)
        actions.grid(row=3, column=0, columnspan=6, sticky="ew", pady=(10, 0))
        ttk.Button(actions, text="打开 Mooncell 页面", command=self._open_cultivation_review_source).pack(side=LEFT)
        ttk.Button(actions, text="保存确认并重新计算", style="Accent.TButton", command=self._confirm_cultivation_review).pack(side=LEFT, padx=8)
        ttk.Button(actions, text="下一项", command=self._next_cultivation_review).pack(side=LEFT)
        self._reload_training_servants()
        self._refresh_training_data_status()
        # This workspace is created after the initial global theme pass.
        # Apply it once more so its Tk Canvas widgets never retain white.
        self._apply_theme()

    def _refresh_training_data_status(self) -> None:
        """Make data provenance visible instead of showing opaque question marks."""
        root = self.project_root / ".fgo-assistant"
        roster = self._review_store().confirmations()
        roster_progress = self._review_store().progress()
        skill_snapshot = self.skill_training_snapshots.get("skills")
        append_snapshot = self.skill_training_snapshots.get("append")
        skill_known = sum(
            hit.servant_id is not None and hit.levels is not None and not hit.temporary
            for hit in (skill_snapshot.hits if skill_snapshot else ())
        )
        append_known = sum(
            hit.servant_id is not None and hit.levels is not None and not hit.temporary
            for hit in (append_snapshot.hits if append_snapshot else ())
        )
        pending_roster = len(self._review_store().pending())
        pending_skills = len(self._skill_review_store().pending())
        self.training_data_status.set(
            f"从者等级：已确认 {len(roster_progress)} / 已识别 {len(roster)}；"
            f"普通技能：已确认 {skill_known}；追加技能：已确认 {append_known}。"
            f"待确认项目：从者 {pending_roster}，技能 {pending_skills}。"
        )

    def _scroll_assets_to(self, target: object) -> None:
        """Reveal an in-window asset action without opening a second window."""
        if not hasattr(self, "assets_canvas") or not isinstance(target, tk.Misc):
            return
        self.assets_tab.tkraise()

        def reveal() -> None:
            canvas = self.assets_canvas
            total = max(1, canvas.bbox("all")[3] if canvas.bbox("all") else 1)
            position = max(0, target.winfo_y() - 24)
            canvas.yview_moveto(min(1.0, position / total))

        self.root.after_idle(reveal)

    def _show_scan(self) -> None:
        """Open the only scanning workspace without duplicating its controls."""
        self.assets_tab.tkraise()
        self._scroll_assets_to(self.service_buttons)

    def _toggle_advanced_settings(self) -> None:
        """Show path and layout controls only when manual debugging needs them."""
        self.advanced_settings_visible = not self.advanced_settings_visible
        if self.advanced_settings_visible:
            self.advanced_settings.pack(fill=X, pady=(10, 0), before=self.service_buttons)
            self.advanced_settings_button.configure(text="调试与高级设置  ▾")
            self._scroll_assets_to(self.advanced_settings)
        else:
            self.advanced_settings.pack_forget()
            self.advanced_settings_button.configure(text="调试与高级设置  ▸")

    def _scan_roster_from_cultivation(self) -> None:
        self._scroll_assets_to(self.service_buttons)
        self._scan()

    def _scan_skill_training_from_cultivation(self, kind: str) -> None:
        self._scroll_assets_to(self.service_buttons)
        self._scan_skill_training(kind)

    def _open_training_review_from_cultivation(self) -> None:
        if self.skill_review_items:
            self._scroll_assets_to(self.skill_review_image)
        elif self.review_items:
            self._scroll_assets_to(self.review_image)
        else:
            self._scroll_assets_to(self.service_buttons)
            messagebox.showinfo("暂无待确认", "尚无待确认项目。请先在对应的游戏列表页扫描从者等级、普通技能或追加技能。")

    @staticmethod
    def _training_spin_row(parent: ttk.Frame, label: str, variable: IntVar, lower: int, upper: int) -> None:
        row = ttk.Frame(parent)
        row.pack(fill=X, pady=5)
        ttk.Label(row, text=label, width=19, anchor="w").pack(side=LEFT)
        # Native Tk spinboxes render platform-specific square buttons.  Use a
        # compact, explicit arrow stepper so all themes show the same control.
        stepper = ttk.Frame(row, style="Stepper.TFrame")
        stepper.pack(side=RIGHT)
        entry = ttk.Entry(stepper, textvariable=variable, width=6, justify="center")
        entry.grid(row=0, column=0, rowspan=2, sticky="ns")

        def step(amount: int) -> None:
            try:
                current = int(variable.get())
            except (TypeError, ValueError, tk.TclError):
                current = lower
            variable.set(max(lower, min(upper, current + amount)))

        ttk.Button(stepper, text="▲", style="Stepper.TButton", width=2, command=lambda: step(1)).grid(
            row=0, column=1, sticky="ew"
        )
        ttk.Button(stepper, text="▼", style="Stepper.TButton", width=2, command=lambda: step(-1)).grid(
            row=1, column=1, sticky="ew"
        )

    def _reload_training_servants(self) -> None:
        if not self._training_state_loaded:
            self._restore_training_workspace()
        self.training_servants = load_training_servants(self.project_root, Path(self.catalog_dir.get()))
        available = {item.servant_id for item in self.training_servants}
        self.training_selected.intersection_update(available)
        self._render_training_servants()

    @staticmethod
    def _training_levels(values: tuple[int | None, ...]) -> str:
        return "/".join("?" if value is None else str(value) for value in values)

    def _render_training_servants(self) -> None:
        if not hasattr(self, "training_cards"):
            return
        for child in self.training_cards.winfo_children():
            child.destroy()
        self.training_photos = []
        query = self.training_filter.get().strip().casefold()
        servants = [item for item in self.training_servants if not query or query in item.name.casefold() or query in item.servant_id]
        self.training_summary.set(f"已选 {len(self.training_selected)} · 可用 {len(self.training_servants)}")
        if not servants:
            ttk.Label(
                self.training_cards,
                text="暂无已确认从者。请先在“扫描”完成从者头像确认与技能/追加技能扫描。",
                style="Muted.TLabel",
                wraplength=520,
            ).pack(anchor="w", padx=6, pady=8)
            return
        # Two responsive columns leave enough reading width for the scan
        # status and both skill lines.  The former fixed three-column grid
        # clipped Chinese labels at ordinary desktop widths.
        card_columns = 2
        available_width = max(520, self.training_canvas.winfo_width())
        text_width = max(220, (available_width - 48) // card_columns - 36)
        for column in range(card_columns):
            self.training_cards.columnconfigure(column, weight=1, uniform="training-card")
        for index, servant in enumerate(servants):
            selected = servant.servant_id in self.training_selected
            card = ttk.Frame(self.training_cards, style="MaterialCard.TFrame", padding=8)
            card.grid(
                row=index // card_columns, column=index % card_columns,
                sticky="nsew", padx=(0, 8), pady=(0, 8),
            )
            photo = None
            if servant.portrait is not None:
                try:
                    with Image.open(servant.portrait) as image:
                        image.thumbnail((54, 54))
                        photo = ImageTk.PhotoImage(image.copy())
                    self.training_photos.append(photo)
                except OSError:
                    photo = None
            button_text = ("✓ " if selected else "") + servant.name
            button = ttk.Button(
                card,
                text=button_text,
                image=photo,
                compound="left",
                command=lambda servant_id=servant.servant_id: self._toggle_training_servant(servant_id),
            )
            button.pack(fill=X)
            level = "待扫描" if servant.level is None else f"{servant.level}/{servant.max_level}"
            ascension = "待判定" if servant.ascension is None else str(servant.ascension)
            ttk.Label(
                card,
                text=f"等级 {level} · 灵基 {ascension}\n技能 {self._training_levels(servant.skills)}",
                style="Muted.TLabel", justify=LEFT, wraplength=text_width,
            ).pack(anchor="w", pady=(5, 0), fill=X)
            ttk.Label(
                card, text=f"追加 {self._training_levels(servant.append_skills)}",
                style="Muted.TLabel", justify=LEFT, wraplength=text_width,
            ).pack(anchor="w", fill=X)

    def _toggle_training_servant(self, servant_id: str) -> None:
        if servant_id in self.training_selected:
            self.training_selected.remove(servant_id)
        else:
            self.training_selected.add(servant_id)
        self._save_training_workspace()
        self._render_training_servants()

    def _workspace_state_path(self) -> Path:
        return self.project_root / ".fgo-assistant" / "cultivation-workspace.json"

    def _restore_training_workspace(self) -> None:
        self._training_state_loaded = True
        try:
            raw = json.loads(self._workspace_state_path().read_text(encoding="utf-8"))
            self.training_selected = {str(item) for item in raw.get("selected_servants", [])}
            self.training_ascension_start.set(int(raw.get("ascension_start", 0)))
            self.training_ascension_target.set(int(raw.get("ascension_target", 4)))
            self.training_skill_target.set(int(raw.get("skill_target", 10)))
            self.training_append_target.set(int(raw.get("append_target", 0)))
        except (OSError, TypeError, ValueError, KeyError):
            return

    def _save_training_workspace(self, plan_text: str | None = None) -> None:
        path = self._workspace_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        raw: dict[str, object] = {
            "schema_version": 1,
            "selected_servants": sorted(self.training_selected),
            "ascension_start": self.training_ascension_start.get(),
            "ascension_target": self.training_ascension_target.get(),
            "skill_target": self.training_skill_target.get(),
            "append_target": self.training_append_target.get(),
        }
        if plan_text is not None:
            raw["plan_text"] = plan_text
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")

    def _set_cultivation_output(self, text: str) -> None:
        self.cultivation_output.configure(state="normal")
        self.cultivation_output.delete("1.0", END)
        self.cultivation_output.insert("1.0", text)
        self.cultivation_output.configure(state="disabled")

    def _cultivation_review_store(self) -> CultivationReviewStore:
        return CultivationReviewStore(self.project_root / ".fgo-assistant" / "cultivation-review.json")

    def _show_cultivation_review(self) -> None:
        if not hasattr(self, "cultivation_review_info"):
            return
        if not self.cultivation_review_issues:
            self.cultivation_review_info.set("没有待确认的 Mooncell 解析项目。")
            self.cultivation_review_materials.set("")
            self.cultivation_review_stage.set("")
            return
        issue = self.cultivation_review_issues[self.cultivation_review_index]
        self.cultivation_review_info.set(f"{self.cultivation_review_index + 1}/{len(self.cultivation_review_issues)} · {issue.label}：{issue.reason}")
        self.cultivation_review_materials.set("")
        self.cultivation_review_stage.set("")

    def _next_cultivation_review(self) -> None:
        if self.cultivation_review_issues:
            self.cultivation_review_index = (self.cultivation_review_index + 1) % len(self.cultivation_review_issues)
        self._show_cultivation_review()

    def _open_cultivation_review_source(self) -> None:
        if self.cultivation_review_issues:
            import webbrowser
            webbrowser.open(self.cultivation_review_issues[self.cultivation_review_index].source_url)

    def _confirm_cultivation_review(self) -> None:
        if not self.cultivation_review_issues:
            return
        issue = self.cultivation_review_issues[self.cultivation_review_index]
        store = self._cultivation_review_store()
        try:
            if issue.kind == "requirements":
                amounts = tuple(
                    MaterialAmount(name.strip(), int(count.strip()))
                    for name, count in (part.split(":", 1) for part in self.cultivation_review_materials.get().split(",") if part.strip())
                )
                if not amounts:
                    raise ValueError("至少填写一种材料，例如 英雄之证:30")
                store.confirm_requirements(issue.key, amounts)
            else:
                source = FarmingSource(issue.key, self.cultivation_review_stage.get().strip(), int(self.cultivation_review_ap.get()), float(self.cultivation_review_yield.get()), None, issue.source_url)
                store.confirm_source(source)
        except (ValueError, TypeError) as error:
            messagebox.showerror("确认内容无效", str(error))
            return
        self._plan_selected_cultivation()

    def _plan_selected_cultivation(self) -> None:
        selected = [item for item in self.training_servants if item.servant_id in self.training_selected]
        if not selected:
            messagebox.showinfo("选择从者", "请先点击一个或多个已拥有从者的头像。")
            return
        if self.training_ascension_target.get() < self.training_ascension_start.get():
            messagebox.showerror("目标无效", "灵基终点不能低于起点。")
            return
        snapshot = self.material_snapshot
        cache = self.project_root / ".fgo-assistant" / "material-snapshot.json"
        if snapshot is None and cache.exists():
            try:
                snapshot = MaterialSnapshot.load(cache)
            except (OSError, ValueError, TypeError, KeyError):
                snapshot = None
        if snapshot is None:
            messagebox.showinfo("需要材料库存", "请先在“扫描”页面扫描并确认材料库存。")
            return
        for item in selected:
            known_skills = [value for value in item.skills if value is not None]
            known_append = [value for value in item.append_skills if value is not None]
            if known_skills and max(known_skills) > self.training_skill_target.get():
                messagebox.showerror("目标无效", f"{item.name} 的扫描技能等级高于所选终点。")
                return
            if self.training_append_target.get() and known_append and max(known_append) > self.training_append_target.get():
                messagebox.showerror("目标无效", f"{item.name} 的扫描追加技能等级高于所选终点。")
                return
        goals = tuple(
            CultivationGoal(
                servant=item.name,
                servant_page=item.name,
                ascension=LevelTarget(
                    item.ascension if item.ascension is not None else self.training_ascension_start.get(),
                    self.training_ascension_target.get(),
                ),
                skills=tuple(
                    LevelTarget(value, self.training_skill_target.get())
                    for value in item.skills
                    if value is not None
                ),
                append_skills=tuple(
                    LevelTarget(value, self.training_append_target.get())
                    for value in item.append_skills
                    if value is not None and self.training_append_target.get() > 0
                ),
            )
            for item in selected
        )

        def work() -> None:
            try:
                self.events.put("__progress__:养成计划|20|正在从 Mooncell 计算消耗与推荐关卡")
                plan = CultivationPlanner().build(
                    goals,
                    snapshot.stock_by_material(),
                    inventory_confirmed_complete=snapshot.inventory_confirmed_complete,
                    requirement_overrides=self._cultivation_review_store().requirements(),
                    source_overrides=self._cultivation_review_store().sources(),
                )
                self.cultivation_plan = plan
                self.cultivation_active_task = next(
                    (item for item in plan.tasks if item.status == "ready" and item.source is not None and (item.deficit or 0) > 0),
                    None,
                )
                self.ui_events.put(("cultivation_plan", (plan.format(), list(plan.review_issues))))
                self.events.put("__progress__:养成计划|100|材料计划已生成")
            except Exception as error:  # noqa: BLE001
                self.events.put(f"__progress__:养成计划|0|失败：{error}")
                self.ui_events.put(("cultivation_plan", f"养成计划未生成：{error}"))

        self._launch_task("养成计划", work)

    def _send_farm_to_runner(self) -> None:
        if self.cultivation_plan is None:
            messagebox.showinfo("尚无刷取队列", "请先计算材料与推荐关卡。")
            return
        task = self.cultivation_active_task
        if task is None or task.source is None or task.expected_runs is None:
            messagebox.showinfo("没有可发送任务", "当前计划没有具备可靠库存和 Mooncell 推荐关卡的材料。")
            return
        self.quest_query.set(task.source.stage)
        self.run_count.set(max(1, task.expected_runs))
        self.cultivation_active_material.set(
            f"当前：{task.material}，缺 {task.deficit}；本轮建议 {task.expected_runs} 次。完成后重新扫描材料。"
        )
        self.events.put(f"已将当前单材料「{task.material}」刷取任务发送至运行中心：{task.source.stage} × {task.expected_runs}。")
        # The runner requires a separately reviewed strategy YAML; selecting a
        # Mooncell source must not be treated as permission to click blindly.
        self.run_tab.tkraise()

    def _refresh_farming_progress(self) -> None:
        if self.cultivation_active_task is None:
            messagebox.showinfo("没有当前材料", "请先计算养成计划。")
            return
        material = self.cultivation_active_task.material
        self.cultivation_active_material.set(f"正在重新扫描库存，以确认「{material}」实际掉落…")

        def finish() -> None:
            self._plan_selected_cultivation()

        self._scan_materials_after(finish)

    def _scan_materials_after(self, after) -> None:
        """Run a normal material scan, then re-plan from actual stock."""
        pages = self.SCAN_PAGE_SAFETY_CAP
        inventory_complete = bool(self.inventory_complete.get())
        material_catalog = Path(self.material_catalog_dir.get())
        layout = MaterialScanLayout.from_yaml(Path(self.material_scan_layout.get()))
        scanner = self._material_scanner()
        client = self._client()

        def work() -> None:
            try:
                self.events.put("__progress__:材料复核|5|正在扫描实际材料库存")
                self.material_snapshot, output = scanner.scan_and_save(
                    client, layout, self.project_root / ".fgo-assistant" / "material-snapshot.json",
                    pages=pages, scroll=pages > 1, inventory_confirmed_complete=inventory_complete,
                    stop_event=self.stop_event,
                )
                pending = self._material_review_store().queue_hits(self.material_snapshot.hits)
                self.ui_events.put(("material_review", pending))
                self.ui_events.put(("material_snapshot", self.material_snapshot))
                self.events.put(f"材料复核完成：{output}")
                self.root.after(0, after)
            except Exception as error:  # noqa: BLE001
                self.events.put(f"材料复核失败：{error}")

        self._launch_task("材料复核", work)

    def _system_is_dark(self) -> bool:
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            )
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
        except (ImportError, OSError, TypeError, ValueError):
            return False

    def _apply_theme(self) -> None:
        dark = self.theme_mode.get() == "深色" or (
            self.theme_mode.get() == "系统默认" and self._system_is_dark()
        )
        colors = (
            {
                "bg": "#000000", "surface": "#111111", "fg": "#f5f5f5", "muted": "#a3a3a3",
                "accent": "#60a5fa", "accent_active": "#3b82f6", "border": "#2f2f2f",
                "console": "#050505",
            }
            if dark
            else
            {
                "bg": "#f5f7fb", "surface": "#ffffff", "fg": "#1f2937", "muted": "#64748b",
                "accent": "#2563eb", "accent_active": "#1d4ed8", "border": "#dbe3ef",
                "console": "#f8fafc",
            }
        )
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=colors["bg"], foreground=colors["fg"], font=("Segoe UI", 10))
        style.configure("TFrame", background=colors["bg"])
        style.configure("TrainingCards.TFrame", background="#000000" if dark else colors["surface"])
        style.configure("Stepper.TFrame", background=colors["surface"])
        style.configure("MaterialCard.TFrame", background=colors["surface"], borderwidth=1, relief="solid")
        style.configure("MaterialName.TLabel", background=colors["surface"], foreground=colors["fg"], font=("Segoe UI", 10, "bold"))
        style.configure("MaterialAmount.TLabel", background=colors["surface"], foreground=colors["accent"], font=("Segoe UI", 12, "bold"))
        style.configure("SkillCard.TFrame", background=colors["surface"], borderwidth=1, relief="solid")
        style.configure("SkillName.TLabel", background=colors["surface"], foreground=colors["fg"], font=("Segoe UI", 10, "bold"))
        style.configure("SkillLevel.TLabel", background=colors["surface"], foreground=colors["accent"], font=("Segoe UI", 12, "bold"))
        style.configure("Shell.TFrame", background=colors["bg"])
        style.configure("Content.TFrame", background=colors["bg"])
        style.configure("Sidebar.TFrame", background="#000000")
        style.configure("SidebarBrand.TLabel", background="#000000", foreground="#ffffff", font=("Segoe UI", 22, "bold"))
        style.configure("SidebarSubtitle.TLabel", background="#000000", foreground="#a3a3a3", font=("Segoe UI", 10))
        style.configure("SidebarSection.TLabel", background="#000000", foreground="#8a8a8a", font=("Segoe UI", 8, "bold"))
        style.configure("SidebarFooter.TLabel", background="#000000", foreground="#909090", font=("Segoe UI", 9))
        style.configure("Nav.TButton", background="#000000", foreground="#eeeeee", borderwidth=0, anchor="w", padding=(12, 10))
        style.map("Nav.TButton", background=[("active", "#2f2f2f"), ("pressed", "#2f2f2f")], foreground=[("active", "#FFFFFF")])
        style.configure("TNotebook", background=colors["bg"], borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure(
            "TNotebook.Tab",
            background=colors["surface"],
            foreground=colors["muted"],
            borderwidth=0,
            padding=(18, 9),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", colors["accent"]), ("active", colors["border"])],
            foreground=[("selected", "#ffffff")],
        )
        style.configure("TLabelframe", background=colors["surface"], bordercolor=colors["border"], relief="solid", borderwidth=1)
        style.configure("TLabelframe.Label", background=colors["surface"], foreground=colors["muted"])
        style.configure(
            "QuestDetail.TLabelframe",
            background="#000000",
            bordercolor=colors["accent"],
            relief="solid",
            borderwidth=1,
        )
        style.configure(
            "QuestDetail.TLabelframe.Label",
            background="#000000",
            foreground=colors["accent"],
            font=("Segoe UI", 10, "bold"),
        )
        style.configure("TLabel", background=colors["bg"], foreground=colors["fg"])
        style.configure("Muted.TLabel", background=colors["bg"], foreground=colors["muted"])
        style.configure(
            "Section.TLabel",
            background=colors["surface"],
            foreground=colors["fg"],
            font=("Segoe UI", 14, "bold"),
        )
        style.configure("Title.TLabel", background=colors["bg"], foreground=colors["fg"], font=("Segoe UI", 18, "bold"))
        style.configure("Status.TLabel", background=colors["bg"], foreground=colors["accent"])
        style.configure(
            "Version.TLabel",
            background=colors["bg"],
            foreground=colors["accent"],
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "TButton",
            background=colors["surface"],
            foreground=colors["fg"],
            bordercolor=colors["border"],
            lightcolor=colors["surface"],
            darkcolor=colors["border"],
            padding=(12, 7),
        )
        style.map("TButton", background=[("active", colors["border"]), ("pressed", colors["border"])])
        style.configure("Accent.TButton", background=colors["accent"], foreground="#ffffff")
        style.map("Accent.TButton", background=[("active", colors["accent_active"])])
        style.configure(
            "Stepper.TButton",
            background=colors["surface"], foreground=colors["accent"],
            bordercolor=colors["border"], padding=(4, 0), font=("Segoe UI", 8, "bold"),
        )
        style.map("Stepper.TButton", background=[("active", colors["border"]), ("pressed", colors["border"])])
        style.configure(
            "TEntry",
            fieldbackground=colors["surface"],
            foreground=colors["fg"],
            insertcolor=colors["fg"],
            padding=(8, 6),
        )
        style.configure(
            "TSpinbox",
            fieldbackground="#000000" if dark else colors["surface"],
            foreground=colors["fg"],
            insertcolor=colors["fg"],
            arrowcolor=colors["fg"],
            padding=(8, 6),
        )
        style.map(
            "TSpinbox",
            fieldbackground=[("readonly", "#000000" if dark else colors["surface"])],
            foreground=[("readonly", colors["fg"])],
        )
        style.configure("TCombobox", fieldbackground=colors["surface"], foreground=colors["fg"])
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", colors["surface"]), ("active", colors["surface"])],
            foreground=[("readonly", colors["fg"]), ("active", colors["fg"])],
        )
        self.root.option_add("*TCombobox*Listbox*selectBackground", colors["accent"])
        self.root.option_add("*TCombobox*Listbox*selectForeground", "#ffffff")
        self.root.option_add("*TCombobox*Listbox*background", colors["surface"])
        self.root.option_add("*TCombobox*Listbox*foreground", colors["fg"])
        self.root.option_add("*Listbox*background", colors["surface"])
        self.root.option_add("*Listbox*foreground", colors["fg"])
        self.root.option_add("*Listbox*selectBackground", colors["accent"])
        self.root.option_add("*Listbox*selectForeground", "#ffffff")
        style.configure("TCheckbutton", background=colors["bg"], foreground=colors["fg"])
        style.configure("Treeview", background=colors["surface"], fieldbackground=colors["surface"], foreground=colors["fg"], rowheight=27)
        style.map("Treeview", background=[("selected", colors["accent"])], foreground=[("selected", "#ffffff")])
        style.configure(
            "Horizontal.TProgressbar",
            background=colors["accent"],
            troughcolor="#000000" if dark else colors["border"],
            bordercolor=colors["border"],
            lightcolor=colors["accent"],
            darkcolor=colors["accent_active"],
            thickness=12,
        )
        # Same dark, high-contrast scrollbar on every long-form workspace.
        style.configure(
            "Modern.Vertical.TScrollbar",
            background=colors["accent"], troughcolor="#000000" if dark else colors["bg"],
            bordercolor=colors["border"], arrowcolor=colors["fg"], lightcolor=colors["accent"],
            darkcolor=colors["accent_active"], width=15,
        )
        style.map(
            "Modern.Vertical.TScrollbar",
            background=[("active", colors["accent_active"]), ("pressed", colors["accent_active"])],
            arrowcolor=[("active", "#ffffff")],
        )
        self.root.configure(background=colors["bg"])
        if hasattr(self, "output"):
            self.output.configure(
                background=colors["console"], foreground=colors["fg"], insertbackground=colors["fg"]
            )
        if hasattr(self, "quest_detail"):
            self.quest_detail.configure(
                background="#000000",
                foreground="#f5f5f5",
                insertbackground="#f5f5f5",
                selectbackground=colors["accent"],
            )
        if hasattr(self, "assets_canvas"):
            self.assets_canvas.configure(background=colors["bg"])
        if hasattr(self, "training_canvas"):
            self.training_canvas.configure(background=colors["bg"])
        if hasattr(self, "training_cards"):
            # ttk frames do not inherit a Canvas colour.  Set the embedded
            # frame explicitly to remove the default white scroll surface.
            self.training_cards.configure(style="TrainingCards.TFrame")
        if hasattr(self, "cultivation_canvas"):
            self.cultivation_canvas.configure(background=colors["bg"])
        if hasattr(self, "cultivation_output"):
            self.cultivation_output.configure(
                # This focused queue is deliberately black in every theme;
                # disabled Text otherwise falls back to Tk's white field.
                background="#000000", foreground=colors["fg"],
                insertbackground=colors["fg"], selectbackground=colors["accent"],
                selectforeground="#ffffff",
            )

        # Listbox/Text widgets use Tk's classic rendering and ignore ttk
        # fieldbackground.  Configure every existing one explicitly so review
        # lists, farming queue and logs stay black in dark mode.
        widget_background = "#000000" if dark else colors["surface"]

        def restyle(widget: tk.Misc) -> None:
            if isinstance(widget, tk.Listbox):
                widget.configure(
                    background=widget_background,
                    foreground=colors["fg"],
                    selectbackground=colors["accent"],
                    selectforeground="#ffffff",
                    highlightbackground=colors["border"],
                    highlightcolor=colors["accent"],
                    activestyle="none",
                )
            elif isinstance(widget, tk.Text):
                widget.configure(
                    background=widget_background if dark else colors["console"],
                    foreground=colors["fg"],
                    insertbackground=colors["fg"],
                    selectbackground=colors["accent"],
                    selectforeground="#ffffff",
                    highlightbackground=colors["border"],
                    highlightcolor=colors["accent"],
                )
            for child in widget.winfo_children():
                restyle(child)

        restyle(self.root)

    def _browse(self, variable: StringVar) -> None:
        selected = (
            filedialog.askopenfilename()
            if variable
            in (
                self.recipe,
                self.scan_layout,
                self.profile,
                self.material_scan_layout,
                self.skill_training_layout,
                self.cultivation_goals,
            )
            else filedialog.askdirectory()
        )
        if selected:
            variable.set(selected)

    def _open_review_dir(self) -> None:
        review_dir = self.project_root / ".fgo-assistant" / "roster-review"
        review_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(review_dir))

    def _clean_generated_files(self) -> None:
        """Preview and remove only regenerated caches and developer artifacts."""
        manager = CleanupManager(self.project_root)
        report = manager.inspect()
        if not report.items:
            messagebox.showinfo("清理无用文件", "没有发现可安全清理的生成文件。")
            return
        protected = "已确认的从者、材料、技能、礼装资料和当前快照不会被删除。"
        if not messagebox.askyesno(
            "清理无用文件",
            f"{report.summary()}\n\n"
            "将删除历史打包文件、调试截图、测试缓存，以及可重新从 Mooncell 同步的图鉴。\n"
            f"{protected}\n\n是否立即清理？",
        ):
            return
        try:
            cleaned = manager.clean(report)
        except OSError as error:
            messagebox.showerror("清理失败", str(error))
            return
        detail = f"已清理 {cleaned.count} 项，释放约 {format_size(cleaned.size_bytes)}。"
        self.events.put(detail)
        messagebox.showinfo("清理完成", detail)

    def _discard_invalid_review(self) -> None:
        if not messagebox.askyesno("清除无效候选", "将删除所有尚未确认的候选头像；已确认的学习样本会保留。是否继续？"):
            return
        removed = self._review_store().discard_pending_images()
        self.review_items = []
        self.review_index = 0
        self.pending_text.set("待确认项目：0 张")
        self._show_current_review()
        self.events.put(f"已清除 {removed} 张无效候选图片；已确认的从者样本已保留。")

    def _review_store(self) -> RosterReviewStore:
        return RosterReviewStore(self.project_root / ".fgo-assistant" / "roster-review")

    def _material_review_store(self) -> MaterialReviewStore:
        return MaterialReviewStore(self.project_root / ".fgo-assistant" / "material-review")

    def _material_names(self) -> list[str]:
        catalog = Path(self.material_catalog_dir.get())
        try:
            names = json.loads((catalog / "catalog.json").read_text(encoding="utf-8"))["materials"]
            if names:
                return names
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return [path.stem for path in catalog.glob("*.png")]

    def _reload_material_review(self) -> None:
        self.material_review_items = self._material_review_store().pending()
        self.material_review_index = min(self.material_review_index, max(0, len(self.material_review_items) - 1))
        self._show_current_material_review()

    def _refresh_material_review_matches(self, *_args: object) -> None:
        if not hasattr(self, "material_review_match_list"):
            return
        query = self.material_review_search.get().strip().casefold()
        matches = [name for name in self._material_names() if not query or query in name.casefold()][:24]
        self.material_review_match_list.delete(0, END)
        for name in matches:
            self.material_review_match_list.insert(END, name)
        if matches:
            self.material_review_match_list.selection_set(0)
            self.material_review_selection.set(matches[0])

    def _select_material_review_match(self, _event: object) -> None:
        selected = self.material_review_match_list.curselection()
        if selected:
            self.material_review_selection.set(str(self.material_review_match_list.get(selected[0])))

    def _show_current_material_review(self) -> None:
        if not hasattr(self, "material_review_image"):
            return
        if not self.material_review_items:
            self.material_review_photo = None
            self.material_review_image.configure(image="", text="暂无待确认材料")
            self.material_review_info.set("材料图标或数量无法可靠读取时，会在这里确认。")
            self.material_review_search.set("")
            self.material_review_quantity.set("")
            return
        item = self.material_review_items[self.material_review_index]
        path = self.project_root / ".fgo-assistant" / "material-review" / item.icon_file
        try:
            with Image.open(path) as icon:
                icon.thumbnail((140, 140))
                self.material_review_photo = ImageTk.PhotoImage(icon.copy())
            self.material_review_image.configure(image=self.material_review_photo, text="")
        except OSError:
            self.material_review_image.configure(image="", text="图标文件缺失")
        candidate = item.candidate_material or "无可靠候选"
        amount = "无法读取" if item.quantity is None else str(item.quantity)
        self.material_review_info.set(f"{self.material_review_index + 1}/{len(self.material_review_items)} · 图标 {item.icon_confidence:.1%} · 候选：{candidate} · 数量：{amount}")
        self.material_review_search.set(candidate if item.candidate_material else "")
        self.material_review_selection.set(candidate if item.candidate_material else "")
        self.material_review_quantity.set("" if item.quantity is None else str(item.quantity))
        self._refresh_material_review_matches()

    def _next_material_review(self) -> None:
        if self.material_review_items:
            self.material_review_index = (self.material_review_index + 1) % len(self.material_review_items)
        self._show_current_material_review()

    def _confirm_material_review(self) -> None:
        if not self.material_review_items:
            return
        material = self.material_review_selection.get().strip()
        if material not in self._material_names():
            messagebox.showerror("无法确认", "请从材料搜索列表中选择一个 Mooncell 材料。")
            return
        try:
            quantity = int(self.material_review_quantity.get().replace(",", "").strip())
            if quantity < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("数量无效", "请输入 0 或更大的整数数量。")
            return
        item = self.material_review_items[self.material_review_index]
        try:
            self.material_review_items = self._material_review_store().confirm(
                item.fingerprint, material, quantity, allowed_materials=set(self._material_names())
            )
        except ValueError as error:
            messagebox.showerror("材料名称无效", str(error))
            return
        if self.material_snapshot is not None:
            self.material_snapshot = replace(
                self.material_snapshot,
                hits=tuple(
                    replace(hit, material=material, quantity=quantity, icon_confidence=1.0, quantity_confidence=1.0)
                    if hit.fingerprint == item.fingerprint else hit
                    for hit in self.material_snapshot.hits
                ),
            )
            self.material_snapshot.save(self.project_root / ".fgo-assistant" / "material-snapshot.json")
            self._render_material_inventory(self.material_snapshot)
        self.material_review_index = min(self.material_review_index, max(0, len(self.material_review_items) - 1))
        self._show_current_material_review()

    def _render_material_inventory(self, snapshot: MaterialSnapshot) -> None:
        if not hasattr(self, "material_inventory"):
            return
        for child in self.material_inventory.winfo_children():
            child.destroy()
        self.material_inventory_photos: list[ImageTk.PhotoImage] = []
        display_hits: dict[str, int | None] = snapshot.display_by_material()
        if not display_hits:
            ttk.Label(self.material_inventory, text="尚未识别到材料；请先同步 Mooncell 材料并扫描道具一览。", style="Muted.TLabel").pack(anchor="w")
            return
        for index, (name, amount) in enumerate(sorted(display_hits.items())):
            card = ttk.Frame(self.material_inventory, style="MaterialCard.TFrame", padding=(10, 8))
            card.grid(row=index // 4, column=index % 4, sticky="ew", padx=(0, 8), pady=(0, 8))
            self.material_inventory.columnconfigure(index % 4, weight=1)
            row = ttk.Frame(card, style="MaterialCard.TFrame")
            row.pack(fill=X)
            icon_path = Path(self.material_catalog_dir.get()) / f"{name}.png"
            try:
                with Image.open(icon_path) as icon:
                    icon.thumbnail((42, 42))
                    photo = ImageTk.PhotoImage(icon.copy())
                self.material_inventory_photos.append(photo)
                ttk.Label(row, image=photo, style="MaterialName.TLabel").pack(side=LEFT, padx=(0, 8))
            except OSError:
                pass
            text = ttk.Frame(row, style="MaterialCard.TFrame")
            text.pack(side=LEFT, fill=X, expand=True)
            ttk.Label(text, text=name, style="MaterialName.TLabel", wraplength=120).pack(anchor="w")
            ttk.Label(text, text="待确认" if amount is None else f"持有 {amount:,}", style="MaterialAmount.TLabel").pack(anchor="w", pady=(3, 0))

    def _skill_review_store(self) -> SkillTrainingReviewStore:
        return SkillTrainingReviewStore(self.project_root / ".fgo-assistant" / "skill-training-review")

    def _reload_skill_review(self) -> None:
        self.skill_review_items = self._skill_review_store().pending()
        self.skill_review_index = min(self.skill_review_index, max(0, len(self.skill_review_items) - 1))
        self._show_current_skill_review()
        self._reload_training_servants()
        self._refresh_training_data_status()

    def _refresh_skill_review_matches(self, *_args: object) -> None:
        if not hasattr(self, "skill_review_match_list"):
            return
        query = self.skill_review_search.get().strip().casefold()
        names = self._review_name_map()
        matches = [
            (servant_id, name) for servant_id, name in names.items()
            if not query or query in servant_id.casefold() or query in name.casefold()
        ][:24]
        self.skill_review_match_list.delete(0, END)
        for servant_id, name in matches:
            self.skill_review_match_list.insert(END, f"{servant_id}  ·  {name}")
        if matches:
            self.skill_review_match_list.selection_set(0)
            self.skill_review_selection.set(matches[0][0])

    def _select_skill_review_match(self, _event: object) -> None:
        selected = self.skill_review_match_list.curselection()
        if selected:
            row = str(self.skill_review_match_list.get(selected[0]))
            self.skill_review_selection.set(row.split("  ·", 1)[0].strip())

    def _show_current_skill_review(self) -> None:
        if not hasattr(self, "skill_review_image"):
            return
        if not self.skill_review_items:
            self.skill_review_photo = None
            self.skill_review_image.configure(image="", text="暂无待确认技能卡")
            self.skill_review_info.set("技能等级或从者匹配无法可靠读取时，会在这里确认。")
            self.skill_review_selection.set("")
            self.skill_review_search.set("")
            self.skill_review_levels.set("")
            self.skill_review_temporary.set(0)
            return
        item = self.skill_review_items[self.skill_review_index]
        path = self.project_root / ".fgo-assistant" / "skill-training-review" / item.image_file
        try:
            with Image.open(path) as card:
                card.thumbnail((230, 230))
                self.skill_review_photo = ImageTk.PhotoImage(card.copy())
            self.skill_review_image.configure(image=self.skill_review_photo, text="")
        except OSError:
            self.skill_review_photo = None
            self.skill_review_image.configure(image="", text="技能卡文件缺失")
        names = self._review_name_map()
        candidate = names.get(item.candidate_id or "", item.candidate_id or "无可靠候选")
        expected = "1/1/1" if item.kind == "skills" else "-/1/-/-/1"
        inferred = format_levels(item.levels) if item.levels is not None else "未读取"
        kind_label = "普通技能（3 格）" if item.kind == "skills" else "追加技能（5 格；- 为未开放）"
        self.skill_review_info.set(
            f"{self.skill_review_index + 1}/{len(self.skill_review_items)} · {kind_label} · "
            f"从者置信度 {item.identity_confidence:.1%} · 等级置信度 {item.levels_confidence:.1%}\n"
            f"候选：{candidate}；识别值：{inferred}。请确认从者与等级，格式示例：{expected}。"
        )
        self.skill_review_selection.set(item.candidate_id or "")
        self.skill_review_search.set(item.candidate_id or "")
        self.skill_review_levels.set(inferred if item.levels is not None else "")
        self.skill_review_temporary.set(0)
        self._refresh_skill_review_matches()

    def _next_skill_review(self) -> None:
        if self.skill_review_items:
            self.skill_review_index = (self.skill_review_index + 1) % len(self.skill_review_items)
        self._show_current_skill_review()

    def _confirm_skill_review(self) -> None:
        if not self.skill_review_items:
            return
        item = self.skill_review_items[self.skill_review_index]
        servant_id = self._resolve_review_id(self.skill_review_selection.get())
        if servant_id is None:
            messagebox.showerror("无法确认", "请从 Mooncell 从者搜索列表中选择对应从者。")
            return
        levels = parse_levels(self.skill_review_levels.get(), 3 if item.kind == "skills" else 5)
        if levels is None:
            example = "1/1/1" if item.kind == "skills" else "-/1/-/-/1"
            messagebox.showerror("等级格式无效", f"请填写 1–10，未开放追加技能填 -，例如 {example}。")
            return
        temporary = bool(self.skill_review_temporary.get())
        self.skill_review_items = self._skill_review_store().confirm(item, servant_id, levels, temporary)
        snapshot = self.skill_training_snapshots.get(item.kind)
        if snapshot is not None:
            self.skill_training_snapshots[item.kind] = replace(
                snapshot,
                hits=tuple(
                    replace(
                        hit, servant_id=servant_id, identity_confidence=1.0,
                        levels=levels, levels_confidence=1.0, temporary=temporary,
                    ) if hit.fingerprint == item.fingerprint else hit
                    for hit in snapshot.hits
                ),
            )
            self.skill_training_snapshots[item.kind].save(
                self.project_root / ".fgo-assistant" / f"{item.kind}-training-snapshot.json"
            )
            self._render_skill_training_inventory()
        self.skill_review_index = min(self.skill_review_index, max(0, len(self.skill_review_items) - 1))
        self._show_current_skill_review()

    def _render_skill_training_inventory(self) -> None:
        if not hasattr(self, "skill_training_inventory"):
            return
        for child in self.skill_training_inventory.winfo_children():
            child.destroy()
        self.skill_training_photos: list[ImageTk.PhotoImage] = []
        names = self._review_name_map()
        outstanding = [
            hit for snapshot in self.skill_training_snapshots.values()
            for hit in snapshot.outstanding
        ]
        if not outstanding:
            ttk.Label(
                self.skill_training_inventory,
                text="暂无已确认的待养成技能。扫描技能列表后，确认非满级、非临时从者的等级即可在此汇总。",
                style="Muted.TLabel",
            ).pack(anchor="w")
            return
        for index, hit in enumerate(outstanding):
            name = names.get(hit.servant_id or "", hit.servant_id or "待确认从者")
            card = ttk.Frame(self.skill_training_inventory, style="SkillCard.TFrame", padding=(10, 8))
            card.grid(row=index // 3, column=index % 3, sticky="ew", padx=(0, 8), pady=(0, 8))
            self.skill_training_inventory.columnconfigure(index % 3, weight=1)
            row = ttk.Frame(card, style="SkillCard.TFrame")
            row.pack(fill=X)
            icon_path = Path(self.catalog_dir.get()) / f"{hit.servant_id}.png"
            try:
                with Image.open(icon_path) as icon:
                    icon.thumbnail((46, 46))
                    photo = ImageTk.PhotoImage(icon.copy())
                self.skill_training_photos.append(photo)
                ttk.Label(row, image=photo, style="SkillName.TLabel").pack(side=LEFT, padx=(0, 8))
            except OSError:
                pass
            text = ttk.Frame(row, style="SkillCard.TFrame")
            text.pack(side=LEFT, fill=X, expand=True)
            label = "普通技能" if hit.kind == "skills" else "追加技能"
            ttk.Label(text, text=f"{name} · {label}", style="SkillName.TLabel", wraplength=210).pack(anchor="w")
            ttk.Label(text, text=format_levels(hit.levels or ()), style="SkillLevel.TLabel").pack(anchor="w", pady=(3, 0))

    def _detected_skill_goals(self, skip_servants: set[str]) -> tuple[CultivationGoal, ...]:
        """Turn confirmed, non-maxed scanner records into cultivation goals.

        A manually written goal retains priority.  Scanner data is only used
        for servants absent from that file, and every confirmed open skill is
        planned toward level 10.
        """
        names = self._review_name_map()
        grouped: dict[str, dict[str, tuple[int | None, ...]]] = {}
        for kind, snapshot in self.skill_training_snapshots.items():
            for hit in snapshot.outstanding:
                if hit.servant_id is None or hit.levels is None:
                    continue
                servant = names.get(hit.servant_id, hit.servant_id)
                if servant not in skip_servants:
                    grouped.setdefault(servant, {})[kind] = hit.levels
        goals: list[CultivationGoal] = []
        for servant, levels_by_kind in grouped.items():
            skills = tuple(LevelTarget(level or 10, 10) for level in levels_by_kind.get("skills", ()))
            append_skills = tuple(
                LevelTarget(level, 10)
                for level in levels_by_kind.get("append", ())
                if level is not None
            )
            if skills or append_skills:
                goals.append(CultivationGoal(servant=servant, servant_page=servant, skills=skills, append_skills=append_skills))
        return tuple(goals)

    def _review_name_map(self) -> dict[str, str]:
        return MooncellServantCatalogSync(Path(self.catalog_dir.get())).names()

    def _refresh_review_matches(self, *_args: object) -> None:
        if not hasattr(self, "review_match_list"):
            return
        query = self.review_search.get().strip().casefold()
        names = self._review_name_map()
        matches = [
            (servant_id, name)
            for servant_id, name in names.items()
            if not query or query in servant_id.casefold() or query in name.casefold()
        ][:24]
        self.review_match_list.delete(0, END)
        for servant_id, name in matches:
            self.review_match_list.insert(END, f"{servant_id}  ·  {name}")
        if matches:
            self.review_match_list.selection_set(0)
            self.review_selection.set(matches[0][0])

    def _select_review_match(self, _event: object) -> None:
        selected = self.review_match_list.curselection()
        if not selected:
            return
        row = str(self.review_match_list.get(selected[0]))
        self.review_selection.set(row.split("  ·", 1)[0].strip())

    def _reload_roster_review(self) -> None:
        self.review_items = self._review_store().pending()
        self.review_index = min(self.review_index, max(0, len(self.review_items) - 1))
        self._show_current_review()

    def _show_current_review(self) -> None:
        if not hasattr(self, "review_image"):
            return
        if not self.review_items:
            self.review_photo = None
            self.review_image.configure(image="", text="暂无待确认头像")
            self.review_info.set("没有待确认项目。同步参考图后执行自动扫描全部，低置信度项目会在此显示。")
            self.review_selection.set("")
            self.review_search.set("")
            self.review_level.set("")
            return
        item = self.review_items[self.review_index]
        path = self.project_root / ".fgo-assistant" / "roster-review" / item.image_file
        try:
            if not item.image_file:
                raise OSError
            with Image.open(path) as portrait:
                portrait.thumbnail((170, 170))
                self.review_photo = ImageTk.PhotoImage(portrait.copy())
            self.review_image.configure(image=self.review_photo, text="")
        except OSError:
            self.review_photo = None
            self.review_image.configure(image="", text="已识别从者；请确认右上角等级")
        names = self._review_name_map()
        candidate = (
            f"候选：{names.get(item.candidate_id, item.candidate_id)} (ID {item.candidate_id})"
            if item.candidate_id
            else "未给出可靠候选"
        )
        self.review_info.set(
            f"{self.review_index + 1}/{len(self.review_items)} · 头像 {item.confidence:.1%} · "
            f"等级 {'未识别' if item.current_level is None else f'{item.current_level}/{item.max_level}'} "
            f"({item.level_confidence:.1%}) · {candidate}。"
        )
        self.review_selection.set(item.candidate_id or "")
        self.review_search.set(item.candidate_id or "")
        self.review_level.set(
            f"{item.current_level}/{item.max_level}"
            if item.current_level is not None and item.max_level is not None
            else ""
        )
        self._refresh_review_matches()

    def _next_review(self) -> None:
        if self.review_items:
            self.review_index = (self.review_index + 1) % len(self.review_items)
        self._show_current_review()

    def _resolve_review_id(self, raw: str) -> str | None:
        value = raw.strip()
        if not value:
            return None
        names = self._review_name_map()
        if value in names:
            return value
        normalized = value.casefold()
        for servant_id, name in names.items():
            if normalized == name.casefold():
                return servant_id
        return None

    def _confirm_suggested_review(self) -> None:
        if not self.review_items:
            return
        item = self.review_items[self.review_index]
        if item.candidate_id is None:
            messagebox.showinfo("没有候选", "此头像没有可靠候选，请输入 Mooncell 从者 ID 或名称后确认。")
            return
        self._confirm_review(item.candidate_id)

    def _confirm_typed_review(self) -> None:
        servant_id = self._resolve_review_id(self.review_selection.get())
        if servant_id is None:
            messagebox.showerror("无法确认", "请输入已同步到本地的 Mooncell 从者 ID 或完整名称。")
            return
        self._confirm_review(servant_id)

    def _confirm_review(self, servant_id: str) -> None:
        if not self.review_items:
            return
        item = self.review_items[self.review_index]
        try:
            current, maximum = (int(value) for value in self.review_level.get().strip().split("/"))
        except ValueError:
            messagebox.showerror("等级无效", "请输入卡片右上角的完整等级，例如 100/100。")
            return
        store = self._review_store()
        try:
            store.confirm_progress(item.fingerprint, current, maximum)
        except ValueError as error:
            messagebox.showerror("等级无效", str(error))
            return
        self.review_items = store.confirm(item.fingerprint, servant_id)
        self.review_index = min(self.review_index, max(0, len(self.review_items) - 1))
        self.pending_text.set(f"待确认项目：{len(self.review_items)} 张")
        self._show_current_review()
        self._reload_training_servants()
        self._refresh_training_data_status()

    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload = self.ui_events.get_nowait()
            except queue.Empty:
                break
            if kind == "quest_results":
                parent, matches = payload  # type: ignore[misc]
                self._apply_quest_results(str(parent), list(matches))
            elif kind == "quest_catalog_results":
                parent, records = payload  # type: ignore[misc]
                self._apply_quest_catalog_results(str(parent), list(records))
            elif kind == "roster_review":
                self.review_items = list(payload)  # type: ignore[arg-type]
                self.review_index = 0
                self._show_current_review()
                self._refresh_training_data_status()
            elif kind == "material_review":
                self.material_review_items = list(payload)  # type: ignore[arg-type]
                self.material_review_index = 0
                self._show_current_material_review()
            elif kind == "material_snapshot":
                self.material_snapshot = payload  # type: ignore[assignment]
                self._render_material_inventory(self.material_snapshot)
            elif kind == "cultivation_plan":
                plan_text, issues = payload  # type: ignore[misc]
                self._set_cultivation_output(plan_text)
                self._save_training_workspace(plan_text)
                self.cultivation_review_issues = list(issues)
                self.cultivation_review_index = 0
                self._show_cultivation_review()
                task = self.cultivation_active_task
                if task is None:
                    self.cultivation_active_material.set("当前计划没有可立即刷取的单材料项目。")
                else:
                    self.cultivation_active_material.set(
                        f"下一项：{task.material}，缺 {task.deficit}；请只刷此材料，完成后重新扫描。"
                    )
            elif kind == "runtime_failure":
                self.runtime_error_active = True
                self.runtime_confirmation.set(str(payload))
                self.status_text.set("已停止 · 等待确认")
            elif kind == "skill_training_review":
                self.skill_review_items = list(payload)  # type: ignore[arg-type]
                self.skill_review_index = 0
                self._show_current_skill_review()
                self._refresh_training_data_status()
            elif kind == "skill_training_snapshot":
                snapshot = payload  # type: ignore[assignment]
                self.skill_training_snapshots[snapshot.kind] = snapshot
                self._render_skill_training_inventory()
                self._reload_training_servants()
                self._refresh_training_data_status()
        while True:
            try:
                message = self.events.get_nowait()
            except queue.Empty:
                break
            if message.startswith("__status__:"):
                self.status_text.set(message.removeprefix("__status__:"))
                continue
            if message.startswith("__serial__:"):
                self.serial.set(message.removeprefix("__serial__:"))
                continue
            if message.startswith("__adb_path__:"):
                self.adb_path.set(message.removeprefix("__adb_path__:"))
                continue
            if message.startswith("__device__:"):
                self.device_status.set(message.removeprefix("__device__:"))
                continue
            if message.startswith("__progress__:"):
                parts = message.removeprefix("__progress__:").split("|", 2)
                if len(parts) == 3:
                    self.progress_title.set(parts[0])
                    self.progress_value.set(float(parts[1]))
                    self.progress_detail.set(parts[2])
                continue
            if message.startswith("__pending__:"):
                self.pending_text.set(message.removeprefix("__pending__:"))
                continue
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as log_file:
                log_file.write(message + "\n")
            self.output.insert(END, f"{message}\n")
            self.output.see(END)
        self.root.after(150, self._drain_events)

    def _client(self) -> ADBClient:
        emulator = "leidian" if self.emulator.get() == "雷电" else "mumu"
        return ADBClient(
            self.adb_path.get() or None,
            self.serial.get() or None,
            emulator=emulator,
        )

    def _update_connect_label(self, *_args: object) -> None:
        self.connect_label.set(f"连接{self.emulator.get() or '模拟器'}")
        self.device_status.set("设备：待连接")

    def _connect_async(self) -> None:
        def work() -> None:
            try:
                client = self._client()
                serial = client.ensure_ready()
                self.events.put(f"__serial__:{serial}")
                self.events.put(f"__adb_path__:{client.adb_path}")
                self.events.put(f"__device__:已连接 · {serial}")
                self.events.put(f"已连接 {self.emulator.get()}：{serial}（{client.adb_path}）")
            except Exception as error:  # noqa: BLE001 - worker reports operational failures
                self.events.put(f"__device__:连接失败 · {error}")
                self.events.put(f"连接失败：{error}")

        self._launch_task(f"连接{self.emulator.get()}", work)

    def _connect(self) -> None:
        try:
            client = self._client()
            serial = client.ensure_ready()
            self.serial.set(serial)
            self.events.put(f"已连接：{serial}")
        except Exception as error:  # noqa: BLE001 - GUI boundary reports operational failures
            messagebox.showerror("连接失败", str(error))

    def _open_script_editor(self) -> None:
        from .script_editor import ScriptEditorWindow

        if hasattr(self, "service_host"):
            for child in tuple(self.service_host.winfo_children()):
                child.destroy()
            self.assets_tab.tkraise()
            ScriptEditorWindow(self.root, self.project_root, adb_path=self.adb_path.get(), serial=self.serial.get(), templates=self.template_dir.get(), task_gate=self.task_gate, container=self.service_host)
            return
        ScriptEditorWindow(
            self.root,
            self.project_root,
            adb_path=self.adb_path.get(),
            serial=self.serial.get(),
            templates=self.template_dir.get(),
            task_gate=self.task_gate,
        )

    def _open_asset_scanner(self) -> None:
        self._open_asset_scanner_stage()

    def _open_craft_essence_scanner(self) -> None:
        self._scroll_assets_to(self.service_host)
        self._open_asset_scanner_stage("craft_essences")

    def _sync_craft_essence_catalog(self) -> None:
        """Open the CE service in-place and run its Mooncell catalogue sync."""
        self._scroll_assets_to(self.service_host)
        self._open_asset_scanner_stage("craft_essences", sync_craft_essence_catalog=True)

    def _open_asset_scanner_stage(
        self,
        initial_stage: str | None = None,
        *,
        sync_craft_essence_catalog: bool = False,
    ) -> None:
        from .asset_scan_window import AccountAssetWindow

        def report(value: float, detail: str) -> None:
            label = "概念礼装扫描" if initial_stage == "craft_essences" else "账号资产扫描"
            self.events.put(f"__progress__:{label}|{value:.0f}|{detail}")

        if hasattr(self, "service_host"):
            for child in tuple(self.service_host.winfo_children()):
                child.destroy()
            self.assets_tab.tkraise()
            AccountAssetWindow(self.root, self.project_root, adb_path=self.adb_path.get(), serial=self.serial.get(), templates=self.template_dir.get(), task_gate=self.task_gate, progress_report=report, container=self.service_host, emulator="leidian" if self.emulator.get() != "MuMu" else "mumu", initial_stage=initial_stage, sync_craft_essence_catalog=sync_craft_essence_catalog)
            return
        AccountAssetWindow(
            self.root,
            self.project_root,
            adb_path=self.adb_path.get(),
            serial=self.serial.get(),
            templates=self.template_dir.get(),
            task_gate=self.task_gate,
            progress_report=report,
            emulator="leidian" if self.emulator.get() != "MuMu" else "mumu",
            initial_stage=initial_stage,
            sync_craft_essence_catalog=sync_craft_essence_catalog,
        )

    def _launch_task(self, name: str, work) -> None:
        if not self.task_gate.acquire(name):
            active = self.task_gate.active
            detail = f"请先停止或等待：{active}" if active else (
                "另一个“FGO自动脚本”窗口正在访问模拟器；请关闭旧窗口或等待其完成。"
            )
            messagebox.showinfo("任务正在运行", detail)
            return
        self.stop_event.clear()
        self.events.put(f"__status__:运行中 · {name}")
        if self.background_scan.get() and "扫描" in name:
            self.root.after_idle(self._enter_quiet_background)

        def guarded() -> None:
            try:
                work()
            finally:
                self.task_gate.release(name)
                self.events.put("__status__:就绪")

        threading.Thread(target=guarded, daemon=True).start()

    def _enter_quiet_background(self) -> None:
        """Minimise our window without bringing the emulator to the foreground.

        ADB's ``screencap``/``input`` protocol works while LDPlayer is
        minimised or covered.  The old flow left both windows visible, so
        every list swipe was distracting even though it never needed focus.
        """
        try:
            self.root.iconify()
            # If an emulator implementation has shown a top-level window,
            # minimise it too.  No click or activation is sent to that window;
            # screen capture and list input continue through ADB in the
            # background.  Failure on a non-Windows platform is harmless.
            if os.name == "nt":
                user32 = ctypes.windll.user32
                SW_MINIMIZE = 6
                # LDPlayer normally uses a title containing this label.  The
                # title lookup only minimises an already existing window; it
                # never activates or moves focus to the emulator.
                @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
                def minimise_ldplayer(hwnd, _lparam):
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length <= 0:
                        return True
                    title = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, title, len(title))
                    if any(token in title.value.lower() for token in ("雷电模拟器", "ldplayer", "dnplayer")):
                        user32.ShowWindow(hwnd, SW_MINIMIZE)
                    return True

                user32.EnumWindows(minimise_ldplayer, 0)
        except Exception:  # noqa: BLE001 - quiet mode must never block a scan
            pass

    def _runtime_evidence_dir(self) -> Path:
        path = self.project_root / ".fgo-assistant" / "runtime-review"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _open_log_file(self) -> None:
        """Open the persistent log without changing the live console."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.touch(exist_ok=True)
        os.startfile(str(self.log_path))

    def _clear_log_display(self) -> None:
        """Clear only the on-screen buffer; the on-disk diagnostic log stays intact."""
        self.output.delete("1.0", END)

    def _record_runtime_failure(self, error: Exception, client: ADBClient | None = None) -> None:
        """Stop all automation and preserve the scene for the user's decision."""
        self.stop_event.set()
        evidence = self._runtime_evidence_dir()
        screenshot_path = evidence / "last-failure.png"
        try:
            screen = (client or self._client()).screenshot()
            Image.fromarray(screen[:, :, ::-1]).save(screenshot_path)
        except Exception:  # noqa: BLE001 - the original automation failure is primary
            screenshot_path = None
        message = f"执行已停止：{error}。请检查模拟器画面、运行日志"
        if screenshot_path is not None:
            message += f"与截图 {screenshot_path.name} 后再确认。"
        self.ui_events.put(("runtime_failure", message))

    def _open_runtime_evidence(self) -> None:
        os.startfile(str(self._runtime_evidence_dir()))

    def _acknowledge_runtime_error(self) -> None:
        self.runtime_error_active = False
        self.stop_event.clear()
        self.runtime_confirmation.set("已确认。软件处于待机状态；不会自动继续或重试。")
        self.status_text.set("就绪")

    def _insert_quest_node(self, parent: str, node: QuestNode) -> str:
        # Keep the everyday farming categories visible on first launch.
        expanded = parent == "" or node.id == "repeatable"
        item = self.quest_view.insert(parent, "end", text=node.label, open=expanded)
        self.quest_nodes[item] = node
        for child in node.children:
            self._insert_quest_node(item, child)
        return item

    def _populate_quest_tree(self) -> None:
        self._insert_quest_node("", quest_tree())

    def _select_quest_node(self, _: object) -> None:
        selected = self.quest_view.selection()
        if not selected:
            return
        node = self.quest_nodes.get(selected[0])
        if isinstance(node, QuestNode):
            self.quest_query.set(node.mooncell_query or node.label)
            self._set_quest_detail(
                f"分类：{node.label}\n\n这还是关卡分类，不是具体关卡。点击“更新所选节点”后会加载具体关卡；再点击具体关卡即可查看详情。"
            )
            self.events.put(f"已选择：{node.label}。可设置次数并更新该节点以取得最新关卡。")
        elif isinstance(node, MooncellArticle):
            self.quest_query.set(node.title)
            self._set_quest_detail(self._format_quest_detail(node, self.quest_records.get(node.page_id)))
            self.events.put(f"已选择 Mooncell 关卡：{node.title}。")

    def _set_quest_detail(self, text: str) -> None:
        if not hasattr(self, "quest_detail"):
            return
        self.quest_detail.configure(state="normal")
        self.quest_detail.delete("1.0", END)
        self.quest_detail.insert("1.0", text)
        self.quest_detail.configure(state="disabled")

    @staticmethod
    def _format_quest_detail(article: MooncellArticle, record: QuestRecord | None) -> str:
        lines = [f"关卡：{article.title}", f"Mooncell：{article.url}"]
        if record is None:
            lines.extend(
                [
                    "\n状态：仅加载了关卡标题，尚未同步详细资料。",
                    "点击“更新所选节点”会同步国服开放状态与页面修订信息。",
                    "波次 / 敌人 / 血量 / 掉落 / 强制助战：待结构化录入。",
                ]
            )
        else:
            lines.extend(
                [
                    f"\n国服状态：{record.cn_status}",
                    f"国服开放：{record.cn_start or '未解析'} 至 {record.cn_end or '未解析'}",
                    f"日服状态：{record.jp_status}",
                    f"页面修订：{record.revised_at or '未知'}（#{record.revision_id}）",
                    f"审核状态：{record.review_status}",
                    f"来源页面：{record.release_source_url}",
                    f"\n摘要：{record.snippet or '无'}",
                    "\n波次 / 敌人 / 血量 / 掉落 / 剧情分支 / 强制编队：当前尚未从页面结构化提取，不能据此自动执行。",
                ]
            )
        return "\n".join(lines)

    def _apply_quest_results(self, parent: str, matches: list[MooncellArticle]) -> None:
        source = self.quest_nodes.get(parent)
        if not isinstance(source, QuestNode):
            return
        for child in self.quest_view.get_children(parent):
            if isinstance(self.quest_nodes.get(child), MooncellArticle):
                self.quest_view.delete(child)
                self.quest_nodes.pop(child, None)
        for article in matches:
            item = self.quest_view.insert(parent, "end", text=article.title)
            self.quest_nodes[item] = article
        self.quest_view.item(parent, open=True)
        self.events.put(f"已加载 {len(matches)} 个“{source.label}”的 Mooncell 关卡候选")

    def _apply_quest_catalog_results(self, parent: str, records: list[QuestRecord]) -> None:
        self.quest_records.update({record.page_id: record for record in records})
        self._apply_quest_results(
            parent,
            [MooncellArticle(record.title, record.page_id, record.snippet, record.url) for record in records],
        )
        self._set_quest_detail(f"已同步 {len(records)} 个具体关卡。点击具体关卡即可查看详情。")

    def _refresh_selected_quests_async(self) -> None:
        selected = self.quest_view.selection()
        if not selected:
            messagebox.showinfo("选择关卡", "请先在关卡导航中选择章节或分类。")
            return
        parent = selected[0]
        source = self.quest_nodes.get(parent)
        if isinstance(source, MooncellArticle):
            self.quest_query.set(source.title)
            return
        if not isinstance(source, QuestNode):
            return
        query = source.mooncell_query or source.label

        def work() -> None:
            try:
                result = QuestCatalogService(
                    self.project_root / ".fgo-assistant" / "quest-catalog"
                ).sync(query, limit=12)
                self.ui_events.put(("quest_catalog_results", (parent, result.records)))
            except Exception as error:  # noqa: BLE001 - worker reports network failures
                self.events.put(f"Mooncell 查询失败：{error}")

        self._launch_task("更新关卡", work)

    def _refresh_selected_quests(self) -> None:
        selected = self.quest_view.selection()
        if not selected:
            messagebox.showinfo("请选择节点", "请先在关卡思维导图中选择一个章节或分类。")
            return
        parent = selected[0]
        source = self.quest_nodes.get(parent)
        if isinstance(source, MooncellArticle):
            self.quest_query.set(source.title)
            return
        if not isinstance(source, QuestNode):
            return
        try:
            matches = MooncellClient().search(source.mooncell_query or source.label)
        except Exception as error:  # noqa: BLE001 - GUI boundary reports operational failures
            messagebox.showerror("Mooncell 查询失败", str(error))
            return
        for child in self.quest_view.get_children(parent):
            if isinstance(self.quest_nodes.get(child), MooncellArticle):
                self.quest_view.delete(child)
                self.quest_nodes.pop(child, None)
        for article in matches:
            item = self.quest_view.insert(parent, "end", text=article.title)
            self.quest_nodes[item] = article
        self.quest_view.item(parent, open=True)
        self.events.put(f"已加载 {len(matches)} 个《{source.label}》的 Mooncell 候选关卡。")

    def _validate(self) -> None:
        try:
            recipe = load_recipe(Path(self.recipe.get()))
            self.events.put(
                f"策略有效：{recipe.name}，{len(recipe.quest.waves)} 波，{len(recipe.turns)} 回合。"
            )
        except Exception as error:  # noqa: BLE001 - GUI boundary reports validation failures
            messagebox.showerror("策略无效", str(error))

    def _service(self) -> LiveAccountService:
        return LiveAccountService(
            self._client(),
            RosterScanner(
                Path(self.catalog_dir.get()), self.project_root / ".fgo-assistant" / "roster-review"
            ),
            ScanLayout.from_yaml(Path(self.scan_layout.get())),
            self.project_root / ".fgo-assistant",
        )

    def _sync_servant_catalog(self) -> None:
        catalog = MooncellServantCatalogSync(Path(self.catalog_dir.get()))

        def work() -> None:
            try:
                self.events.put("__progress__:Mooncell 从者参考|2|正在读取 Mooncell 从者图标目录")

                def report(index: int, total: int, name: str) -> None:
                    percent = 10 + 90 * index / max(total, 1)
                    self.events.put(
                        f"__progress__:Mooncell 从者参考|{percent:.0f}|正在同步 {index}/{total}：{name}"
                    )

                records = catalog.sync(progress=report)
                self.events.put(f"已同步 {len(records)} 个 Mooncell 从者头像参考。现在可执行“自动扫描全部”。")
                self.events.put(f"__progress__:Mooncell 从者参考|100|已准备 {len(records)} 个参考头像")
            except Exception as error:  # noqa: BLE001 - worker reports network errors
                self.events.put(f"__progress__:Mooncell 从者参考|0|同步失败：{error}")
                self.events.put(f"Mooncell 从者参考同步失败：{error}")

        self._launch_task("同步 Mooncell 从者参考", work)

    def _scan_all(self) -> None:
        self._scan()

    def _sync_material_catalog(self) -> None:
        catalog = MaterialCatalogSync(Path(self.material_catalog_dir.get()))

        def work() -> None:
            try:
                self.events.put("__progress__:Mooncell 材料知识库|2|正在读取材料分类")
                records = catalog.sync_all(
                    progress=lambda index, total, name: self.events.put(
                        f"__progress__:Mooncell 材料知识库|{(index / max(total, 1) * 100):.0f}|{index}/{total}：{name}"
                    )
                )
                self.events.put(f"__progress__:Mooncell 材料知识库|100|已同步 {len(records)} 个材料图标")
            except Exception as error:  # noqa: BLE001
                self.events.put(f"__progress__:Mooncell 材料知识库|0|同步失败：{error}")

        self._launch_task("同步 Mooncell 材料知识库", work)

    def _material_scanner(self) -> MaterialScanner:
        return MaterialScanner(
            Path(self.material_catalog_dir.get()),
            Path(self.digit_catalog_dir.get()),
            self.project_root / ".fgo-assistant" / "material-review",
        )

    def _scan(self, pages: int | None = None) -> None:
        pages = pages if pages is not None else self.SCAN_PAGE_SAFETY_CAP
        service = self._service()

        def work() -> None:
            try:
                FgoScanNavigator(
                    self._client(),
                    Path(self.template_dir.get()),
                    report=lambda message: self.events.put(
                        f"__progress__:account scan|5|{message}"
                    ),
                ).open("servants")
                self.events.put("__progress__:account scan|12|servant list confirmed; reading cards")
                self.events.put("__progress__:账号扫描|5|正在确认从者一览页面")
                self.events.put(f"开始扫描账号：{pages} 页。")
                def progress(page: int, total: int, found: int, pending: int) -> None:
                    percent = 5 + 90 * page / max(total, 1)
                    self.events.put(
                        f"__progress__:账号扫描|{percent:.0f}|第 {page} 页：已识别 {found} 名，待确认 {pending} 张；遇末页自动停止"
                    )

                self.snapshot, output = service.scan_and_save(
                    pages=pages, scroll=pages > 1, stop_event=self.stop_event, progress=progress
                )
                pending = self._review_store().queue_hits(self.snapshot.hits)
                self.ui_events.put(("roster_review", pending))
                self.events.put(f"__pending__:待确认项目：{len(pending)} 张")
                self.events.put(
                    f"扫描完成：已识别 {len(self.snapshot.identified_servants)} 名，待确认 {len(self.snapshot.unknown_fingerprints)} 张。"
                )
                self.events.put(f"快照：{output}")
                self.events.put(f"__progress__:账号扫描|100|完成：识别 {len(self.snapshot.identified_servants)} 名，{len(self.snapshot.unknown_fingerprints)} 张待确认")
            except Exception as error:  # noqa: BLE001 - worker must return all failures to UI
                self.events.put(f"__progress__:账号扫描|0|失败：{error}")
                self.events.put(f"账号扫描停止：{error}")

        self._launch_task("账号扫描", work)

    def _scan_materials(self, pages: int | None = None) -> None:
        pages = pages if pages is not None else self.SCAN_PAGE_SAFETY_CAP
        inventory_complete = bool(self.inventory_complete.get())
        material_catalog = Path(self.material_catalog_dir.get())
        layout = MaterialScanLayout.from_yaml(Path(self.material_scan_layout.get()))
        scanner = self._material_scanner()
        client = self._client()

        def work() -> None:
            try:
                self.events.put("__progress__:材料扫描|5|正在读取材料页面")
                self.events.put(f"开始扫描材料：{pages} 页。")
                FgoScanNavigator(
                    client,
                    Path(self.template_dir.get()),
                    report=lambda message: self.events.put(
                        f"__progress__:材料扫描|5|{message}"
                    ),
                ).open("materials")
                self.events.put("__progress__:材料扫描|12|已确认道具一览，开始读取材料")
                catalog_entries, missing_icons = MaterialCatalogSync.ready_catalog(material_catalog)
                if not catalog_entries or missing_icons:
                    issue = "尚未生成材料清单" if not catalog_entries else (
                        f"有 {len(missing_icons)} 个图标缺失"
                    )
                    raise RuntimeError(
                        f"Mooncell 材料知识库未准备完整（{issue}）。请重新点击“同步 Mooncell 材料”。"
                    )
                prepared = list(material_catalog.glob("*.png"))
                self.events.put(f"已准备 {len(prepared)} 个目标材料图标。")
                if pages > 1:
                    self.events.put(
                        f"材料全页扫描将读取 {pages} 页，并最多滑动 {pages - 1} 次；"
                        "点击“立即停止”可在下一页前停止。"
                    )
                self.material_snapshot, output = scanner.scan_and_save(
                    client,
                    layout,
                    self.project_root / ".fgo-assistant" / "material-snapshot.json",
                    pages=pages,
                    scroll=pages > 1,
                    inventory_confirmed_complete=inventory_complete,
                    stop_event=self.stop_event,
                    progress=lambda page, total, found, pending: self.events.put(
                        f"__progress__:材料扫描|{min(95, 5 + 90 * page / max(total, 1)):.0f}|"
                        f"第 {page} 页：读取 {found} 个道具，待确认 {pending} 个；遇末页自动停止"
                    ),
                )
                stock = self.material_snapshot.stock_by_material()
                pending = self._material_review_store().queue_hits(self.material_snapshot.hits)
                self.ui_events.put(("material_review", pending))
                self.ui_events.put(("material_snapshot", self.material_snapshot))
                unreadable = sum(1 for count in stock.values() if count is None)
                self.events.put(f"材料扫描完成：识别 {len(stock)} 种，数量待确认 {unreadable} 种。")
                self.events.put(f"__progress__:材料扫描|100|完成：识别 {len(stock)} 种材料")
                self.events.put(f"快照：{output}")
            except Exception as error:  # noqa: BLE001 - worker must return all failures to UI
                self.events.put(f"__progress__:材料扫描|0|失败：{error}")
                self.events.put(f"材料扫描停止：{error}")

        self._launch_task("材料扫描", work)

    def _skill_training_scanner(self) -> SkillTrainingScanner:
        return SkillTrainingScanner(
            Path(self.catalog_dir.get()),
            self.project_root / ".fgo-assistant" / "skill-training-review",
            Path(self.skill_digit_catalog_dir.get()),
        )

    def _scan_skill_training(self, kind: str, pages: int | None = None) -> None:
        if kind not in {"skills", "append"}:
            raise ValueError("未知技能扫描类型")
        selected_pages = pages if pages is not None else self.SCAN_PAGE_SAFETY_CAP
        layout = SkillTrainingLayout.from_yaml(Path(self.skill_training_layout.get()))
        scanner = self._skill_training_scanner()
        client = self._client()
        kind_label = "从者技能" if kind == "skills" else "追加技能"

        def work() -> None:
            try:
                self.events.put(f"__progress__:{kind_label}扫描|5|请保持在“{kind_label}强化”的从者卡片列表")
                FgoScanNavigator(
                    client,
                    Path(self.template_dir.get()),
                    report=lambda message: self.events.put(
                        f"__progress__:{kind_label}扫描|5|{message}"
                    ),
                ).open(kind)
                self.events.put(f"__progress__:{kind_label}扫描|12|已确认列表，开始读取卡片")
                snapshot = scanner.scan(
                    client, layout, kind, pages=selected_pages, scroll=selected_pages > 1,
                    stop_event=self.stop_event,
                    progress=lambda page, total, found, pending: self.events.put(
                        f"__progress__:{kind_label}扫描|{min(95, 5 + 90 * page / max(selected_pages, 1)):.0f}|"
                        f"第 {page} 页：读取 {found} 张，待确认 {pending} 张；遇末页自动停止"
                    ),
                )
                path = self.project_root / ".fgo-assistant" / f"{kind}-training-snapshot.json"
                snapshot.save(path)
                pending = self._skill_review_store().queue_hits(snapshot.hits)
                self.ui_events.put(("skill_training_snapshot", snapshot))
                self.ui_events.put(("skill_training_review", pending))
                self.events.put(
                    f"{kind_label}扫描完成：读取 {len(snapshot.hits)} 张；"
                    f"可进入养成计划 {len(snapshot.outstanding)} 名；待确认 {len(pending)} 张。"
                )
                self.events.put(f"快照：{path}")
                self.events.put(f"__progress__:{kind_label}扫描|100|完成，待养成 {len(snapshot.outstanding)} 名")
            except Exception as error:  # noqa: BLE001
                self.events.put(f"__progress__:{kind_label}扫描|0|失败：{error}")
                self.events.put(f"{kind_label}扫描停止：{error}")

        self._launch_task(f"{kind_label}扫描", work)

    def _plan_cultivation(self) -> None:
        goals_path = Path(self.cultivation_goals.get())
        snapshot = self.material_snapshot

        def work() -> None:
            try:
                self.events.put("__progress__:养成计划|20|正在读取目标与库存")
                selected_snapshot = snapshot
                cache = self.project_root / ".fgo-assistant" / "material-snapshot.json"
                if selected_snapshot is None and cache.exists():
                    selected_snapshot = MaterialSnapshot.load(cache)
                if selected_snapshot is None:
                    raise ValueError("请先扫描材料库存；未扫描的材料不会被擅自按 0 计算。")
                manual_goals = load_cultivation_goals(goals_path)
                detected_goals = self._detected_skill_goals({goal.servant for goal in manual_goals})
                all_goals = manual_goals + detected_goals
                plan = CultivationPlanner().build(
                    all_goals,
                    selected_snapshot.stock_by_material(),
                    inventory_confirmed_complete=selected_snapshot.inventory_confirmed_complete,
                )
                if detected_goals:
                    self.events.put(f"已将 {len(detected_goals)} 名已确认、未满级从者的技能等级加入本次养成计划（目标 10 级）。")
                self.events.put(plan.format())
                self.events.put("__progress__:养成计划|100|计划生成完成")
            except Exception as error:  # noqa: BLE001 - worker must return all failures to UI
                self.events.put(f"__progress__:养成计划|0|失败：{error}")
                self.events.put(f"养成计划未生成：{error}")

        self._launch_task("养成计划", work)

    def _analyze(self) -> None:
        service = self._service()
        query = self.quest_query.get()
        runs = self.run_count.get()
        snapshot = self.snapshot
        profile = Path(self.profile.get())
        recipe = Path(self.recipe.get())

        def work() -> None:
            try:
                analysis = service.analyze(
                    query,
                    runs,
                    snapshot=snapshot,
                    profile_path=profile if profile.exists() else None,
                    recipe_path=recipe if recipe.exists() else None,
                )
                self.events.put(analysis.summary)
                for match in analysis.mooncell_matches:
                    self.events.put(f"Mooncell：{match.title} — {match.url}")
            except Exception as error:  # noqa: BLE001 - worker must return all failures to UI
                self.events.put(f"实时分析停止：{error}")

        self._launch_task("实时分析", work)

    def _start(self) -> None:
        if self.runtime_error_active:
            messagebox.showinfo("等待确认", "请先在“运行异常”区域确认当前情况；软件不会自动继续执行。")
            return
        client = self._client()
        templates = Path(self.template_dir.get())
        dry_run = not bool(self.live_mode.get())
        recipe = load_recipe(Path(self.recipe.get()))
        runs = self.run_count.get()

        def work() -> None:
            try:
                self.events.put(f"__progress__:执行任务|5|已启动：{'真实点击' if not dry_run else '静态演练（不会点击游戏）'}")
                if dry_run:
                    self.events.put("提示：当前未勾选‘允许真实点击’，游戏画面不会发生任何变化。")
                runner = AutomationRunner(
                    client,
                    templates,
                    dry_run=dry_run,
                    stop_event=self.stop_event,
                    log=self.events.put,
                )
                runner.run(recipe, runs=runs)
                self.events.put("__progress__:执行任务|100|执行完成")
                self.events.put("执行完成。")
            except Exception as error:  # noqa: BLE001 - worker must return all failures to UI
                self.events.put(f"已停止：{error}")
                self._record_runtime_failure(error, client)

        self._launch_task("策略执行", work)


def launch(project_root: Path) -> None:
    root = Tk()
    AssistantApp(root, project_root)
    root.mainloop()
