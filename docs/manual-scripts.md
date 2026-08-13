# FGA 风格手写脚本服务

本项目参考了 [Fate/Grand Automata 官方仓库](https://github.com/Fate-Grand-Automata/FGA) 和它的 [Battle Config 教程](https://github.com/Fate-Grand-Automata/FGA/wiki/Battle)。借鉴的是“队伍位置映射、波次/回合、技能、宝具顺序、卡牌意图和助战回退”的设计，不复制 Android 无障碍实现。

FGA 的脚本本身也是受限命令配置，不是任意程序代码。本项目同样不执行 Python、Shell、`eval`、`exec` 或脚本导入；未知命令、越界位置、重复宝具、缺失模板和未定义跳转标签都会在第一次 ADB 点击前报错。FGA 官方说明它只能可靠区分技能是否为 10 级，不能可靠读取任意具体技能等级。本项目允许用本机采集的完整 0..9 字形读取 1～10 级，但任一数字低于阈值时整行不匹配，不会猜测。

## 打开服务

GUI 点击“打开手写脚本服务”，即可新建、打开、保存、另存为、校验、静态演练、真实执行、暂停、继续和停止脚本。脚本保存在 `scripts/*.fgo`。

命令行等价操作：

```powershell
fgo-assistant script-check --script scripts/fga_like.example.fgo
fgo-assistant script-run --script scripts/fga_like.example.fgo
fgo-assistant script-run --script scripts/my_farm.fgo --runs 20 --live
```

`script-run` 默认是静态演练：检查语法和模板、输出动作，但不连接设备、不点击。只有 `--live` 或 GUI 二次确认后才发送 ADB 输入。

## 基本格式

```text
@name 90++ 三回合
@runs 20
@max_steps 300
@max_runtime 3600

wait battle_command timeout=20 threshold=0.86
wave 1
skill 1.a
skill 2.b target=1
attack np=1 cards=buster preferred=B,A

wave 2
skill 2.c choice=2 target=1
attack np=2 cards=arts

finish result=result_next repeat=repeat_quest
```

位置统一从 1 开始；技能槽既可写 `1.1`，也可写接近 FGA 的 `1.a`、`1.b`、`1.c`。

| 命令 | 作用 | 示例 |
|---|---|---|
| `wait` | 等待模板出现 | `wait battle_command timeout=20` |
| `tap` | 等待并点击模板中心 | `tap preferred_support` |
| `assert` | 立即确认当前画面包含模板 | `assert wave_2` |
| `skill` | 从者技能、目标和特殊选项 | `skill 2.c choice=2 target=1` |
| `master` | 御主技能 | `master 1 target=3` |
| `change` | 换人 | `change 1 4` |
| `enemy` | 选择敌方目标 | `enemy 2` |
| `choice` | 点击二选一/三选一选项 | `choice 2` |
| `attack` | 宝具顺序和卡色意图 | `attack np=1,3 cards=mighty` |
| `support` | 以任意可选条件组合搜索助战 | `support castoria_any_ce` |
| `wave` / `turn` | 日志中的波次、回合标记 | `wave 2` |
| `label` / `goto` | 有界跳转 | `goto retry_support` |
| `if` | 根据当前模板分支 | `if preferred_support goto found else=refresh` |
| `adapt` | 运行关卡/角色机制推理；建议模式暂停，技能模式仅执行可证明的从者技能 | `adapt mode=skills max_actions=2` |
| `checkpoint` | 输出可持久化的安全检查点事件 | `checkpoint support_selected` |
| `pause` / `stop` | 要求人工处理或终止 | `pause 请手选助战` |
| `finish` | 结算；非最后一次时再次挑战 | `finish result=result_next repeat=repeat_quest` |

原始坐标和滑动必须显式声明：

```text
@allow_coordinates true
point 0.50 0.85 label="确认按钮"
swipe 0.50 0.80 0.50 0.25 duration=500
```

这类命令会绕过命名模板的保护，应该只用于固定分辨率且已经截图核实的位置。

## 可选条件助战搜索

助战搜索配置保存在 `profiles/support_search.example.yaml`。从者、礼装、三个技能等级、最低技能等级、好友状态、好友名、满破、满再临和职阶都可以单独选择；没有填写的字段完全不参与筛选。不同字段之间是 AND，同一从者、礼装或好友名称列表内部是 OR。

```yaml
schema_version: 1
searches:
  - id: castoria_any_ce
    mode: preferred
    servants: [阿尔托莉雅·卡斯特]
    max_refreshes: 3
    fallback: manual

  - id: teatime_10x3
    mode: preferred
    servants: [阿尔托莉雅·卡斯特]
    craft_essences: [迦勒底午餐时光]
    skill_minimum: [10, 10, 10]
    friends_only: true
    mlb: true
    max_refreshes: 3
    fallback: stop
```

第一条只认从者，礼装、技能和好友状态都不限制。第二条才要求所有已填写条件同时命中。脚本可引用已保存搜索：

```text
wait support_list timeout=15
support castoria_any_ce
```

也可直接写行内条件；`*` 表示该技能不参与判断：

```text
support servant="阿尔托莉雅·卡斯特" skills_min=10,*,* refreshes=3 fallback=manual
support ce="迦勒底午餐时光" mlb=true
support mode=first
```

先校验配置，并从 Mooncell 下载公开候选参考图：

```powershell
fgo-assistant support-check
fgo-assistant support-sync --servant "阿尔托莉雅·卡斯特" --craft-essence "迦勒底午餐时光"
fgo-assistant support-select --search castoria_any_ce
fgo-assistant support-select --search castoria_any_ce --live
```

不带 `--live` 的 `support-select` 只扫描当前页，不切换职阶、不刷新、不点击。真实选择会先确认 `support_list` 页面锚点，最多刷新配置次数；找不到时只执行 `manual`、`first` 或 `stop` 三种显式回退。布局需按 `profiles/support_layout.example.yaml` 用当前 MuMu 分辨率校准。

Mooncell 只提供公开名称与图片候选。当前好友状态、实际助战技能等级和私人好友名只从本机 MuMu 画面识别；私人模板保存在 `.fgo-assistant/support-catalog/`，不会上传或提交 Git。

## 旧式模板循环（仅兼容）

```text
label find_support
if preferred_support goto found else=refresh

label refresh
tap support_refresh
tap support_refresh_confirm
wait support_list timeout=15
goto find_support

label found
tap preferred_support
checkpoint support_selected
```

旧式模板循环仍受 `@max_steps` 限制，但只能识别一张固定整行模板。新脚本应使用 `support` 命令和有界刷新。

## 安全边界

- **全局规则：永远不使用 FGO 的“自动编成”。** 软件只允许选择已经由用户手动保存的编队，或按明确方案逐个配置成员；脚本和旧版 YAML 若尝试点击 `自动编成`、`auto_formation`、`auto_party` 等模板或标签，会在连接 ADB 前直接拒绝。
- 脚本与本次运行次数分离；运行前显示脚本名和次数并再次确认。
- 静态校验发生在连接设备和点击之前。
- 缺模板、低置信度、未知页面、超时、超过最大步数或运行时间都会停止。
- 暂停/停止会通过可中断等待生效。
- 同一 GUI 进程只允许一个扫描或执行任务，避免两个线程同时点击 MuMu。
- 没有补体力或使用圣晶石的内置命令；涉及资源消耗必须另行实现并单独授权。
- 自动化可能违反游戏服务条款或触发风控，软件不保证账号安全。

手写脚本显著提高确定性周回、Raid 和已知高难机制的覆盖率，但不会把未知主线、随机剧情分支或未识别的 Break 机制自动变成可靠脚本。此类关卡仍应先取得可靠敌方数据，再编写带 `assert` / `if` 守卫的脚本。

## 跨关卡任务队列与断点

把多个已经验证的脚本写入 `scripts/queue.example.yaml` 后，可先检查计划：

```powershell
fgo-assistant queue-check --queue scripts/queue.example.yaml
fgo-assistant queue-run --queue scripts/queue.example.yaml
```

静态演练会显示一个由队列参数和每个脚本内容共同生成的批准哈希。真实执行必须原样提交该哈希；修改次数或脚本后旧批准会自动失效：

```powershell
fgo-assistant queue-run --queue scripts/queue.example.yaml --approve <计划哈希> --live
```

进度按每次已识别的结算页提交到 `.fgo-assistant/task-queue.sqlite3`。程序异常退出时，已经确认结算的场次不会重复计数；战斗中断则不会猜测技能状态。你需要手动回到该脚本约定的起始页面，再显式恢复：

```powershell
fgo-assistant queue-run --queue scripts/queue.example.yaml --approve <计划哈希> --confirm-anchor --live
```

不同关卡之间若没有经过验证的导航模板，应在下一个脚本开头用 `pause` 要求人工选关。队列不会因为养成计划的关卡文字相似就自动点击某个节点，也不会把平均掉落次数当作已经获得材料。
