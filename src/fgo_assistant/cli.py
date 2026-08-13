from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import cv2
import yaml

from .account_assets import (
    AccountAssetAnalyzer,
    AccountAssetProfile,
    AccountAssetScanner,
    AccountAssetsSnapshot,
)
from .account_scan import RosterScanner, ScanLayout
from .adb import ADBClient
from .cultivation import CultivationPlanner, load_cultivation_goals
from .decisions import StoryAdvisor, StoryOption
from .engine import AutomationRunner
from .gui import launch
from .live_service import LiveAccountService
from .material_scan import (
    MaterialCatalogSync,
    MaterialScanLayout,
    MaterialScanner,
    MaterialSnapshot,
)
from .mechanics import (
    BattleSnapshot,
    MechanicsEngine,
    MechanicsKnowledgeBase,
    PartyMember,
)
from .mechanics_observer import MechanicsObserver, ObservationProfile
from .mechanics_reference import PRIORITY_STATUS_REFERENCES, MechanicsReferenceSync
from .mooncell import MooncellClient
from .quest_catalog import QuestCatalogService
from .planner import TeamPlanner
from .recipe import load_recipe, load_roster
from .script_dsl import load_script
from .script_queue import QueueStore, ScriptQueueRunner, load_queue
from .script_service import ScriptLibrary
from .support_selector import (
    MooncellSupportCatalogSync,
    SupportLayout,
    SupportSearchLibrary,
    SupportSelector,
)
from .types import Quest
from .vision import Vision

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _client(args: argparse.Namespace) -> ADBClient:
    return ADBClient(args.adb, args.serial)


def _templates(args: argparse.Namespace) -> Path:
    return Path(args.templates or PROJECT_ROOT / "assets" / "templates")


def cmd_devices(args: argparse.Namespace) -> int:
    client = _client(args)
    devices = client.devices(client.adb_path)
    if devices:
        print("\n".join(devices))
    else:
        print("未发现 ADB 设备；尝试连接 MuMu…")
        print(client.connect_mumu())
    return 0


def cmd_screenshot(args: argparse.Namespace) -> int:
    output = _client(args).save_screenshot(Path(args.output))
    print(output)
    return 0


