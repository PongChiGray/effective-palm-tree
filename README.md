# FGO MuMu Assistant

面向 **MuMu 模拟器 + 命运-冠位指定** 的本地自动化辅助工具。它通过 ADB 截屏与输入、OpenCV 模板匹配和可审阅的关卡策略执行任务；不会修改游戏客户端、内存或网络数据。

> 自动化可能违反游戏服务条款或触发风控。请只对自己有权操作的账号使用，并自行承担风险。软件默认在识别置信度不足时停止，而不是盲目点击。

## 已实现的能力

- 自动发现或连接 MuMu ADB（MuMu 12 默认从 `127.0.0.1:16384` 开始；旧版常用 `7555`）。
- 截屏、点击、拖动及分辨率归一化坐标。
- OpenCV 多尺度模板匹配、页面状态识别和命令卡颜色识别。
- 可配置的进图、剧情跳过、助战选择、技能、御主技能、换人、宝具与三色卡链执行器。
- 依据敌方波次、从者攻击力、宝具倍率、技能增益、职阶克制、NP 自充与礼装初始 NP 的配队候选排序。
- Tk 图形界面、CLI、截图/模板采集工具、执行日志以及纯逻辑单元测试。

“任意关卡”不是把某个攻略视频的点击顺序照抄：活动倍率、敌方血量、断 Break、职阶、随机卡面、宝具等级、技能等级、概念礼装及你的角色池都会改变解法。因此本项目将通用操作自动化，且要求每一类关卡以 YAML 声明敌方与策略；规划器会拒绝伤害或 NP 不足的队伍，而不是假装它能稳定通关。

## 安装

需要 Windows、Python 3.11+ 和已开启 ADB 调试的 MuMu。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .[dev]
```

MuMu 12 可在右上角菜单的“问题诊断”查看实际 ADB 端口。启动模拟器与游戏后运行：

```powershell
fgo-assistant gui
# 或
fgo-assistant devices
fgo-assistant run --profile profiles/roster.example.json --recipe strategies/example_farm.yaml
```

首次运行前请用截图工具采集模板：

```powershell
fgo-assistant screenshot --output captures/current.png
fgo-assistant capture-template --name battle_command --x 1090 --y 590 --width 150 --height 100
```

模板保存在 `assets/templates/`；示例策略引用的模板名称应与此处文件名一致。建议分别采集 `battle_command`、`support_list`、`quest_start`、`story_skip`、`story_skip_confirm`、`result_next`、`repeat_quest` 等稳定 UI 局部，并在 MuMu 的固定分辨率下使用。

## 使用流程

1. 在 `profiles/roster.example.json` 复制一份为私有账号配置，填写持有从者、宝具等级、等级、技能与礼装初始 NP。
2. 在 `strategies/example_farm.yaml` 填写关卡敌方职业和每波 HP。先执行 `fgo-assistant plan`，确认候选队伍与伤害余量。
3. 依据自身角色和关卡，复制示例策略，明确每回合技能、目标、宝具与卡牌优先级。
4. 在模拟器中手动进入关卡附近页面，先用 `--dry-run` 验证识别；确认无误再自动执行。

项目不会采集或上传账号、令牌、屏幕截图或角色数据。`captures/`、`.fgo-assistant/` 和私有 profile 已加入 Git 忽略。

## 战斗依据与边界

规划器的伤害估算将攻击力、宝具倍率、职阶/天地人相性、攻击/卡色/宝具威力增益、特攻和随机区间分开列示；NP 和暴击星则必须按从者的 hit 数、基础 NP 率、敌方补正及 Overkill 逐 hit 计算。它不把视频作业当作普适解，而是用作“角色与增益顺序”的候选，再以当前账号参数校验。

作为机制基线，FGO 官方说明了 Quick / Arts / Buster 的核心收益、颜色链和同从者 Extra Attack；Mooncell 的数据页给出了伤害和逐 hit NP 公式。MuMu 官方开发文档确认了 ADB 截屏、连接与输入途径。详见 [docs/research.md](docs/research.md)。

## 开发与测试

```powershell
pytest
python -m compileall src
```

要生成 Windows 可执行文件：

```powershell
.\scripts\build.ps1
```

目录结构：

```text
src/fgo_assistant/    ADB、视觉、战斗、策略与桌面 UI
profiles/             账号配置示例（私有配置不提交）
strategies/           关卡策略示例
assets/templates/     你从 MuMu 采集的 UI 模板
tests/                可脱机运行的规划与卡牌选择测试
docs/                 使用与资料调研说明
```
