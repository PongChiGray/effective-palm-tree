from __future__ import annotations

import argparse
from pathlib import Path

import cv2

from .adb import ADBClient
from .engine import AutomationRunner
from .gui import launch
from .planner import TeamPlanner
from .recipe import load_recipe, load_roster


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
        print("没有满足“全体宝具且起始 NP + 自充 ≥100”的三面候选。请更新角色池或手动编写换人/回收策略。")
        return 2
    for rank, candidate in enumerate(candidates, 1):
        print(f"{rank}. {' / '.join(servant.name for servant in candidate.servants)}")
        print("   " + "； ".join(candidate.reasons))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    runner = AutomationRunner(_client(args), _templates(args), dry_run=not args.live, log=print)
    runner.run(load_recipe(Path(args.recipe)))
    return 0


def cmd_gui(_: argparse.Namespace) -> int:
    launch(PROJECT_ROOT)
    return 0


def _add_device_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--adb", help="adb.exe 或 MuMu adb_server.exe 路径")
    parser.add_argument("--serial", help="ADB serial，例如 127.0.0.1:16384")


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
    plan.set_defaults(handler=cmd_plan)

    run = sub.add_parser("run", help="执行策略；默认演练，不发送点击")
    _add_device_options(run)
    run.add_argument("--templates", help="模板目录")
    run.add_argument("--recipe", required=True)
    run.add_argument("--live", action="store_true", help="确认发送 ADB 输入")
    run.set_defaults(handler=cmd_run)

    gui = sub.add_parser("gui", help="启动本地控制界面")
    gui.set_defaults(handler=cmd_gui)
    args = parser.parse_args()
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
