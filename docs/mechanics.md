# 数据驱动的关卡与角色机制

机制系统解决的是“固定脚本不知道为什么点击”的问题。它把画面观察转换成战斗事实，再把关卡触发器、状态效果和当前队伍的角色能力一起求值。结果可以阻止不可能成功的动作、给出有来源的应对方案，或在严格条件下执行从者技能。

## 来源规则

知识库强制区分两类来源：

- `official` 与 `mooncell` 的 `fact` 用于确定战斗规则、状态、特性和角色技能。
- `bilibili` 的 `strategy` / `example` 只提供候选打法。丸子、叫我棉被或其他攻略的队伍不能直接变成账号通用结论。

Bilibili 来源若被声明为 `fact` 会校验失败；`hard_block` 规则若没有官方或 Mooncell 的事实来源也会校验失败。每份报告会列出实际参与本次结论的 URL，便于复核版本和措辞。

`schema_version: 2` 还会检查来源时效与适用范围：所有来源必须记录 `checked_at`；Bilibili 还必须记录 `published_at`、`server` 和指向 official/Mooncell 事实的 `verified_against`。强度评价使用 `opinion`，后续实测修订时用 `supersedes` 留痕。过期、跨服或未记录复核日期的来源只允许给出人工建议，禁止 `adapt mode=skills` 自动执行。

当前示例引用：

