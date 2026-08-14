from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from tkinter import (
    BOTH,
    END,
    LEFT,
    Button,
    Entry,
    Frame,
    DoubleVar,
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

from .account_assets import (
    AccountAssetAnalyzer,
    AccountAssetProfile,
    AccountAssetScanner,
    AccountAssetsSnapshot,
)
from .adb import ADBClient
from .craft_essence_catalog import MooncellCraftEssenceCatalogSync
from .navigation import FgoScanNavigator
from .task_control import TaskGate
from PIL import Image, ImageTk


class AccountAssetWindow:
    def __init__(
        self,
        parent,
        project_root: Path,
        *,
        adb_path: str = "",
        serial: str = "",
        templates: str = "",
        task_gate: TaskGate | None = None,
        progress_report=None,
        container=None,
        emulator: str = "leidian",
        initial_stage: str | None = None,
        sync_craft_essence_catalog: bool = False,
    ) -> None:
        self.project_root = project_root
        self.task_gate = task_gate or TaskGate()
        self.progress_report = progress_report
        self.emulator = emulator
        self.embedded = container is not None
        self.window = container or Toplevel(parent)
        if not self.embedded:
            self.window.title("账号资产自动采集与分析")
            self.window.geometry("1080x720")
        # This service is embedded in the Scan workspace.  Keep its review
        # controls visually identical to the servant/material/skill review
        # cards instead of introducing a separate light panel.
        self.window.configure(background="#000000")
        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure("Asset.TFrame", background="#000000")
        style.configure(
            "Asset.TButton",
            padding=(12, 7),
            background="#111111",
            foreground="#f5f5f5",
            bordercolor="#2f2f2f",
        )
        style.map("Asset.TButton", background=[("active", "#2f2f2f"), ("pressed", "#2f2f2f")])
        style.configure("AssetPrimary.TButton", padding=(14, 8), background="#60a5fa", foreground="#ffffff")
        style.map("AssetPrimary.TButton", background=[("active", "#3b82f6")])
        style.configure(
            "AssetReviewImage.TLabel",
            background="#000000",
            foreground="#F5F5F5",
            padding=12,
            anchor="center",
        )
        style.configure(
            "AssetReview.TLabelframe",
            background="#111111",
            bordercolor="#2f2f2f",
            relief="solid",
            borderwidth=1,
        )
        style.configure(
            "AssetReview.TLabelframe.Label",
            background="#111111",
            foreground="#a3a3a3",
            font=("Segoe UI", 10, "bold"),
        )
        style.configure("AssetReview.TFrame", background="#111111")
        style.configure("AssetReview.TLabel", background="#111111", foreground="#f5f5f5")
        style.configure("AssetReviewMuted.TLabel", background="#111111", foreground="#a3a3a3")
        style.configure(
            "AssetReview.TEntry",
            fieldbackground="#000000",
            foreground="#f5f5f5",
            insertcolor="#f5f5f5",
            bordercolor="#2f2f2f",
        )
        style.configure(
            "Asset.Horizontal.TProgressbar",
            background="#60A5FA",
            troughcolor="#000000",
            bordercolor="#2F2F2F",
            lightcolor="#60A5FA",
            darkcolor="#3B82F6",
            thickness=12,
        )
        self.adb_path = StringVar(value=adb_path)
        self.serial = StringVar(value=serial)
        self.templates = StringVar(value=templates or str(project_root / "assets" / "templates"))
        self.profile_path = StringVar(
            value=str(project_root / "profiles" / "account_assets.example.yaml")
        )
        self.output_path = StringVar(
            value=str(project_root / ".fgo-assistant" / "account-assets.json")
        )
        self.initial_stage = initial_stage
        self.sync_craft_essence_catalog = sync_craft_essence_catalog
        self.stage_id = StringVar(value=initial_stage or "")
        self.pages = IntVar(value=0)
        # Every inventory reader uses the same full-sweep behavior: it
        # scrolls until the visible page repeats, then stops.  The page value
        # is only an upper safety cap, never a user-required manual step.
        self.ce_auto_scroll = IntVar(value=1)
        self.instructions = StringVar(value="")
        self.ce_progress = DoubleVar(value=0.0)
        self.ce_progress_text = StringVar(value="概念礼装采集尚未开始。")
        self.ce_completion = StringVar(value="完成后会在这里显示扫描页数、识别数量与待确认数量。")
        self.ce_review_id = StringVar(value="")
        self.ce_review_search = StringVar(value="")
        self.ce_review_level = StringVar(value="")
        self.ce_review_items: list[tuple[int, int, str, str | None, str | None]] = []
        self.ce_review_index = 0
        self.ce_review_photo: ImageTk.PhotoImage | None = None
        self.profile: AccountAssetProfile | None = None
        self._form()
        self._load_profile()
        if self.sync_craft_essence_catalog:
            # The container must finish construction before a background
            # sync can report progress into the shared Scan workspace.
            self.window.after_idle(self._sync_ce_catalog)

    def _row(self, parent: Frame, label: str, variable: StringVar, *, file: bool = False) -> None:
        row = Frame(parent)
        row.pack(fill=X, pady=4)
        Label(row, text=label, width=14, anchor="w").pack(side=LEFT)
        Entry(row, textvariable=variable).pack(side=LEFT, fill=X, expand=True)
        if file:
            Button(row, text="选择", command=lambda: self._browse(variable)).pack(
                side=LEFT, padx=(6, 0)
            )

    def _form(self) -> None:
        form = ttk.Frame(self.window, style="Asset.TFrame", padding=(22, 18))
        form.pack(fill=X)
        self._row(form, "ADB 路径", self.adb_path)
        self._row(form, "设备 serial", self.serial)
        self._row(form, "页面模板目录", self.templates)
        self._row(form, "扫描配置", self.profile_path, file=True)
        self._row(form, "私有快照", self.output_path, file=True)
        stage_row = Frame(form)
        stage_row.pack(fill=X, pady=4)
        Label(stage_row, text="扫描阶段", width=14, anchor="w").pack(side=LEFT)
        self.stage_box = ttk.Combobox(
            stage_row, textvariable=self.stage_id, state="readonly", width=28
        )
        self.stage_box.pack(side=LEFT)
        self.stage_box.bind("<<ComboboxSelected>>", self._show_instructions)
        Label(stage_row, text="覆盖页数（0=配置）").pack(side=LEFT, padx=(14, 4))
        Entry(stage_row, textvariable=self.pages, width=6).pack(side=LEFT)
        Button(stage_row, text="重新载入配置", command=self._load_profile).pack(
            side=LEFT, padx=(12, 0)
        )
        Label(
            form,
            textvariable=self.instructions,
            anchor="w",
            justify="left",
            wraplength=830,
            foreground="#555555",
        ).pack(fill=X, pady=(4, 8))
        buttons = Frame(form)
        buttons.pack(fill=X)
        Button(buttons, text="同步 Mooncell 礼装图鉴", command=self._sync_ce_catalog).pack(side=LEFT)
        Button(buttons, text="同步后扫描至末页", command=self._sync_then_scan_ce).pack(
            side=LEFT, padx=6
        )
        Button(buttons, text="扫描当前阶段", command=self._scan).pack(side=LEFT)
        Button(buttons, text="保存校准截图", command=self._capture_calibration).pack(
            side=LEFT, padx=6
        )
        Button(buttons, text="分析已有快照", command=self._analyze).pack(side=LEFT)
        Button(buttons, text="关闭", command=self.window.destroy).pack(side=LEFT)
        # The main Scan workspace owns the single shared progress bar.  This
        # embedded service reports into it instead of rendering a duplicate.
        self.output = Text(
            self.window,
            wrap="word",
            relief="flat",
            background="#050505",
            foreground="#f5f5f5",
            insertbackground="#f5f5f5",
            selectbackground="#60a5fa",
            selectforeground="#ffffff",
        )
        self.output.pack(fill=BOTH, expand=True, padx=22, pady=(0, 18))
        review = ttk.LabelFrame(
            self.window,
            text="概念礼装低置信度确认",
            padding=12,
            style="AssetReview.TLabelframe",
        )
        review.pack(fill=X, padx=22, pady=(0, 18))
        review.columnconfigure(1, weight=1)
        self.ce_review_image = ttk.Label(
            review, text="暂无待确认礼装", anchor="center", width=22, style="AssetReviewImage.TLabel"
        )
        self.ce_review_image.grid(row=0, column=0, rowspan=4, sticky="nsw", padx=(0, 16))
        details = ttk.Frame(review, style="AssetReview.TFrame")
        details.grid(row=0, column=1, sticky="nsew")
        details.columnconfigure(1, weight=1)
        self.ce_review_info = StringVar(
            value="扫描概念礼装后，无法可靠读取的身份或等级会在这里逐项等待确认。"
        )
        ttk.Label(
            details,
            textvariable=self.ce_review_info,
            anchor="w",
            justify="left",
            wraplength=720,
            style="AssetReviewMuted.TLabel",
        ).grid(row=0, column=0, columnspan=4, sticky="ew")
        ttk.Label(details, text="搜索礼装", width=11, anchor="w", style="AssetReview.TLabel").grid(
            row=1, column=0, sticky="w", pady=(10, 0)
        )
        ttk.Entry(details, textvariable=self.ce_review_search, style="AssetReview.TEntry").grid(
            row=1, column=1, sticky="ew", pady=(10, 0)
        )
        ttk.Label(details, text="等级", width=7, anchor="w", style="AssetReview.TLabel").grid(
            row=1, column=2, sticky="w", padx=(12, 0), pady=(10, 0)
        )
        ttk.Entry(details, textvariable=self.ce_review_level, width=12, style="AssetReview.TEntry").grid(
            row=1, column=3, sticky="w", pady=(10, 0)
        )
        self.ce_review_matches = __import__("tkinter").Listbox(
            details,
            height=5,
            exportselection=False,
            activestyle="none",
            background="#000000",
            foreground="#f5f5f5",
            selectbackground="#60a5fa",
            selectforeground="#ffffff",
            highlightbackground="#2f2f2f",
            highlightcolor="#60a5fa",
        )
        self.ce_review_matches.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(8, 0))
        self.ce_review_matches.bind("<<ListboxSelect>>", self._select_ce_review_match)
        self.ce_review_search.trace_add("write", self._refresh_ce_review_matches)
        actions = ttk.Frame(details, style="AssetReview.TFrame")
        actions.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        ttk.Button(actions, text="确认候选", style="Asset.TButton", command=self._confirm_suggested_ce_review).pack(
            side=LEFT
        )
        ttk.Button(actions, text="确认选择", style="AssetPrimary.TButton", command=self._confirm_selected_ce_review).pack(
            side=LEFT, padx=8
        )
        ttk.Button(actions, text="跳过", style="Asset.TButton", command=self._next_ce_review).pack(side=RIGHT)

    def _browse(self, variable: StringVar) -> None:
        selected = filedialog.askopenfilename()
        if selected:
            variable.set(selected)

    def _append(self, message: str) -> None:
        if not self.window.winfo_exists():
            return
        self.output.insert(END, message + "\n")
        self.output.see(END)

    def _post(self, message: str) -> None:
        self.window.after(0, self._append, message)

    def _set_ce_progress(self, value: float, text: str) -> None:
        def update() -> None:
            self.ce_progress.set(max(0.0, min(100.0, value)))
            self.ce_progress_text.set(text)

        self.window.after(0, update)
        if self.progress_report is not None:
            self.progress_report(value, text)

    def _load_profile(self) -> None:
        try:
            self.profile = AccountAssetProfile.from_yaml(Path(self.profile_path.get()))
            stage_ids = tuple(self.profile.stages)
            self.stage_box.configure(values=stage_ids)
            if self.stage_id.get() not in self.profile.stages:
                self.stage_id.set(stage_ids[0])
            self._show_instructions()
            self._append(f"已载入 {len(stage_ids)} 个资产扫描阶段。")
        except Exception as error:  # noqa: BLE001 - GUI boundary
            messagebox.showerror("配置无效", str(error), parent=self.window)

    def _show_instructions(self, _: object | None = None) -> None:
        if self.profile and self.stage_id.get() in self.profile.stages:
            stage = self.profile.stages[self.stage_id.get()]
            is_craft_essence = stage.id == "craft_essences"
            self.instructions.set(
                f"进入“{stage.label}”后再开始。{stage.instructions} "
                f"页面锚点：{stage.screen_template}。"
                + (
                    "将自动逐页扫描，检测到重复页面即视为末页并停止。"
                    if is_craft_essence
                    else ""
                )
            )

    def _scan(self) -> None:
        if not self.profile:
            messagebox.showinfo("尚未载入", "请先载入扫描配置。", parent=self.window)
            return
        stage_id = self.stage_id.get()
        page_count = self.pages.get()
        if page_count < 0:
            messagebox.showerror("页数无效", "覆盖页数不能小于 0。", parent=self.window)
            return
        if not self.task_gate.acquire("账号资产扫描"):
            messagebox.showinfo(
                "任务正在运行", f"请先停止或等待：{self.task_gate.active}", parent=self.window
            )
            return
        profile = self.profile
        adb_path = self.adb_path.get() or None
        serial = self.serial.get() or None
        templates = Path(self.templates.get())
        output = Path(self.output_path.get())
        if stage_id == "craft_essences":
            if not self._ce_catalog_names():
                self.task_gate.release("账号资产扫描")
                messagebox.showinfo(
                    "需要礼装图鉴",
                    "礼装图鉴尚未准备。请先点击“同步 Mooncell 礼装图鉴”，"
                    "同步完成后再扫描，这样低置信度礼装才能在下方选择并确认。",
                    parent=self.window,
                )
                return
            self.ce_progress.set(0.0)
            self.ce_progress_text.set("正在连接模拟器并确认概念礼装列表页面…")
            self.ce_completion.set("扫描中：页面重复或达到上限时会自动结束。")
            self._set_ce_progress(5.0, self.ce_progress_text.get())
        self._append(f"开始扫描阶段：{stage_id}。")

        def work() -> None:
            try:
                if stage_id == "craft_essences":
                    FgoScanNavigator(
                        ADBClient(adb_path, serial, emulator=self.emulator),
                        templates,
                        report=lambda message: self._set_ce_progress(5.0, message),
                    ).open("craft_essences")
                    self._set_ce_progress(12.0, "已确认概念礼装列表，开始读取卡片…")
                scanner = AccountAssetScanner(
                    templates,
                    self.project_root / "assets" / "digit_catalog",
                    self.project_root,
                    self.project_root / ".fgo-assistant" / "assets-review",
                )
                # The configured number is only a safety ceiling.  A craft
                # essence scan must behave like servant/material/skill scans:
                # carry on until the first repeated page proves the end.
                requested_pages = page_count or (200 if stage_id == "craft_essences" else None)
                snapshot, path = scanner.scan_and_save(
                    ADBClient(adb_path, serial, emulator=self.emulator),
                    profile,
                    stage_id,
                    output,
                    pages=requested_pages,
                    progress=(
                        lambda page, total, found: self._set_ce_progress(
                            page / max(total, 1) * 100,
                            f"正在扫描第 {page}/{total} 页 · 已采集 {found} 张完整礼装卡",
                        )
                        if stage_id == "craft_essences"
                        else None
                    ),
                )
                latest = snapshot.scans[-1]
                if latest.kind == "craft_essence":
                    self.ce_review_items = [
                        (
                            len(snapshot.scans) - 1,
                            index,
                            hit.fingerprints.get("identity", hit.cell_fingerprint),
                            hit.values.get("identity"),
                            hit.values.get("level"),
                        )
                        for index, hit in enumerate(latest.hits)
                        if (
                            hit.values.get("identity") is None
                            or hit.values.get("level") is None
                            or hit.confidences.get("identity", 0.0) < 0.96
                            or hit.confidences.get("level", 0.0) < 0.96
                        )
                    ]
                    self.ce_review_index = 0
                    self.window.after(0, self._show_ce_review)
                    confirmed = sum(
                        hit.values.get("identity") is not None and hit.values.get("level") is not None
                        and hit.confidences.get("identity", 0.0) >= 0.96
                        and hit.confidences.get("level", 0.0) >= 0.96
                        for hit in latest.hits
                    )
                    pending = len(self.ce_review_items)
                    self._set_ce_progress(100.0, "概念礼装采集完成。")
                    self.window.after(
                        0,
                        self.ce_completion.set,
                        f"结束：扫描 {latest.pages_scanned} 页，采集 {len(latest.hits)} 张完整礼装；"
                        f"自动确认 {confirmed} 张，待你确认 {pending} 张。"
                        + (" 请在下方逐项确认。" if pending else " 可开始查看/使用本次礼装资产。"),
                    )
                self._post(
                    f"扫描完成：{latest.label}，{latest.pages_scanned} 页，"
                    f"{len(latest.hits)} 条记录。\n{AccountAssetAnalyzer().analyze(snapshot).format()}\n"
                    f"快照：{path}"
                )
                if latest.kind != "craft_essence":
                    self._set_ce_progress(100.0, f"{latest.label} 扫描完成。")
            except Exception as error:  # noqa: BLE001 - worker boundary
                if stage_id == "craft_essences":
                    self._set_ce_progress(0.0, "概念礼装采集已停止。")
                    self.window.after(0, self.ce_completion.set, f"未完成：{error}")
                self._post(f"资产扫描停止：{error}")
                if stage_id != "craft_essences":
                    self._set_ce_progress(0.0, f"扫描失败：{error}")
            finally:
                self.task_gate.release("账号资产扫描")

        threading.Thread(target=work, daemon=True).start()

    def _sync_ce_catalog(self) -> None:
        if not self.task_gate.acquire("Mooncell 礼装图鉴同步"):
            messagebox.showinfo("任务正在运行", f"请先停止或等待：{self.task_gate.active}", parent=self.window)
            return
        catalog = self.project_root / "assets" / "craft_essence_catalog"
        self.ce_progress.set(0.0)
        self.ce_progress_text.set("正在同步 Mooncell 概念礼装图鉴…")
        self.ce_completion.set("同步完成后可进行图像比对。")
        self._set_ce_progress(2.0, self.ce_progress_text.get())
        self._append("开始同步 Mooncell 概念礼装图鉴；首次同步需要下载全部公开参考图。")
        def work() -> None:
            try:
                records = MooncellCraftEssenceCatalogSync(catalog).sync(
                    progress=lambda index, total, name: (
                        self._set_ce_progress(index / max(total, 1) * 100, f"正在同步图鉴 {index}/{total}：{name}"),
                        self._post(f"礼装图鉴 {index}/{total}：{name}") if index % 50 == 0 else None,
                    )
                )
                self._set_ce_progress(100.0, "Mooncell 概念礼装图鉴同步完成。")
                self.window.after(0, self.ce_completion.set, f"结束：已准备 {len(records)} 张本地参考图，可开始扫描概念礼装。")
                self._post(f"礼装图鉴同步完成：{len(records)} 张本地参考图。")
            except Exception as error:  # noqa: BLE001
                self._set_ce_progress(0.0, "Mooncell 概念礼装图鉴同步失败。")
                self.window.after(0, self.ce_completion.set, f"未完成：{error}")
                self._post(f"礼装图鉴同步失败：{error}")
            finally:
                self.task_gate.release("Mooncell 礼装图鉴同步")
        threading.Thread(target=work, daemon=True).start()

    def _sync_then_scan_ce(self) -> None:
        """Make the intended one-click CE workflow explicit in the Scan page."""
        self.stage_id.set("craft_essences")
        self._show_instructions()
        if self._ce_catalog_names():
            self._scan()
            return
        if not self.task_gate.acquire("Mooncell 礼装图鉴同步"):
            messagebox.showinfo("任务正在运行", f"请先停止或等待：{self.task_gate.active}", parent=self.window)
            return
        catalog = self.project_root / "assets" / "craft_essence_catalog"
        self._set_ce_progress(2.0, "正在同步 Mooncell 概念礼装图鉴…")
        self.ce_completion.set("同步完成后将自动开始概念礼装全页扫描。")
        self._append("开始同步 Mooncell 概念礼装图鉴；完成后自动扫描至末页。")

        def work() -> None:
            try:
                records = MooncellCraftEssenceCatalogSync(catalog).sync(
                    progress=lambda index, total, name: self._set_ce_progress(
                        index / max(total, 1) * 100, f"正在同步图鉴 {index}/{total}：{name}"
                    )
                )
                self._post(f"礼装图鉴同步完成：{len(records)} 张本地参考图。")
                self.window.after(0, self._scan)
            except Exception as error:  # noqa: BLE001
                self._set_ce_progress(0.0, "Mooncell 概念礼装图鉴同步失败。")
                self._post(f"礼装图鉴同步失败：{error}")
            finally:
                self.task_gate.release("Mooncell 礼装图鉴同步")

        threading.Thread(target=work, daemon=True).start()

    def _show_ce_review(self) -> None:
        if not self.ce_review_items:
            self.ce_review_info.set("没有待确认的概念礼装。")
            self.ce_review_image.configure(image="", text="暂无待确认礼装")
            return
        _, _, fingerprint, identity, level = self.ce_review_items[self.ce_review_index]
        catalog_ready = bool(self._ce_catalog_names())
        suffix = "" if catalog_ready else " · 礼装图鉴未同步，无法确认候选"
        self.ce_review_info.set(
            f"{self.ce_review_index + 1}/{len(self.ce_review_items)} · 指纹 {fingerprint} · "
            f"身份：{identity or '待确认'} · 等级：{level or '待确认'}{suffix}"
        )
        self.ce_review_id.set(str(identity or ""))
        self.ce_review_level.set(str(level or ""))
        path = self.project_root / ".fgo-assistant" / "assets-review" / "craft_essences" / "identity" / f"{fingerprint}.png"
        try:
            with Image.open(path) as image:
                image.thumbnail((130, 130))
                self.ce_review_photo = ImageTk.PhotoImage(image.copy())
            self.ce_review_image.configure(image=self.ce_review_photo, text="")
        except OSError:
            self.ce_review_image.configure(image="", text="身份裁切未保存")
        self.ce_review_search.set(str(identity or ""))
        self._refresh_ce_review_matches()

    def _ce_catalog_names(self) -> list[str]:
        path = self.project_root / "assets" / "craft_essence_catalog" / "catalog.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return [str(item) for item in raw.get("craft_essences", [])]
        except (OSError, TypeError, ValueError):
            return []

    def _refresh_ce_review_matches(self, *_args: object) -> None:
        if not hasattr(self, "ce_review_matches"):
            return
        query = self.ce_review_search.get().strip().casefold()
        names = [name for name in self._ce_catalog_names() if not query or query in name.casefold()][:40]
        self.ce_review_matches.delete(0, END)
        for name in names:
            self.ce_review_matches.insert(END, name)

    def _confirm_suggested_ce_review(self) -> None:
        """Accept the scanner's best candidate while retaining a manual level."""
        if not self.ce_review_items:
            return
        _, _, _, suggestion, _ = self.ce_review_items[self.ce_review_index]
        if not suggestion:
            messagebox.showinfo("没有候选", "本项没有达到最低阈值的礼装候选，请从下方列表选择。", parent=self.window)
            return
        self.ce_review_id.set(suggestion)
        self._confirm_ce_review()

    def _confirm_selected_ce_review(self) -> None:
        """Require an explicit catalogue-list selection before confirming."""
        if not self._ce_catalog_names():
            messagebox.showinfo(
                "需要礼装图鉴",
                "请先点击“同步 Mooncell 礼装图鉴”。同步完成后，候选列表会出现在这里。",
                parent=self.window,
            )
            return
        selected = self.ce_review_matches.curselection()
        if not selected:
            messagebox.showinfo("请选择礼装", "请先在候选列表中点击正确的 Mooncell 礼装名称。", parent=self.window)
            return
        self.ce_review_id.set(str(self.ce_review_matches.get(selected[0])))
        self._confirm_ce_review()

    def _select_ce_review_match(self, _event=None) -> None:
        selected = self.ce_review_matches.curselection()
        if selected:
            self.ce_review_id.set(str(self.ce_review_matches.get(selected[0])))

    def _next_ce_review(self) -> None:
        if self.ce_review_items:
            self.ce_review_index = (self.ce_review_index + 1) % len(self.ce_review_items)
        self._show_ce_review()

    def _confirm_ce_review(self) -> None:
        if not self.ce_review_items:
            return
        name = self.ce_review_id.get().strip()
        try:
            current, maximum = (int(value) for value in self.ce_review_level.get().strip().split("/"))
            if not name or current < 1 or maximum < current or maximum > 100:
                raise ValueError
        except ValueError:
            messagebox.showerror("确认无效", "请填写 Mooncell 礼装名称与完整等级，例如 65/80。", parent=self.window)
            return
        try:
            known_names = self._ce_catalog_names()
            if not known_names:
                raise ValueError("Please synchronize the Mooncell CE catalogue first.")
            if name not in known_names:
                raise ValueError("Choose a CE name from the Mooncell catalogue candidates.")
            snapshot = AccountAssetsSnapshot.load(Path(self.output_path.get()))
            scan_index, hit_index, fingerprint, _, _ = self.ce_review_items[self.ce_review_index]
            scans = list(snapshot.scans)
            stage = scans[scan_index]
            hits = list(stage.hits)
            hit = hits[hit_index]
            values, confidences = dict(hit.values), dict(hit.confidences)
            values.update({"identity": name, "level": f"{current}/{maximum}"})
            confidences.update({"identity": 1.0, "level": 1.0})
            from dataclasses import replace
            hits[hit_index] = replace(hit, values=values, confidences=confidences)
            scans[scan_index] = replace(stage, hits=tuple(hits))
            replace(snapshot, scans=tuple(scans)).save(Path(self.output_path.get()))
            self._learn_confirmed_ce_sample(name, fingerprint)
            self._append(f"已确认礼装：{name}，等级 {current}/{maximum}。")
            self.ce_review_items.pop(self.ce_review_index)
            self.ce_review_index = min(self.ce_review_index, max(0, len(self.ce_review_items) - 1))
            self._show_ce_review()
        except Exception as error:  # noqa: BLE001
            messagebox.showerror("写入失败", str(error), parent=self.window)

    def _learn_confirmed_ce_sample(self, name: str, fingerprint: str) -> None:
        """Persist a manually confirmed card crop as a local matching reference."""
        stage_dir = self.project_root / ".fgo-assistant" / "assets-review" / "craft_essences"
        source = stage_dir / "identity" / f"{fingerprint}.png"
        if not source.exists():
            return
        sample_key = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
        relative = Path("confirmed") / sample_key / f"{fingerprint}.png"
        target = stage_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        manifest_path = stage_dir / "confirmed.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            manifest = {"schema_version": 1, "samples": []}
        samples = [item for item in manifest.get("samples", []) if isinstance(item, dict)]
        entry = {"name": name, "sample": str(relative).replace("\\", "/")}
        if entry not in samples:
            samples.append(entry)
        manifest["schema_version"] = 1
        manifest["samples"] = samples
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    def _capture_calibration(self) -> None:
        stage_id = self.stage_id.get() or "unknown-stage"
        if not self.task_gate.acquire("账号资产校准截图"):
            messagebox.showinfo(
                "任务正在运行", f"请先停止或等待：{self.task_gate.active}", parent=self.window
            )
            return
        adb_path = self.adb_path.get() or None
        serial = self.serial.get() or None
        timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        output = self.project_root / "captures" / "account-assets" / f"{stage_id}-{timestamp}.png"

        def work() -> None:
            try:
                path = ADBClient(adb_path, serial, emulator=self.emulator).save_screenshot(output)
                self._post(f"已保存校准截图：{path}")
            except Exception as error:  # noqa: BLE001 - worker boundary
                self._post(f"校准截图失败：{error}")
            finally:
                self.task_gate.release("账号资产校准截图")

        threading.Thread(target=work, daemon=True).start()

    def _analyze(self) -> None:
        try:
            snapshot = AccountAssetsSnapshot.load(Path(self.output_path.get()))
            self._append(AccountAssetAnalyzer().analyze(snapshot).format())
        except Exception as error:  # noqa: BLE001 - GUI boundary
            messagebox.showerror("分析失败", str(error), parent=self.window)
