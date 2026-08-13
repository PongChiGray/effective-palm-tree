# 自定义角色养成计划

养成服务由三个可核查步骤组成：目标文件给出“从哪里练到哪里”，MuMu 材料页的只读截图给出库存，Mooncell 当前页面给出从者素材和主要掉落关卡。它会输出每种缺料的推荐关卡、按平均掉落率估算的次数和预计 AP。

项目策略不把指令纹章作为伤害参考或常规养成优先级，因此养成计划不会为了小额纹章伤害安排刷取。高难需要解除、贯通等能力时，规划器应先比较账号已有的从者技能/宝具、概念礼装和御主礼装；只有打法确实选择逐卡触发且已核对装配时，才把具体纹章作为人工机制前提提示。

```mermaid
flowchart LR
  A[养成目标 YAML] --> B[Mooncell 从者素材需求]
  C[MuMu 道具一览截图] --> D[本地材料库存快照]
  B --> E[缺口计算]
  D --> E
  F[Mooncell 材料效率表] --> G[关卡 / 平均掉落 / AP]
  E --> H[刷什么本、约刷多少次]
  G --> H
```

## 1. 设置目标

把 [cultivation_goals.example.yaml](../profiles/cultivation_goals.example.yaml) 复制为 `profiles/cultivation_goals.local.yaml`，再逐个填写从者、再临、三个持有技能、追加技能和额外材料。每个 `current` / `target` 都是独立参数，所以可以只把一个技能从 6 升到 10，也可以同时规划多个从者。

`servant_page` 仅在游戏显示名和 Mooncell 页面名不同的时候需要填写。`extra_materials` 可放入圣杯、兽之足迹或你希望一并追踪的 QP；没有可靠自由关卡效率的数据时，软件会保留缺口，而不是虚构次数。

## 2. 扫描账号材料

在 MuMu 中进入 FGO 的“道具一览”，固定筛选、排序、缩放和分辨率。依据 [material_scan.example.yaml](../profiles/material_scan.example.yaml) 测量网格。扫描前会按养成目标从 Mooncell 只读下载对应的材料图标，并缓存到 `.fgo-assistant/material-catalog/`；因此不需要手工建立全素材图鉴。数字模板 `0.png` 到 `9.png` 仍要放到 `assets/digit_catalog/`。

```powershell
fgo-assistant scan-materials --goals profiles/cultivation_goals.local.yaml --pages 20 --confirm-complete
```

页数大于 1 时程序仅会在**道具一览**中向上滑动。`--confirm-complete` 表示你确认这些页面已经覆盖整个库存；只有勾选后，未出现的材料才可以安全视为 0。缺数字模板、低置信度图标和未扫描到的材料会保留“待确认”状态。

扫描结果仅保存在 `.fgo-assistant/material-snapshot.json`，该目录已被 Git 忽略。未知图标裁剪图位于 `.fgo-assistant/material-review/`，用于添加本地模板，不会上传。

## 3. 生成计划

```powershell
fgo-assistant cultivation-plan --goals profiles/cultivation_goals.local.yaml
```

界面中的等价流程是填写“材料扫描布局 / 材料图标目录 / 数字模板目录 / 养成目标 YAML”，先点“扫描材料”，再点“生成养成计划”。输出中的次数是基于 Mooncell 主要掉落关卡表的平均掉落率的期望值，因此真实掉落会波动；活动商店、限时活动加成和同一关卡的多个材料掉落不会被自动当作已获得。

每条可计算建议都带有 Mooncell 材料页链接。国服开放进度、活动和效率样本会变化，执行前应当查看链接中的当前关卡与效率表。Mooncell 的 [道具一览](https://fgo.wiki/w/%E9%81%93%E5%85%B7%E4%B8%80%E8%A7%88) 汇总材料和掉落关卡，而材料页（例如 [月光核](https://fgo.wiki/w/%E6%9C%88%E5%85%89%E6%A0%B8)）会展示主要掉落关卡、每个所需 AP 均值与每场掉落率。
