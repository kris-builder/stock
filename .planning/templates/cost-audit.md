# AgentOps 全链路成本归因审计（Cost Audit）

> 用于在阶段或批次收尾时，对多 Agent 协作的 Token 消耗、缓存命中与无效返工进行结构化归因（协议模板，不绑定特定计费后台）。

- **审计批次 / 阶段**：`<Phase / Wave>`
- **审计周期**：`<YYYY-MM-DD> ~ <YYYY-MM-DD>`

## 1. 全链路消耗概览

| 角色 / Thread | 模型档位 | 请求轮次 | Input (Uncached) | Cache Read | Output | 备注 |
| --- | --- | --- | --- | --- | --- | --- |
| Orchestrator | `<tier>` | `<N>` | `<tokens>` | `<tokens (XX%)>` | `<tokens>` | |
| Developer | `<tier>` | `<N>` | `<tokens>` | `<tokens (XX%)>` | `<tokens>` | |
| Reviewer | `<tier>` | `<N>` | `<tokens>` | `<tokens (XX%)>` | `<tokens>` | |
| Fixer | `<tier>` | `<N>` | `<tokens>` | `<tokens (XX%)>` | `<tokens>` | |

- **Cache Read 占比**：`<总 Cache Read / 总 Input 百分比>`（目标：静态文档命中稳定，不因频繁修改 `docs/` 击穿缓存）。

## 2. 三类典型浪费标注

1. **上下文膨胀浪费（Context Bloat）**：
   - 是否存在未按行号切片而全文读取大文档、或未重定向 `logs/` 导致长日志进对话？`<是/否 + 具体事件>`
2. **重复探索与记忆丢失浪费（Re-discovery / Amnesia）**：
   - 是否存在因未写 `.planning/STATE.md` 或 `CONTEXT.md`，导致多个 Thread 重复排查同一坑点？`<是/否 + 具体事件>`
3. **返工与模型错配浪费（Rework & Tier Mismatch）**：
   - 有效审查发现率与同根因重复发现率：`<去重有效问题数 / 总报告数>`；是否用重型模型做简单机械任务？`<是/否 + 优化建议>`

## 3. 下批次降本调优动作

- [ ] `<具体改进措施，例如收紧某文档切片指针 / 调整某档位默认思考强度>`