def cmd_capture_template(args: argparse.Namespace) -> int:
    client = _client(args)
    image = client.screenshot()
    crop = image[args.y : args.y + args.height, args.x : args.x + args.width]
    if crop.shape[0] != args.height or crop.shape[1] != args.width:
        raise ValueError("模板区域超出截图边界。")
    output = _templates(args) / f"{args.name}.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output), crop):
        raise RuntimeError(f"无法保存模板：{output}")
    print(output)
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    recipe = load_recipe(Path(args.recipe))
    candidates = TeamPlanner().rank(load_roster(Path(args.profile)), recipe.quest)
    if not candidates:
        print(
            "没有满足“全体宝具且起始 NP + 自充 ≥100”的三面候选。请更新角色池或手动编写换人/回收策略。"
        )
        return 2
    if bool(args.mechanics) != bool(args.battle):
        raise ValueError("--mechanics 与 --battle 必须同时提供。")
    analyzed: list[tuple[object, object | None]] = []
    if args.mechanics:
        knowledge = MechanicsKnowledgeBase.from_yaml(Path(args.mechanics))
        snapshot = BattleSnapshot.from_yaml(Path(args.battle))
        engine = MechanicsEngine(knowledge)
        for candidate in candidates:
            party = tuple(
                PartyMember(servant.id, position)
                for position, servant in enumerate(candidate.servants, 1)
            )
            report = engine.analyze(snapshot.with_party(party))
            if not report.blocked:
                analyzed.append((candidate, report))
    else:
        analyzed = [(candidate, None) for candidate in candidates]
    if not analyzed:
        print("伤害筛选虽通过，但所有候选均被当前机制硬阻断。")
        return 2
    for rank, (candidate, report) in enumerate(analyzed, 1):
        print(f"{rank}. {' / '.join(servant.name for servant in candidate.servants)}")
        print("   " + "； ".join(candidate.reasons))
        if report is not None:
            for warning in report.warnings:
                print(f"   机制警告：{warning}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    runner = AutomationRunner(_client(args), _templates(args), dry_run=not args.live, log=print)
    runner.run(load_recipe(Path(args.recipe)), runs=args.runs)
    return 0


def cmd_mooncell_search(args: argparse.Namespace) -> int:
    for article in MooncellClient().search(args.query):
        print(f"{article.title}\n  {article.url}\n  {article.snippet}")
    return 0


def cmd_quest_sync(args: argparse.Namespace) -> int:
    result = QuestCatalogService(Path(args.cache_directory)).sync(args.query, limit=args.limit)
    print(result.format(args.server))
    return 0


def cmd_scan_roster(args: argparse.Namespace) -> int:
    layout = ScanLayout.from_yaml(Path(args.layout))
    scanner = RosterScanner(Path(args.catalog), Path(args.review_dir))
    hits = scanner.capture_visible(_client(args), layout)
    for hit in hits:
        identity = hit.servant_id or "未知"
        print(
            f"r{hit.row + 1} c{hit.column + 1}: {identity} ({hit.confidence:.1%}) [{hit.fingerprint}]"
        )
    return 0


def _live_service(args: argparse.Namespace) -> LiveAccountService:
    return LiveAccountService(
        _client(args),
        RosterScanner(Path(args.catalog), Path(args.review_dir)),
        ScanLayout.from_yaml(Path(args.layout)),
        PROJECT_ROOT / ".fgo-assistant",
    )


def cmd_live_scan(args: argparse.Namespace) -> int:
    snapshot, path = _live_service(args).scan_and_save(pages=args.pages, scroll=args.pages > 1)
    print(
        f"已扫描 {snapshot.pages_scanned} 页；已识别 {len(snapshot.identified_servants)} 名；待确认 {len(snapshot.unknown_fingerprints)} 张。"
    )
    print(path)
    return 0


def cmd_live_analyze(args: argparse.Namespace) -> int:
    service = _live_service(args)
    snapshot_path = PROJECT_ROOT / ".fgo-assistant" / "account-snapshot.json"
    snapshot = None
    if snapshot_path.exists():
        raw = json.loads(snapshot_path.read_text(encoding="utf-8"))
        from .account_scan import RosterHit
        from .live_service import AccountSnapshot

        snapshot = AccountSnapshot(
            created_at=raw["created_at"],
            serial=raw["serial"],
            width=raw["width"],
            height=raw["height"],
            pages_scanned=raw["pages_scanned"],
            identified_servants=tuple(raw["identified_servants"]),
            unknown_fingerprints=tuple(raw["unknown_fingerprints"]),
            hits=tuple(RosterHit(**hit) for hit in raw["hits"]),
        )
    analysis = service.analyze(
        args.quest,
        args.runs,
        snapshot=snapshot,
        profile_path=Path(args.profile) if args.profile else None,
        recipe_path=Path(args.recipe) if args.recipe else None,
    )
    print(analysis.summary)
    for match in analysis.mooncell_matches:
        print(f"{match.title}\n  {match.url}")
    return 0


def _asset_scanner(args: argparse.Namespace) -> AccountAssetScanner:
    return AccountAssetScanner(
        _templates(args),
        Path(args.digits),
        PROJECT_ROOT,
        Path(args.review_dir),
    )


def cmd_scan_assets(args: argparse.Namespace) -> int:
    profile = AccountAssetProfile.from_yaml(Path(args.profile))
    scanner = _asset_scanner(args)
    snapshot, path = scanner.scan_and_save(
        _client(args),
        profile,
        args.stage,
        Path(args.output),
        pages=args.pages,
    )
    latest = snapshot.scans[-1]
    print(f"{latest.label}：扫描 {latest.pages_scanned} 页、取得 {len(latest.hits)} 条记录。")
    print(AccountAssetAnalyzer().analyze(snapshot).format())
    print(path)
    return 0


def cmd_analyze_assets(args: argparse.Namespace) -> int:
    report = AccountAssetAnalyzer().analyze(AccountAssetsSnapshot.load(Path(args.snapshot)))
    print(report.format())
    return 0 if report.ready_for_planning else 2


def cmd_scan_materials(args: argparse.Namespace) -> int:
    goals = load_cultivation_goals(Path(args.goals))
    requirement_reader = CultivationPlanner().requirement_reader
    material_names = [
        amount.name for goal in goals for amount in requirement_reader.requirements_for(goal)
    ]
    prepared = MaterialCatalogSync(Path(args.catalog)).ensure(material_names)
    print(f"已准备 {len(prepared)} 个目标材料图标。")
    scanner = MaterialScanner(Path(args.catalog), Path(args.digits), Path(args.review_dir))
    snapshot, path = scanner.scan_and_save(
        _client(args),
        MaterialScanLayout.from_yaml(Path(args.layout)),
        Path(args.output),
        pages=args.pages,
        scroll=args.pages > 1,
        inventory_confirmed_complete=args.confirm_complete,
    )
    known = snapshot.stock_by_material()
    unreadable = sum(1 for count in known.values() if count is None)
    print(
        f"已扫描 {snapshot.pages_scanned} 页；识别 {len(known)} 种材料；数量待确认 {unreadable} 种。"
    )
    print(path)
    return 0


def cmd_cultivation_plan(args: argparse.Namespace) -> int:
    snapshot = MaterialSnapshot.load(Path(args.snapshot))
    plan = CultivationPlanner().build(
        load_cultivation_goals(Path(args.goals)),
        snapshot.stock_by_material(),
        inventory_confirmed_complete=snapshot.inventory_confirmed_complete,
    )
    print(plan.format())
    return 0


def cmd_script_check(args: argparse.Namespace) -> int:
    script = load_script(Path(args.script))
    print(
        f"脚本有效：{script.name}；{len(script.instructions)} 条指令；"
        f"默认 {script.default_runs} 次；上限 {script.max_steps} 步 / {script.max_runtime_seconds:.0f} 秒。"
    )
    return 0


def _script_layout(path: str | None):
    from .layout import BattleLayout

    if not path:
        return BattleLayout()
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return BattleLayout.from_dict(raw.get("layout", raw))


def _script_mechanics(args: argparse.Namespace) -> dict[str, object]:
    values = (args.mechanics, args.battle, args.observations)
    if any(values) and not all(values):
        raise ValueError("adapt 需要同时提供 --mechanics、--battle 和 --observations。")
    if not all(values):
        return {}
    knowledge = MechanicsKnowledgeBase.from_yaml(Path(args.mechanics))
    return {
        "mechanics_engine": MechanicsEngine(knowledge),
        "mechanics_snapshot": BattleSnapshot.from_yaml(Path(args.battle)),
        "mechanics_observer": MechanicsObserver(
            Vision(_templates(args)), ObservationProfile.from_yaml(Path(args.observations))
        ),
    }


def _script_support(args: argparse.Namespace, client: ADBClient) -> dict[str, object]:
    searches = SupportSearchLibrary.from_yaml(Path(args.support_searches))
    selector = SupportSelector(
        client,
        _templates(args),
        SupportLayout.from_yaml(Path(args.support_layout)),
        Path(args.support_catalog),
        Path(args.support_digits),
        log=print,
    )
    return {"support_selector": selector, "support_searches": searches}


def cmd_script_run(args: argparse.Namespace) -> int:
    from .script_runner import ManualScriptRunner

    client = _client(args)
    runner = ManualScriptRunner(
        client,
        _templates(args),
        layout=_script_layout(args.layout),
        dry_run=not args.live,
        log=print,
        **_script_mechanics(args),
        **_script_support(args, client),
    )
    runner.run_script(load_script(Path(args.script)), runs=args.runs)
    return 0


def cmd_script_list(args: argparse.Namespace) -> int:
    for path in ScriptLibrary(Path(args.directory)).list():
        print(path)
    return 0


def cmd_queue_check(args: argparse.Namespace) -> int:
    plan = load_queue(Path(args.queue))
    print(f"队列有效：{plan.name}；批准哈希：{plan.plan_hash}")
    for task in plan.tasks:
        print(f"- {task.id}: {task.script_path.name} × {task.runs}")
    return 0


def cmd_queue_run(args: argparse.Namespace) -> int:
    plan = load_queue(Path(args.queue))
    store = QueueStore(Path(args.state))
    client = _client(args)
    try:
        runner = ScriptQueueRunner(
            client,
            _templates(args),
            store,
            layout=_script_layout(args.layout),
            dry_run=not args.live,
            log=print,
            **_script_mechanics(args),
            **_script_support(args, client),
        )
        runner.run(plan, approval=args.approve, confirm_anchor=args.confirm_anchor)
    finally:
        store.close()
    return 0


def cmd_support_check(args: argparse.Namespace) -> int:
    layout = SupportLayout.from_yaml(Path(args.support_layout))
    library = SupportSearchLibrary.from_yaml(Path(args.support_searches))
    print(
        f"助战搜索配置有效：{len(library.searches)} 条；"
        f"当前布局显示 {layout.visible_rows} 行。"
    )
    for search in library.searches.values():
        selected = []
        if search.servants:
            selected.append("从者=" + "/".join(search.servants))
        if search.craft_essences:
            selected.append("礼装=" + "/".join(search.craft_essences))
        if any(value is not None for value in search.skill_levels):
            selected.append(f"技能精确={search.skill_levels}")
        if any(value is not None for value in search.skill_minimum):
            selected.append(f"技能最低={search.skill_minimum}")
        if search.friends_only is not None:
            selected.append(f"好友={search.friends_only}")
        if search.mlb is not None:
            selected.append(f"满破={search.mlb}")
        print(f"- {search.id}: " + ("；".join(selected) if selected else search.mode))
    return 0


def cmd_support_sync(args: argparse.Namespace) -> int:
    sync = MooncellSupportCatalogSync(Path(args.support_catalog))
    outputs: list[Path] = []
    if args.servant:
        outputs.extend(sync.ensure("servant", args.servant))
    if args.craft_essence:
        outputs.extend(sync.ensure("craft_essence", args.craft_essence))
    if not outputs:
        raise ValueError("至少提供一个 --servant 或 --craft-essence。")
    for output in outputs:
        print(output)
    print("Mooncell 公开图片已保存为候选参考；真实运行前仍需用当前国服助战画面校准。")
    return 0


def cmd_support_select(args: argparse.Namespace) -> int:
    client = _client(args)
    library = SupportSearchLibrary.from_yaml(Path(args.support_searches))
    search = library.get(args.search)
    selector = SupportSelector(
        client,
        _templates(args),
        SupportLayout.from_yaml(Path(args.support_layout)),
        Path(args.support_catalog),
        Path(args.support_digits),
        log=print,
    )
    client.ensure_ready()
    if args.live:
        selector.select(search)
        return 0
    rows = selector.inspect_current(search)
    for row in rows:
        state = "命中" if row.matched else "不匹配：" + "、".join(row.reasons)
        print(f"第 {row.row + 1} 行：{state}；置信度 {row.confidence:.0%}")
    print("只读检查完成；未切换职阶、未刷新、未选择助战。")
    return 0


def cmd_branch_advice(args: argparse.Namespace) -> int:
    raw = yaml.safe_load(Path(args.branches).read_text(encoding="utf-8"))
    options = [
        StoryOption(
            id=item["id"],
            label=item["label"],
            quest=Quest.from_dict(item["quest"]),
            mooncell_page=item["mooncell_page"],
            notes=item.get("notes", ""),
        )
        for item in raw["options"]
    ]
    for recommendation in StoryAdvisor().recommend(options, load_roster(Path(args.profile))):
        print(
            f"{recommendation.option.label}\n  {recommendation.explanation}\n  Mooncell: https://fgo.wiki/w/{recommendation.option.mooncell_page.replace(' ', '_')}"
        )
    return 0


def cmd_mechanics_check(args: argparse.Namespace) -> int:
    knowledge = MechanicsKnowledgeBase.from_yaml(Path(args.knowledge))
    print(
        f"机制库有效：{len(knowledge.rules)} 条规则；"
        f"{len(knowledge.characters)} 名角色；{len(knowledge.equipment)} 件功能装备；"
        f"{len(knowledge.sources)} 个来源。"
    )
    issues = knowledge.source_issues(
        as_of=date.fromisoformat(args.as_of) if args.as_of else None,
        strategy_max_age_days=args.strategy_max_age_days,
        target_server=args.server,
    )
    if issues:
        print("来源时效警告：")
        for issue in issues:
            print(f"- {issue}")
    else:
        print("来源日期、服务器范围和策略复核时效均通过检查。")
    return 0


def cmd_mechanics_reference_sync(args: argparse.Namespace) -> int:
    mapping = PRIORITY_STATUS_REFERENCES
    if args.only:
        unknown = sorted(set(args.only) - set(mapping))
        if unknown:
            raise ValueError("未知参考项：" + "、".join(unknown))
        mapping = {key: mapping[key] for key in args.only}
    synced = MechanicsReferenceSync(MooncellClient(), Path(args.output)).sync(mapping)
    for item in synced:
        print(f"{item.template_id}: {item.status_name} -> {item.path}")
    print("这些图片仅为语义参考，不会自动作为实机模板启用。")
    return 0


def cmd_mechanics_analyze(args: argparse.Namespace) -> int:
    knowledge = MechanicsKnowledgeBase.from_yaml(Path(args.knowledge))
    snapshot = BattleSnapshot.from_yaml(Path(args.battle))
    report = MechanicsEngine(knowledge).analyze(snapshot)
    print(report.format())
    return 2 if report.blocked else 0


def cmd_mechanics_observe(args: argparse.Namespace) -> int:
    knowledge = MechanicsKnowledgeBase.from_yaml(Path(args.knowledge))
    snapshot = BattleSnapshot.from_yaml(Path(args.battle))
    observer = MechanicsObserver(
        Vision(_templates(args)), ObservationProfile.from_yaml(Path(args.observations))
    )
    observer.preflight()
    result = observer.observe(_client(args).screenshot(), snapshot)
    if result.signals:
        for signal in result.signals:
            print(f"观察：{signal.fact} += {signal.value}（{signal.score:.1%}）")
    else:
        print("当前画面没有命中已配置的机制信号。")
    report = MechanicsEngine(knowledge).analyze(result.snapshot)
    print(report.format())
    return 2 if report.blocked else 0


def cmd_gui(_: argparse.Namespace) -> int:
    launch(PROJECT_ROOT)
    return 0


def _add_device_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--adb", help="adb.exe 或 MuMu adb_server.exe 路径")
    parser.add_argument("--serial", help="ADB serial，例如 127.0.0.1:16384")


def _add_support_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--support-searches",
        default=str(PROJECT_ROOT / "profiles" / "support_search.example.yaml"),
        help="可选条件助战搜索 YAML",
    )
    parser.add_argument(
        "--support-layout",
        default=str(PROJECT_ROOT / "profiles" / "support_layout.example.yaml"),
        help="助战列表行与字段裁剪布局 YAML",
    )
    parser.add_argument(
        "--support-catalog",
        default=str(PROJECT_ROOT / ".fgo-assistant" / "support-catalog"),
        help="助战从者、礼装、好友和标记图像目录",
    )
    parser.add_argument(
        "--support-digits",
        default=str(PROJECT_ROOT / "assets" / "digit_catalog"),
        help="助战技能等级 0..9 数字模板目录",
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="fgo-assistant", description="FGO MuMu ADB assistant")
    sub = parser.add_subparsers(dest="command", required=True)

    devices = sub.add_parser("devices", help="列出或连接 MuMu 设备")
    _add_device_options(devices)
    devices.set_defaults(handler=cmd_devices)

    screenshot = sub.add_parser("screenshot", help="保存当前截图")
    _add_device_options(screenshot)
    screenshot.add_argument("--output", required=True)
    screenshot.set_defaults(handler=cmd_screenshot)

    capture = sub.add_parser("capture-template", help="从当前屏幕裁剪模板")
    _add_device_options(capture)
    capture.add_argument("--templates", help="模板目录")
    capture.add_argument("--name", required=True)
    capture.add_argument("--x", type=int, required=True)
    capture.add_argument("--y", type=int, required=True)
    capture.add_argument("--width", type=int, required=True)
    capture.add_argument("--height", type=int, required=True)
    capture.set_defaults(handler=cmd_capture_template)

    plan = sub.add_parser("plan", help="根据账号和关卡筛选三面宝具候选")
    plan.add_argument("--profile", required=True)
    plan.add_argument("--recipe", required=True)
    plan.add_argument("--mechanics", help="可选的机制知识库 YAML；必须同时提供 --battle")
    plan.add_argument("--battle", help="可选的当前战斗事实 YAML；必须同时提供 --mechanics")
    plan.set_defaults(handler=cmd_plan)

    run = sub.add_parser("run", help="执行策略；默认演练，不发送点击")
    _add_device_options(run)
    run.add_argument("--templates", help="模板目录")
    run.add_argument("--recipe", required=True)
    run.add_argument(
        "--runs",
        type=int,
        default=1,
        help="指定执行次数；多次执行需要 result_next 与 repeat_quest 模板",
    )
    run.add_argument("--live", action="store_true", help="确认发送 ADB 输入")
    run.set_defaults(handler=cmd_run)

    mooncell = sub.add_parser("mooncell-search", help="只读检索最新 Mooncell 关卡/从者页面")
    mooncell.add_argument("query")
    mooncell.set_defaults(handler=cmd_mooncell_search)

    quest_sync = sub.add_parser(
        "quest-sync", help="只读同步 Mooncell 关卡页、记录版本变更与国/日服开放状态"
    )
    quest_sync.add_argument("query", help="Mooncell 关卡或活动查询词")
    quest_sync.add_argument("--limit", type=int, default=12, help="同步页面数（最多 50）")
    quest_sync.add_argument(
        "--server", choices=("cn", "jp", "both"), default="both", help="输出目标服务器"
    )
    quest_sync.add_argument(
        "--cache-directory",
        default=str(PROJECT_ROOT / ".fgo-assistant" / "quest-catalog"),
        help="本地同步快照目录（默认已被 Git 忽略）",
    )
    quest_sync.set_defaults(handler=cmd_quest_sync)

    scan = sub.add_parser("scan-roster", help="扫描当前可见从者网格；未知卡会保存供人工确认")
    _add_device_options(scan)
    scan.add_argument("--layout", required=True, help="从者列表网格布局 YAML")
    scan.add_argument("--catalog", default=str(PROJECT_ROOT / "assets" / "servant_catalog"))
    scan.add_argument(
        "--review-dir", default=str(PROJECT_ROOT / ".fgo-assistant" / "roster-review")
    )
    scan.set_defaults(handler=cmd_scan_roster)

    live_scan = sub.add_parser("live-scan", help="扫描并缓存账号可见从者；多页扫描会自动滚动列表")
    _add_device_options(live_scan)
    live_scan.add_argument(
        "--layout", default=str(PROJECT_ROOT / "profiles" / "roster_scan.example.yaml")
    )
    live_scan.add_argument("--catalog", default=str(PROJECT_ROOT / "assets" / "servant_catalog"))
    live_scan.add_argument(
        "--review-dir", default=str(PROJECT_ROOT / ".fgo-assistant" / "roster-review")
    )
    live_scan.add_argument(
        "--pages", type=int, default=1, help="扫描页数；大于 1 时会在从者列表中向上滑动"
    )
    live_scan.set_defaults(handler=cmd_live_scan)

    live_analyze = sub.add_parser("live-analyze", help="用最新账号快照与 Mooncell 查询预检指定关卡")
    _add_device_options(live_analyze)
    live_analyze.add_argument(
        "--layout", default=str(PROJECT_ROOT / "profiles" / "roster_scan.example.yaml")
    )
    live_analyze.add_argument("--catalog", default=str(PROJECT_ROOT / "assets" / "servant_catalog"))
    live_analyze.add_argument(
        "--review-dir", default=str(PROJECT_ROOT / ".fgo-assistant" / "roster-review")
    )
    live_analyze.add_argument("--quest", required=True, help="要查询的 Mooncell 关卡/剧情节点")
    live_analyze.add_argument("--runs", type=int, default=1)
    live_analyze.add_argument("--profile", help="已校对练度的私有角色配置")
    live_analyze.add_argument(
        "--recipe", help="该关卡已核实的策略 YAML；与 --profile 一起提供时比较稳定队伍"
    )
    live_analyze.set_defaults(handler=cmd_live_analyze)

    asset_scan = sub.add_parser(
        "scan-assets", help="分阶段采集从者练度、概念礼装、御主礼装和手动保存队伍"
    )
    _add_device_options(asset_scan)
    asset_scan.add_argument("--templates", help="页面锚点模板目录")
    asset_scan.add_argument(
        "--profile",
        default=str(PROJECT_ROOT / "profiles" / "account_assets.example.yaml"),
        help="账号资产扫描布局 YAML",
    )
    asset_scan.add_argument("--stage", required=True, help="配置中的扫描阶段 id")
    asset_scan.add_argument("--pages", type=int, help="覆盖阶段默认扫描页数")
    asset_scan.add_argument("--digits", default=str(PROJECT_ROOT / "assets" / "digit_catalog"))
    asset_scan.add_argument(
        "--review-dir", default=str(PROJECT_ROOT / ".fgo-assistant" / "assets-review")
    )
    asset_scan.add_argument(
        "--output", default=str(PROJECT_ROOT / ".fgo-assistant" / "account-assets.json")
    )
    asset_scan.set_defaults(handler=cmd_scan_assets)

    asset_analyze = sub.add_parser("analyze-assets", help="分析账号资产快照的身份、练度和缺失字段")
    asset_analyze.add_argument(
        "--snapshot", default=str(PROJECT_ROOT / ".fgo-assistant" / "account-assets.json")
    )
    asset_analyze.set_defaults(handler=cmd_analyze_assets)

    materials = sub.add_parser("scan-materials", help="扫描道具一览中的材料图标和库存数量")
    _add_device_options(materials)
    materials.add_argument(
        "--layout", default=str(PROJECT_ROOT / "profiles" / "material_scan.example.yaml")
    )
    materials.add_argument("--goals", required=True, help="养成目标 YAML；用于自动准备目标材料图标")
    materials.add_argument(
        "--catalog", default=str(PROJECT_ROOT / ".fgo-assistant" / "material-catalog")
    )
    materials.add_argument("--digits", default=str(PROJECT_ROOT / "assets" / "digit_catalog"))
    materials.add_argument(
        "--review-dir", default=str(PROJECT_ROOT / ".fgo-assistant" / "material-review")
    )
    materials.add_argument(
        "--output", default=str(PROJECT_ROOT / ".fgo-assistant" / "material-snapshot.json")
    )
    materials.add_argument("--pages", type=int, default=1, help="大于 1 时会在道具一览中向上滑动")
    materials.add_argument(
        "--confirm-complete",
        action="store_true",
        help="确认这次覆盖了完整材料库存；仅此时未出现的材料才按 0 计算",
    )
    materials.set_defaults(handler=cmd_scan_materials)

    cultivation = sub.add_parser(
        "cultivation-plan", help="从养成目标、材料快照和 Mooncell 生成刷本计划"
    )
    cultivation.add_argument("--goals", required=True, help="自定义养成目标 YAML")
    cultivation.add_argument(
        "--snapshot",
        default=str(PROJECT_ROOT / ".fgo-assistant" / "material-snapshot.json"),
        help="由 scan-materials 生成的私有材料快照",
    )
    cultivation.set_defaults(handler=cmd_cultivation_plan)

    script_check = sub.add_parser("script-check", help="静态校验 FGA 风格手写脚本，不连接设备")
    script_check.add_argument("--script", required=True)
    script_check.set_defaults(handler=cmd_script_check)

    script_run = sub.add_parser("script-run", help="演练或执行 FGA 风格手写脚本")
    _add_device_options(script_run)
    script_run.add_argument("--templates", help="模板目录")
    script_run.add_argument("--script", required=True)
    script_run.add_argument("--layout", help="可选的归一化坐标 YAML")
    script_run.add_argument("--mechanics", help="adapt 使用的机制知识库 YAML")
    script_run.add_argument("--battle", help="adapt 使用的战斗事实 YAML")
    script_run.add_argument("--observations", help="adapt 使用的实机状态模板映射 YAML")
    script_run.add_argument("--runs", type=int, help="覆盖脚本 @runs；省略时使用脚本默认值")
    _add_support_options(script_run)
    script_run.add_argument(
        "--live", action="store_true", help="允许发送真实 ADB 输入；默认只做静态演练"
    )
    script_run.set_defaults(handler=cmd_script_run)

    script_list = sub.add_parser("script-list", help="列出本地手写脚本库")
    script_list.add_argument("--directory", default=str(PROJECT_ROOT / "scripts"))
    script_list.set_defaults(handler=cmd_script_list)

    queue_check = sub.add_parser("queue-check", help="校验跨脚本任务队列并生成真实执行批准哈希")
    queue_check.add_argument("--queue", required=True)
    queue_check.set_defaults(handler=cmd_queue_check)

    queue_run = sub.add_parser("queue-run", help="静态演练或断点续跑跨脚本任务队列")
    _add_device_options(queue_run)
    queue_run.add_argument("--templates", help="模板目录")
    queue_run.add_argument("--queue", required=True)
    queue_run.add_argument("--layout", help="可选的归一化坐标 YAML")
    queue_run.add_argument("--mechanics", help="adapt 使用的机制知识库 YAML")
    queue_run.add_argument("--battle", help="adapt 使用的战斗事实 YAML")
    queue_run.add_argument("--observations", help="adapt 使用的实机状态模板映射 YAML")
    _add_support_options(queue_run)
    queue_run.add_argument(
        "--state", default=str(PROJECT_ROOT / ".fgo-assistant" / "task-queue.sqlite3")
    )
    queue_run.add_argument("--approve", help="queue-check 输出的计划哈希；真实执行必须完全匹配")
    queue_run.add_argument(
        "--confirm-anchor", action="store_true", help="确认中断后已手动回到脚本起始页面"
    )
    queue_run.add_argument("--live", action="store_true", help="允许真实 ADB 输入；默认仅演练")
    queue_run.set_defaults(handler=cmd_queue_run)

    support_check = sub.add_parser(
        "support-check", help="静态校验可选条件助战搜索配置，不连接设备"
    )
    _add_support_options(support_check)
    support_check.set_defaults(handler=cmd_support_check)

    support_sync = sub.add_parser(
        "support-sync", help="从 Mooncell 只读下载从者或礼装候选参考图"
    )
    _add_support_options(support_sync)
    support_sync.add_argument("--servant", action="append", help="Mooncell 从者页面名；可重复")
    support_sync.add_argument(
        "--craft-essence", action="append", help="Mooncell 概念礼装页面名；可重复"
    )
    support_sync.set_defaults(handler=cmd_support_sync)

    support_select = sub.add_parser(
        "support-select", help="检查或执行一个已保存的助战搜索；默认只读扫描"
    )
    _add_device_options(support_select)
    support_select.add_argument("--templates", help="助战页面、刷新和职阶模板目录")
    _add_support_options(support_select)
    support_select.add_argument("--search", required=True, help="searches 中的搜索 id")
    support_select.add_argument(
        "--live", action="store_true", help="允许切换职阶、刷新并选择助战"
    )
    support_select.set_defaults(handler=cmd_support_select)

    branch = sub.add_parser("branch-advice", help="依据账号角色池比较已核实的剧情分支怪物配置")
    branch.add_argument("--profile", required=True)
    branch.add_argument("--branches", required=True)
    branch.set_defaults(handler=cmd_branch_advice)

    mechanics_check = sub.add_parser("mechanics-check", help="严格校验机制知识库及来源")
    mechanics_check.add_argument("--knowledge", required=True)
    mechanics_check.add_argument(
        "--server", choices=["jp", "cn", "na", "tw", "kr"], help="检查目标服务器"
    )
    mechanics_check.add_argument("--as-of", help="按 YYYY-MM-DD 检查来源时效")
    mechanics_check.add_argument(
        "--strategy-max-age-days",
        type=int,
        default=180,
        help="攻略超过多少天未复核时发出警告（默认 180）",
    )
    mechanics_check.set_defaults(handler=cmd_mechanics_check)

    mechanics_references = sub.add_parser(
        "mechanics-reference-sync", help="同步 Mooncell 状态图标到本地参考缓存"
    )
    mechanics_references.add_argument(
        "--output",
        default=str(PROJECT_ROOT / ".fgo-assistant" / "mechanics-reference"),
        help="参考缓存目录；不会写入实机模板目录",
    )
    mechanics_references.add_argument(
        "--only",
        action="append",
        choices=sorted(PRIORITY_STATUS_REFERENCES),
        help="只同步指定参考项；可重复提供",
    )
    mechanics_references.set_defaults(handler=cmd_mechanics_reference_sync)

    mechanics_analyze = sub.add_parser(
        "mechanics-analyze", help="结合角色机制和当前战斗事实生成阻断与应对建议"
    )
    mechanics_analyze.add_argument("--knowledge", required=True)
    mechanics_analyze.add_argument("--battle", required=True)
    mechanics_analyze.set_defaults(handler=cmd_mechanics_analyze)

    mechanics_observe = sub.add_parser(
        "mechanics-observe", help="只读识别当前战斗状态并运行机制推理，不发送点击"
    )
    _add_device_options(mechanics_observe)
    mechanics_observe.add_argument("--templates", help="机制状态模板目录")
    mechanics_observe.add_argument("--knowledge", required=True)
    mechanics_observe.add_argument("--battle", required=True)
    mechanics_observe.add_argument("--observations", required=True)
    mechanics_observe.set_defaults(handler=cmd_mechanics_observe)

    gui = sub.add_parser("gui", help="启动本地控制界面")
    gui.set_defaults(handler=cmd_gui)
    args = parser.parse_args()
    try:
        return int(args.handler(args))
    except (LookupError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
