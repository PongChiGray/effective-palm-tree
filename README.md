# FGO自动脚本

面向 **MuMu 模拟器 + 命运-冠位指定** 的本地自动化辅助工具。它通过 ADB 截屏与输入、OpenCV 模板匹配和可审阅的关卡策略执行任务；不会修改游戏客户端、内存或网络数据。

> 自动化可能违反游戏服务条款或触发风控。请只对自己有权操作的账号使用，并自行承担风险。软件默认在识别置信度不足时停止，而不是盲目点击。

## 已实现的能力

- 全局禁止使用 FGO 的“自动编成”；自动化只选择用户手动保存的编队或按明确方案逐个配置成员，相关脚本动作会在 ADB 输入前被拒绝。
- 自动发现或连接 MuMu ADB（MuMu 12 默认从 `127.0.0.1:16384` 开始；旧版常用 `7555`）。
- 截屏、点击、拖动及分辨率归一化坐标。
- OpenCV 多尺度模板匹配、页面状态识别和命令卡颜色识别。
- 可配置的进图、剧情跳过、助战选择、技能、御主技能、换人、宝具与三色卡链执行器；助战可按从者、礼装、技能、好友、满破、满再临和职阶的任意已选子集搜索。
- FGA 风格的受限手写脚本服务：脚本库、编辑、保存、静态校验、演练、真实执行、暂停/继续/停止、条件分支和有界回退。
- 数据驱动的关卡/角色机制系统：带服务器与复核日期的来源分级、触发器、状态、特性、形态变化、Break，以及从者技能/宝具、概念礼装、御主礼装、逐卡指令纹章的统一能力求解；作用目标或时点未证实时保持硬阻断。
- 对当前可见从者列表进行只读扫描；已知头像比对、未知卡片截图留待确认，绝不读取游戏进程或账号文件。
- 分阶段自动采集从者练度、概念礼装、御主礼装和已手动保存队伍；低置信度身份与数字保留为未知并生成完整性报告。
- 可自定义从者再临、持有技能、追加技能和额外材料目标；扫描本地材料库存后，按 Mooncell 当前素材需求和效率表计算缺口、推荐刷本、期望次数与 AP。
- 只读检索 Mooncell 最新页面，并把剧情分支的已核实敌方配置与当前角色池逐项比较。
- 依据敌方波次、从者攻击力、宝具倍率、技能增益、职阶克制、NP 自充与礼装初始 NP 的配队候选排序。
- Tk 图形界面、CLI、截图/模板采集工具、执行日志以及纯逻辑单元测试。主界面分为“运行中心”和“账号与养成”两页，右上角支持“系统默认 / 浅色 / 深色”三种主题，默认跟随系统；模拟器选择默认使用雷电，也保留 MuMu 选项。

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
fgo-assistant plan --profile profiles/roster.example.json --recipe strategies/example_farm.yaml
fgo-assistant run --recipe strategies/example_farm.yaml
fgo-assistant mooncell-search "奏章Ⅳ 关卡配置"
fgo-assistant live-scan --pages 20
fgo-assistant live-analyze --quest "奏章Ⅳ" --runs 3
fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage servants --pages 20
fgo-assistant analyze-assets
fgo-assistant mechanics-check --knowledge knowledge/mechanics/core.example.yaml
fgo-assistant mechanics-analyze --knowledge knowledge/mechanics/core.example.yaml --battle strategies/mechanics_battle.example.yaml
fgo-assistant mechanics-reference-sync
fgo-assistant support-check
fgo-assistant support-sync --servant "阿尔托莉雅·卡斯特"
fgo-assistant support-select --search castoria_any_ce
```

首次运行前请用截图工具采集模板：

```powershell
fgo-assistant screenshot --output captures/current.png
fgo-assistant capture-template --name battle_command --x 1090 --y 590 --width 150 --height 100
```

模板保存在 `assets/templates/`；示例策略引用的模板名称应与此处文件名一致。建议分别采集 `battle_command`、`support_list`、`quest_start`、`story_skip`、`story_skip_confirm`、`result_next`、`repeat_quest` 等稳定 UI 局部，并在 MuMu 的固定分辨率下使用。

当前仓库已从用户提供的 1600×900 MuMu 实机录像中提取助战选择、目标助战、队伍确认、开始任务、战斗指令和两段结算模板，详见 [`assets/templates/README.md`](assets/templates/README.md)。录像没有出现“再次挑战”，因此仍需从真实周回结算页补采 `repeat_quest`，不会用近似按钮代替。

## 使用流程

1. 在 `profiles/roster.example.json` 复制一份为私有账号配置，填写持有从者、宝具等级、等级、技能与礼装初始 NP。
2. 在 `strategies/example_farm.yaml` 填写关卡敌方职业和每波 HP。先执行 `fgo-assistant plan`，确认候选队伍与伤害余量。
3. 依据自身角色和关卡，复制示例策略，明确每回合技能、目标、宝具与卡牌优先级。
4. 在模拟器中手动进入关卡附近页面，先运行不带 `--live` 的静态演练；确认无误再自动执行。

需要重复执行时，以显式次数启动；重复模式必须配置结算和再挑战模板：

```powershell
fgo-assistant run --recipe strategies/example_farm.yaml --runs 20 --live
```

旧版 YAML 策略只有在 `completion.repeat: true`、`completion.max_runs` 足够且配置结算/再次挑战模板时才允许多次运行。

## FGA 风格手写脚本

GUI 的“打开手写脚本服务”提供脚本库和编辑器，也可以直接使用命令行：

```powershell
fgo-assistant script-check --script scripts/fga_like.example.fgo
fgo-assistant script-run --script scripts/fga_like.example.fgo
fgo-assistant script-run --script scripts/my_farm.fgo --runs 20 --live
```

它支持从者/御主技能、目标、特殊技能选项、换人、敌方选择、宝具顺序、卡色意图、模板等待与点击、条件跳转、检查点、结算和有界重试。脚本是受限 DSL，不会执行任意 Python 或 Shell。完整语法和 FGA 对照见 [手写脚本服务说明](docs/manual-scripts.md)。

助战不再要求一张固定的 `preferred_support` 整行模板。`profiles/support_search.example.yaml` 中每个字段都可独立省略；例如只选从者时不会同时要求礼装和 10/10/10。Mooncell 可为从者和礼装准备公开参考图，实际好友标记、技能数字和私人好友名则只在本机助战页识别。默认 `support-select` 只读检查，只有 `--live` 才会切职阶、刷新和选择。

脚本可使用 `adapt mode=advise|skills` 调用机制引擎；关卡机制、角色技能/宝具、装备能力、Mooncell 参考图同步、攻略来源治理、实机状态模板与安全边界见 [机制系统说明](docs/mechanics.md)。

多个已验证脚本可以组成带 SQLite 断点的任务队列。先用 `queue-check` 获取绑定脚本内容和次数的批准哈希，再显式启用真实执行：

```powershell
fgo-assistant queue-check --queue scripts/queue.example.yaml
fgo-assistant queue-run --queue scripts/queue.example.yaml --approve <计划哈希> --live
```

要分析账号而不是套用公开视频作业，固定从者列表的筛选、排序和缩放后，先执行可见网格扫描。未知图标只会保存到本地待确认，不会被擅自当成某个从者：

```powershell
fgo-assistant scan-roster --layout profiles/roster_scan.example.yaml
```

## 实时服务模式

GUI 中的“扫描账号”会连接正在运行的 MuMu 实例，逐页扫过从者列表并将私有快照写入 `.fgo-assistant/account-snapshot.json`。页数大于 1 时，软件会在**从者列表页面**向上滑动；开始前务必固定筛选和排序。随后在“Mooncell 关卡”输入目标，点击“实时分析”即可取得最新资料页候选、账号扫描状态与指定次数的预检信息。若同时提供本地练度配置与当前关卡策略，计算器只会将**实时识别到且练度配置存在**的从者纳入配队。

命令行等价操作：

```powershell
fgo-assistant live-scan --pages 20
fgo-assistant live-analyze --quest "主线物语 奏章Ⅳ" --runs 5 --profile profiles/roster.local.json --recipe strategies/current_quest.yaml
```

只有在策略、模板和账号练度均通过预检后，才勾选“允许真实点击”或使用 `--live`。未知头像、未确认的剧情分支、无法从截图可靠读出的技能/宝具等级都会阻止自动决策。

主界面的“账号资产采集”提供从者状态/技能/追加技能1～5/战斗形象、概念礼装、御主礼装、可选指令纹章和已保存队伍的分阶段扫描。指令纹章不参与伤害估算。首次使用必须用实机截图校准页面锚点和字段坐标；详细步骤见 [账号资产自动采集与分析](docs/account-assets.md)。

## 关卡思维导图与选择

GUI 左侧提供 [全关卡导航架构](docs/quest-map.md)：它涵盖主线、常驻周回、限时活动和从者关卡。选择任一章节后点击“更新所选节点”，软件会从 Mooncell 查询当前具体关卡；选择其叶子节点即可自动带入右侧的关卡查询。执行次数始终与当前所选关卡绑定，避免在切换章节后误刷上一个任务。

剧情选项必须先由 Mooncell 页面确认其实际敌方波次，再填入 `strategies/story_branch.example.yaml` 并比较：

```powershell
fgo-assistant branch-advice --profile profiles/roster.local.json --branches strategies/story_branch.example.yaml
```

## 自定义养成计划

养成服务将“目标等级 → 当前材料库存 → 缺口 → 推荐刷本”拆开处理：从者材料来自 Mooncell 的实时页面，库存仅从你当前 MuMu 的道具一览截图读取，未知数量绝不按 0 处理。复制 `profiles/cultivation_goals.example.yaml` 为私有 YAML，设置再临、三个持有技能、追加技能和额外材料，然后扫描并生成计划：

```powershell
fgo-assistant scan-materials --goals profiles/cultivation_goals.local.yaml --pages 20 --confirm-complete
fgo-assistant cultivation-plan --goals profiles/cultivation_goals.local.yaml
```

`--confirm-complete` 只应在你确认扫描覆盖完整材料一览时使用；否则计划会要求确认缺失材料，避免误刷。软件会从 Mooncell 为目标材料准备只读图标缓存；数字模板仍需放在 `assets/digit_catalog/`。扫描快照、图标缓存和低置信度裁剪图只保存在 Git 忽略的 `.fgo-assistant/`。完整的模板采集、参数与界面流程见 [养成计划说明](docs/cultivation.md)。

项目不会采集或上传账号、令牌、屏幕截图或角色数据。`captures/`、`.fgo-assistant/` 和私有 profile 已加入 Git 忽略。

## 战斗依据与边界

规划器的伤害估算将攻击力、宝具倍率、职阶/天地人相性、攻击/卡色/宝具威力增益、特攻和随机区间分开列示；NP 和暴击星则必须按从者的 hit 数、基础 NP 率、敌方补正及 Overkill 逐 hit 计算。它不把视频作业当作普适解，而是用作“角色与增益顺序”的候选，再以当前账号参数校验。

作为机制基线，FGO 官方说明了 Quick / Arts / Buster 的核心收益、颜色链和同从者 Extra Attack；Mooncell 的数据页给出了伤害和逐 hit NP 公式。MuMu 官方开发文档确认了 ADB 截屏、连接与输入途径。通用资料见 [docs/research.md](docs/research.md)，两位 UP 的具体内容审计、反例和软件映射见 [docs/creator-research-2026-08.md](docs/creator-research-2026-08.md)。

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
scripts/              FGA 风格手写脚本库
assets/templates/     你从 MuMu 采集的 UI 模板
tests/                可脱机运行的规划与卡牌选择测试
docs/                 使用与资料调研说明
```