- [FGO 官方战斗系统](https://static.fate-go.jp/howto/system.html)
- [Mooncell 状态一览](https://fgo.wiki/w/状态一览)
- [Mooncell 从者技能一览](https://fgo.wiki/w/SvtSkill)
- [Mooncell 御主装备](https://fgo.wiki/w/初始服)
- [Mooncell 甜蜜水晶](https://fgo.wiki/w/礼装427)
- [Mooncell 从者特性](https://fgo.wiki/w/从者)
- [秩序善良の咕哒子：SL与随机数小课堂](https://www.bilibili.com/video/BV1kxApeNExp/)
- [秩序善良の咕哒子：岸波白野锁卡思路](https://www.bilibili.com/video/BV1yMHkzYEzM/)
- [FGO 官方 U－奥尔加玛丽说明](https://news.fate-go.jp/2025/10th_pickup/)

## 数据模型

[`knowledge/mechanics/core.example.yaml`](../knowledge/mechanics/core.example.yaml) 包含：

- `SourceReference`：来源权威级别和用途。
- `MechanicRule`：触发时点、条件、后果、硬要求和候选反制。
- `EffectSpec`：效果目标、数值、持续回合、次数、概率、叠加组和特性条件。
- `CharacterSpec`：角色特性、被动、技能、宝具、能力、副作用和冷却。
- `EquipmentSpec`：概念礼装、御主礼装和指令纹章的能力、装备者、触发时点与精确作用范围。
- `BattleSnapshot`：当前波次/回合、敌我状态、Break、关卡特殊机制、技能/宝具可用性和队伍位置。

效果和能力采用字符串标识，不需要为了每个新角色修改 Python 枚举；但 YAML 结构、来源和引用仍会严格校验。这样可以继续加入新状态、场地、变身、计数器、特殊资源或活动专属机制。

示例角色已经覆盖三类非普通机制：

- 阿尔托莉雅·卡斯特：充能、弱化解除、无敌、对肃正防御、特性特攻。
- 奥伯龙：延迟 NP 减少、宝具威力提升增幅，以及三技能造成的永久睡眠副作用。
- 巴泽特：依赖敌方合格行动和 Break 时点的反击宝具，不能按普通宝具处理。
- 苍崎青子：变身替换面板、技能、宝具、指令卡与被动，且冷却状态继承。
- C.I.E.L：限制其他前排发牌并重抽，不能只看卡色而忽略卡主。
- 岸波白野：以10% NP作为每次重抽成本；CT0不等于结果确定或没有资源成本。
- U－奥尔加玛丽：三技能需NP≥100并消耗全部NP，效果随战斗形象变化；日服来源不能直接驱动国服操作。

解除强化、解除弱化、无敌贯通等现在统一按“能力”求解，不绑定装备类型。候选来源包括从者技能/宝具、概念礼装、御主礼装和指令纹章，选择时同时核对持有者、目标、技能/强化状态、冷却与实际生效时点：

- 玛尔达的技能2可解除己方全体弱化，强化关卡开放的技能3可解除敌方单体强化；U－奥尔加玛丽的特定战斗形象技能可赋予无敌贯通。
- “甜蜜水晶”的无敌贯通只覆盖实际装备者；只有该装备者是本次计划攻击者时才满足机制门槛。
- 阿特拉斯院制服的“伊西斯之雨”是需要点击并指定己方目标的御主技能；目标未确认时不能解除硬阻断。
- 指令纹章只在刻印的那张普通指令卡被实际选中时触发，不覆盖宝具。只有计划已证明伤害完全由该刻印卡承担时，它的贯通才解除攻击机制阻断；混有宝具或其他卡的攻击链不会整体获得贯通。“白色器物的令印”只在攻击时解除持有者自身1个弱化，“开辟之理”只解除敌方1个防御力提升，均不能升级为全体弱化解除或完整强化解除。

指令纹章的小额固定伤害、暴击或特攻仍不进入保守伤害估算、常规配队排名或养成优先级。它只是多种功能来源之一，而且因逐卡与触发时点限制，通常排在可验证的从者技能/宝具、概念礼装和御主礼装之后。

机制求解采用“缺少证据就不放行”：

- 只有当前前排1～3号位能提供本回合从者能力；后排角色和后排礼装不能生成 `skill 4.x` 一类无效动作。
- 从者技能必须显式观察到 `party.N.skill.S.available: true`；宝具必须确认可用或NP≥100。技能封印/宝具封印作用于提供者时，不能用被封印的能力循环证明自己可解。
- 单体解除必须与 `party.<status>_affected_positions` 指向同一目标，普通解除还必须让每个受影响位置的 `party.N.<status>.removable` 为 `true`；不可解除状态不会被普通解除误放行。
- 自身无敌贯通必须覆盖 `battle.planned_attacker_positions` 中的全部伤害来源。只给一个攻击者装备贯通礼装，不能替多攻击者攻击链整体解锁。
- 纹章必须同时匹配 `battle.selected_card.owner/slot/type` 与 `party.N.command_card.S.command_code`；卡主、卡槽、卡种或宝具/普通卡声明任一矛盾都会阻断。
- 敌方单体强化解除还必须匹配该状态所在的敌人位置；例如 `enemy.invincible.position: 1` 只能由当前选中的1号敌人承受解除。多名己方受弱化时，解除性按位置逐项确认。
- 会消耗全部NP的技能不能与同一从者的计划宝具并存；`battle.planned_np_positions` 中的从者不会被这类反制方案自动选中。

## 离线分析

先校验知识库：

```powershell
fgo-assistant mechanics-check --knowledge knowledge/mechanics/core.example.yaml
```

也可按国服和指定日期检查：

```powershell
fgo-assistant mechanics-check `
  --knowledge knowledge/mechanics/core.example.yaml `
  --server cn `
  --as-of 2026-08-10
```

分析已声明的战斗事实：

```powershell
fgo-assistant mechanics-analyze `
  --knowledge knowledge/mechanics/core.example.yaml `
  --battle strategies/mechanics_battle.example.yaml
```

报告会列出命中规则、硬阻断、警告、可用角色能力、建议脚本命令以及来源。示例中的敌方具有无敌，而示例队伍没有无敌贯通或强化解除，因此会明确阻止直接攻击。

普通配队筛选也可以叠加机制门槛：

```powershell
fgo-assistant plan `
  --profile profiles/roster.local.json `
  --recipe strategies/current_quest.yaml `
  --mechanics knowledge/mechanics/core.local.yaml `
  --battle strategies/current_battle.local.yaml
```

伤害足够但无法处理硬机制的候选会被剔除。

## 实机观察

### 外部参考采集

通用状态不要求用户逐个在账号中复现。软件可以从 Mooncell 同步优先状态图标：

```powershell
fgo-assistant mechanics-reference-sync
```

默认同步无敌、回避、毅力、技能封印和宝具封印，保存到
`.fgo-assistant/mechanics-reference/`。生成的 `manifest.json` 会记录页面、图片 URL、
SHA-256 和用途。该缓存已被 Git 忽略，并且明确标记为 `direct_live_template: false`。

[`knowledge/mechanics/visual_sources.example.yaml`](../knowledge/mechanics/visual_sources.example.yaml)
记录 Mooncell 图标目录及可用于国服界面校验的 Bilibili 实战出处。视频只用来定位候选帧和
理解触发流程；网页原图、视频压缩帧与 MuMu 1600×900 实际渲染可能不同，不能未经验证直接
晋升为自动点击模板。

外部候选图必须完成以下验证后，才能另行裁剪到 `assets/templates/`：

1. 在国服实际截图的正确状态上稳定命中。
2. 在相似图标、无该状态和非战斗画面上不命中。
3. 记录分辨率、检测区域、阈值、来源和游戏版本。
4. 技能封印与宝具封印若共用或近似图标，还要结合按钮可用性或状态详情区分，不能只看图标猜测。

[`profiles/mechanics_observation.example.yaml`](../profiles/mechanics_observation.example.yaml) 把已采集的状态图标模板映射到语义事实，例如：

```yaml
- id: enemy_invincible
  template: enemy_status_invincible
  fact: enemy.statuses
  value: invincible
  mode: set_add
  threshold: 0.88
```

读取当前 MuMu 截图但不点击：

```powershell
fgo-assistant mechanics-observe `
  --knowledge knowledge/mechanics/core.local.yaml `
  --battle strategies/current_battle.local.yaml `
  --observations profiles/mechanics_observation.local.yaml
```

配置引用的每一张模板必须存在，否则在截图前停止。未观察到的机制不会被猜成不存在；关卡页面已经声明但屏幕无法验证的触发器仍保留在 `BattleSnapshot` 中。

## 脚本自适应

手写脚本新增：

```text
adapt mode=advise max_actions=2
adapt mode=skills max_actions=2
```

- `advise`：识别画面、生成报告，然后在有建议时暂停，等待人工确认。
- `skills`：每条命中规则至多选择一个有事实来源、技能位置明确、目标已配置的从者技能。
- 已装备且作用范围匹配的概念礼装/纹章会作为被动能力求值；御主礼装会生成 `master` 建议，但当前自动模式仍暂停等待人工确认，不把它伪装成从者技能。
- 宝具、换人、指令卡或缺少目标的建议不会自动执行，会暂停。
- 自动从者技能点击后必须再次识别到 `party.verified_ability_effects` 中的对应生效证据；未观察到时立即停止，绝不把“已发送点击”当作成功。每次后续 `adapt` 都会重新观察，避免把上回合效果永久沿用。
- 执行技能后会把该能力记为已生效并把技能记为不可再次使用，再重新求值；仍有硬阻断立即停止。

命令行需要同时传入三份配置：

```powershell
fgo-assistant script-run `
  --script scripts/mechanics_adaptive.example.fgo `
  --mechanics knowledge/mechanics/core.local.yaml `
  --battle strategies/current_battle.local.yaml `
  --observations profiles/mechanics_observation.local.yaml
```

省略 `--live` 时仍然只是静态演练。GUI 脚本编辑器也提供机制库、战斗事实、观察模板三个选择框，以及“机制建议/机制技能”插入按钮。

## 必须承认的边界

“理解所有机制”不能等同于预先写完所有未来角色和活动：官方可以新增此前不存在的状态、时点或 UI。软件现在解决的是承载、验证、观察和执行机制的通用架构；具体数据仍必须逐角色、逐关卡录入并留存来源。

以下情况继续按未知处理并停止，而不是猜测：

- Mooncell/官方页面尚未更新或国服与日服版本不同。
- 技能等级、宝具等级、追加技能和礼装未被账号扫描可靠确认。
- 状态图标重叠、隐藏、点击后才显示详情，或模板置信度不足。
- 敌方触发器依赖服务器内部计数，画面没有可验证信号。
- 攻略视频没有展示失败分支，或其队伍练度与当前账号不同。

自动编队规则保持不变：机制系统只分析用户手动保存或逐个配置的队伍，永远不点击 FGO 的“自动编队”。
