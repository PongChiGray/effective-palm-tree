# Mooncell 关卡实时同步

`quest-sync` 是一个只读的关卡资料服务：它从 Mooncell 搜索页面，读取每页的修订号、修订时间和源文本，并与本机上一份快照比较。它不连接模拟器、不发 ADB 指令，也不提交 Mooncell 编辑。

```powershell
fgo-assistant quest-sync "奏章Ⅳ 关卡配置" --server cn
fgo-assistant quest-sync "活动" --server both --limit 20
```

同步结果分为三层：

- `CN`：按 Mooncell 页面中明确的国服日期显示 `scheduled`、`available`、`ended` 或 `unknown`。
- `JP forecast`：保留同一页面的日服日期，方便预先浏览；它不是国服开放的承诺。
- `review-required`：页面尚未被结构化审核为波次、敌方、Break、强制助战和剧情分支，因此只供选关与资料检查，不能批准自动执行。

缓存写入 `.fgo-assistant/quest-catalog/`，目录已在 Git 忽略列表中。再次运行相同查询会报告新增、页面更新、可用性变化或不再匹配。只有页面修订号或内容哈希变化才会报告页面更新。

国服通常落后日服不等于恒定的发布日期偏移。服务不会用“日服日期减一年”生成伪造的国服日期；没有国服字段时会显示 `unknown`。这也允许角色机制资料（例如 U－奥尔加）按跨服事实参考，而将“国服当前能否选择该内容”交给每一条资料的国服状态。

本服务不做配队结论。未来若接入自动化，还必须单独审核关卡结构、版本和实机画面。
