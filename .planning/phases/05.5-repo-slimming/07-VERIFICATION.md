# 07-VERIFICATION — Wave 3B 独立只读审查结论

- **审查结论**：`APPROVED`（0 项 P0 阻塞，3 项非阻塞 P1）
- **审查模型**：`antigravity/gemini-helium`（`thought_level=high`，同波次热复用独立只读审查线程）
- **审查对象**：分支 `refactor/w3-dev`（Ticket 07：`07-deep-research-3node-llm-loop.md`）

## 核心门禁核验

- **静态 3 节点图与并发/超时/收敛**：`research_graph.py` 模块级编译 `gather → reflect → report`，运行态经 `config["configurable"]["ctx"]` 注入，无跨任务共享可变态；`_Context.call` 与 `research_sources.py` 双层透传 `deadline_monotonic`；`max_rounds`、`recursion_limit`、规范化去重与每轮至多 3 追问保证有界收敛；`supplements` 并发追加安全重入 `gather`。
- **时间防穿越与 Tavily 无日期兼容**：`visible()` 保留 `ts > end` 与同日 `date_only` 严格拦截，仅放行 `precision == "retrieved_at"` 且 `ts <= end`；`save()` 将旧枚举列落为 `"unknown"`、JSONB 保留 `"retrieved_at"`，读取时无损还原；9 词过滤与写死 `FOLLOW` 零残留。
- **引用完整性与下游兼容**：`publish()` 递归校验所有 `evidence_id`、`evidence_ids` 及 Markdown 内联 `[uuid]` 均属于本运行可见快照且关键字段未篡改；无 Key / 解析失败优雅降级为确定性报告（含 `markdown_report`）；`proactive.py` / `notifications.py` 所需的 `hypothesis_updates`/`new_evidence` 契约保持兼容。
- **负边界与确定性门禁**：未触碰 `frontend/`、SQL 迁移、RAG 三文件及 3C 模块；`ruff check` 0 错误；37 项定向离线测试 `1.35s` 全绿，18 项 PG 05A/05B 回归全绿；`sync-doc-toc --check` 通过。

## 非阻塞 P1 观察（后续切片顺带优化）

1. 末轮（`remaining_rounds == 0`）仍调用 1 次 `reflect` LLM 生成 `notes`/`gaps`，后续控本时可按需跳过。
2. `_complete()` 在注入自定义 `ctx.llm` 时仍调用 `OpenAICompatibleProvider.rates(None)`，随 Wave 3C 移除 5 维美元账本一并消除。
3. Wave 3 收官回归将补跑真实云模型与真实 Tavily/博查端到端冒烟。
