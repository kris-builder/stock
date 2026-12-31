# 阶段成本与审查信噪比复盘（Cost & Signal Audit）

> 用于波次/阶段收官时，复盘 Token 消耗、缓存命中与 Review 信噪比，及时剔除高噪音规则。

- **复盘波次 / 阶段**：`<Phase / Wave>`
- **日期**：`<YYYY-MM-DD>`

## 1. 消耗与模型档位概览

| 角色 / Thread | 用户拍板模型与强度 | 轮次 | Input / Cache Read | Output | 备注 |
| --- | --- | --- | --- | --- | --- |
| Developer | `<model / effort>` | `<N>` | `<tokens (XX% cache)>` | `<tokens>` | |
| Reviewer | `<model / effort>` | `<N>` | `<tokens (XX% cache)>` | `<tokens>` | |
| Fixer（如有） | `<model / effort>` | `<N>` | `<tokens (XX% cache)>` | `<tokens>` | |

## 2. Review 信噪比与浪费归因

- **Review 信噪比**：有效 `P0` 阻塞 `<M>` 条 / 误报或低价值挑刺 `<K>` 条（采纳率 `<XX%>`）。
- **待剔除的噪音规则 / 过重流程**：`<无 / 列出本轮导致误报或摩擦的规则>`。
- **明显 Token 浪费点**：`<是否存在未裁 Diff、未过确定性门禁就派审、或线程超 100 步滚雪球>`。

## 3. 下一波次调优动作

- [ ] `<具体删减或微调项，如收紧某切片边界 / 删掉某条高误报检查>`
