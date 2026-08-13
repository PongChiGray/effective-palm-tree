# 账号资产自动采集与分析

账号资产服务将原有“只识别从者头像”的扫描扩展为统一的本地快照：

- 从者身份、等级、宝具等级、三个持有技能、追加技能1～5和当前战斗形象；
- 概念礼装身份、等级和满破标记；
- 御主礼装及等级；
- 指令纹章持有量和常用从者的逐卡装配（可选，不参与伤害估算）；
- 用户已经手动保存的队伍成员、礼装和御主礼装。

所有数据来自普通 ADB 截图。软件不会访问游戏进程、账号文件或登录凭据，也不会使用 FGO 的自动编队。

## 为什么采用分阶段扫描

这些字段不在同一个游戏页面。软件通过 [`profiles/account_assets.example.yaml`](../profiles/account_assets.example.yaml) 定义每个页面的锚点、网格、字段裁剪区域和本地图标目录。开始一个阶段前必须识别对应页面锚点；多页扫描只在该页面内滚动。缺少锚点、分辨率变化或页面不匹配时会在滑动前停止。

GUI 主窗口选择“账号资产采集”，然后：

1. 复制示例配置为 `profiles/account_assets.local.yaml`。
2. 固定 MuMu 为 1600×900。
3. 进入下拉框所示页面，并按提示固定排序和筛选。
4. 首次点击“保存校准截图”，截图会进入 `captures/account-assets/`；据此制作页面锚点并修正裁剪坐标。
5. 选择阶段并点击“扫描当前阶段”。
6. 对常用从者分别扫描状态、保有技能和追加技能页。
7. 点击“分析已有快照”检查未知身份和未读字段。

命令行等价操作：

```powershell
fgo-assistant scan-assets `
  --profile profiles/account_assets.local.yaml `
  --stage servants `
  --pages 20

fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage servant_status
fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage servant_battle_style
fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage servant_skills
fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage servant_append
fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage craft_essences
fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage mystic_codes
fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage command_codes
fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage command_code_loadout
fgo-assistant scan-assets --profile profiles/account_assets.local.yaml --stage saved_parties
fgo-assistant analyze-assets
```

每次扫描追加到 `.fgo-assistant/account-assets.json`，不会覆盖其他阶段。来自其他设备或分辨率的结果禁止混合。

## 首次校准

示例配置只提供字段架构，现有录像没有从者详情、概念礼装和御主礼装页面，因此不能把示例坐标视作已验证坐标。每个阶段至少需要：

- 一张完整页面截图；
- 一张只包含稳定标题或固定控件的页面锚点模板；
- 身份图标样本；
- 数字 `0` 到 `9` 的同字体样本；
- 满破标记等非数字状态样本。

页面锚点放入 `assets/templates/`，文件名与 `screen_template` 一致。身份样本以实际对象 id 命名并放入配置指定的 catalog。数字模板放入 `assets/digit_catalog/0.png` 至 `9.png`。

## 不确定项处理

低于阈值的身份或无法完整拆分的数字保持为 `null`，裁剪图保存到 `.fgo-assistant/assets-review/<阶段>/<字段>/`。分析报告会逐项列出缺失字段；在身份、技能或宝具等级未确认时，不能把快照标记为“可直接用于规划”。

保存队伍阶段只读取用户已经手动保存的队伍。配置、模板名和后续导航动作一旦引用自动编队，会被全局安全规则拒绝。

指令纹章阶段是可选信息：未知纹章不会阻止普通伤害规划，也不会进入伤害下限。高难脚本应声明“需要解除/贯通等能力”，由机制预检先比较从者技能/宝具、概念礼装、御主礼装和纹章；只有最终方案选择逐卡纹章时，才要求该从者五张卡的装配与本次实际出卡已验证。扫描器仍只读，绝不执行刻印、分离或强化。
