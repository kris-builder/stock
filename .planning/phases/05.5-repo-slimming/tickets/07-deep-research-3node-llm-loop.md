# 07-deep-research-3node-llm-loop — 3 节点真 LLM Deep Research 闭环 + 解锁 Tavily 网页检索（Wave 3B）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`（Wave 3B）
- **关联文档**：`docs/ARCHITECTURE.md`、`.planning/backlog/repo-wide-slimming-blueprint.md`、`.planning/backlog/ticket05c-report-reader-simplification.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`06-main-chat-async-langgraph-and-3-tools`（Wave 3A）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`
- `backend/copilot/research_graph.py`、`backend/copilot/research_sources.py`、`backend/copilot/llm_provider.py`
- `backend/copilot/research.py`（仅读 `execute` / `read` / `report_page`）、`backend/copilot/public_web.py`、`backend/copilot/notifications.py`（确认 `changes`/`complete` 契约不被破坏）

## 修改范围与负边界

- **分支/工作树**：同 Wave 3 工作树（热复用 3A 开发线程）
- **允许修改/新增的文件**：
  - 修改 `backend/copilot/research_graph.py`、`backend/copilot/research_sources.py`、`backend/copilot/llm_provider.py`（按需补轻 `acomplete` 或复用 `asyncio.to_thread`）、`backend/copilot/service.py`（支持可选注入 `research_llm`）
  - 新增 `backend/tests/test_copilot_wave3b_research_graph.py`；同步清理 `backend/tests/test_copilot_p5_ticket05a.py` / `test_copilot_p5_ticket05b.py` 中写死 `FOLLOW` 追问或 9 词过滤的旧测试
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`、`backend/copilot/migrations/*.sql`、`backend/copilot/embeddings.py`、`backend/copilot/reranker.py`、`backend/copilot/announcement_chunks.py`
  - 严禁破坏 `proactive.py` / `notifications.py` 对 `research_report.content` 基础键（`summary`、`key_findings`、`questions`、`gaps`、`open_questions`、`evidence_refs`、`hypothesis_updates`、`new_evidence`、`stop_reason`、`delivery_status`）的兼容消费
  - 严禁修改 `backend/copilot/research_budget.py`、`backend/copilot/tasks.py`、`backend/copilot/runs.py`（留待 Wave 3C）
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **解锁 `backend/copilot/research_sources.py` 联网检索与去硬编码**：
   - **`collect(WEB)` 去 9 词过滤**：彻底删除 `terms = [v for v in ("海外", "产能", "风险", "利润", "现金流", "营收", "年报", "投产", "竞争") if v in q]`，直接返回 `web_items(...)` 的真实搜索结果（按 `limit` 截取，不再丢弃不含这 9 个词的 ETF 持仓/业务/研发等有效结果）。
   - **兼容 Tavily `published_at=None`**：当 `web_items` 返回的网页条目 `published_at` 为空时，保留该条目并回退填充 `published_at = min(retrieved_at, end)`（带上海时区）且标记 `published_precision = "retrieved_at"`；同步更新 `visible(ts, end, precision)`：允许 `precision == "retrieved_at"` 且 `ts <= end` 通过（仍严格拦截有明确真实发布时间且 `published_at > end` 的未来信息，不破坏时间防穿越）。
   - 删除硬编码常量 `FOLLOW = "应收账款、存货与回款变化能否解释利润与经营现金流背离"`；清理 `related()` 与 `collect()` 中过脆的中文关键词死过滤，保证公告/快讯/网页检索结果能正常流向 LLM 反思节点。

2. **将 `backend/copilot/research_graph.py` 重构为静态编译 `async` 3 节点真 LLM Deep Research 闭环（`gather → reflect → report`）**：
   - **静态编译 1 次**：模块级编译 1 个可复用 `StateGraph(ResearchState)`，仅包含 **3 个节点**：`gather` → `reflect` → 条件边（继续 `gather` 还是进入 `report`）→ `END`；删除旧 6 节点直线流水线（`plan`/`follow`/`counter_evidence`/`verify`/`archive`）与外层 `while workflow.invoke(...)` 循环。
   - **运行态通过 `config["configurable"]["ctx"]` 注入**（含 `engine`、`task`、`llm`），同步 DB / 数据源采集通过 `asyncio.to_thread` 桥接并传递 `deadline_monotonic`。
   - **节点 1 `gather`**：
     - 针对 `state["pending_questions"]` 并发采集已授权来源的真实数据（`MARKET`/`FINANCE`/`ANN`/`NEWS`/`WEB`），将证据落库至 `research_evidence_snapshot`（无 `UNSAFE` 误杀）；并检测运行期间新增的 `supplements` 合并进待查问题。
   - **节点 2 `reflect`（真 LLM 反思闭环）**：
     - 当配置了 `research_llm`（或默认 `OpenAICompatibleProvider` 已配置 Key）时，调用 LLM 审视研究目标、原问题清单、已落库证据摘要与剩余轮次，输出结构化 JSON：`{"sufficient": bool, "follow_up_questions": [{"question": str, "sources": [...]}], "gaps": [str], "notes": str}`。
     - **条件边**：若 `not sufficient` 且存在未查过的 `follow_up_questions`（最多每轮 3 个，按规范化问题文本去重）且 `round < max_rounds` 且未触发预算/超时/取消，则回到 `gather` 补充检索；否则进入 `report`。
     - **离线/无 Key 降级**：若未配置 LLM（例如离线单测），`reflect` 直接判定 `sufficient=True` 结束首轮检索，不报错、不阻塞离线单测。
   - **节点 3 `report`（高熵减结构化研报 + 严格证据完整性校验 + 原子发布）**：
     - 先基于全部已落库 `research_evidence_snapshot` 构造确定性事实底表（`evidence_refs`、`facts`、财务/行情/公告基础事实与 `notifications.changes` 所需的 `hypothesis_updates`/`new_evidence`）。
     - 若有可用 LLM，则由 LLM 仅基于已落库证据撰写高信号结构化研报（`summary`、`key_findings` 附 `evidence_id`、`interpretations`、`gaps`、`markdown_report`）；若无可用 LLM 或 LLM 输出解析失败，优雅降级为确定性 `assemble` 报告（同样生成简洁可读的 `markdown_report`）。
     - **保留真实引用完整性校验、删除扼杀 LLM 的逐字相等校验**：`publish()` 严格校验每条被引用 `evidence_id` 必须真实存在于本 `run_id` + `owner_id` + `symbol` 的 `research_evidence_snapshot` 且 `title`/`source_url`/`published_at` 未被篡改；不再要求 `summary`/`key_findings`/`interpretations` 必须等于无模型 `assemble()` 的逐字拼接结果。
     - 保持 `research_report.content` 向后兼容所有现有键，并新增 `markdown_report` 与 `reflection_notes` 字段（供 Wave 4 方案 B 前端直接消费）。
   - `execute_graph(engine, t)` 内部通过 `asyncio.run(...)` 驱动静态编译异步图（兼容当前同步任务执行线程，Wave 3C 切入轻量异步任务运行器时可直接 `await aexecute_graph(engine, t)`）。

3. **测试覆盖与交付总结**：
   - 新增 `backend/tests/test_copilot_wave3b_research_graph.py`（全离线 mock，秒级执行）：
     - 验证静态编译 3 节点图结构（`gather`、`reflect`、`report`）；
     - 验证真 LLM 反思闭环：第 1 轮 `reflect` 返回 `sufficient=False` + `follow_up_questions` → 回到 `gather` 补充检索 → 第 2 轮收敛 → `report` 生成带真实 `evidence_id` 引用的 `markdown_report`；
     - 验证防死循环上限（`max_rounds` 达标后强制收敛到 `report`）与无 LLM Key 离线降级；
     - 验证伪造 `evidence_id` 被 `publish()` 严格拦截（`PermissionError`）；
     - 验证 `research_sources.collect(WEB)` 放行不含旧 9 词的 Tavily 结果且正确接受 `published_at=None`（标注 `retrieved_at`），同时依然拒绝未来时间戳 `published_at > end`。
   - 写入 `.planning/phases/05.5-repo-slimming/07-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零旧 9 词过滤与写死 `FOLLOW` 残留核查：`rg "应收账款、存货与回款变化|counter_evidence" backend/copilot/research_graph.py backend/copilot/research_sources.py`（零匹配）
2. 语法与 Lint：
   - `python -m py_compile backend/copilot/research_graph.py backend/copilot/research_sources.py backend/copilot/llm_provider.py backend/copilot/service.py backend/tests/test_copilot_wave3b_research_graph.py`
   - `ruff check backend/copilot/research_graph.py backend/copilot/research_sources.py backend/copilot/llm_provider.py backend/copilot/service.py backend/tests/test_copilot_wave3b_research_graph.py`
3. 秒级定向单测（严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_wave3b_research_graph.py backend/tests/test_copilot_public_web.py > logs/w3b-unit.log 2>&1`
4. 文档门禁：`node scripts/sync-doc-toc.mjs --check > logs/w3b-docs.log 2>&1`

## Acceptance criteria

- [ ] `research_graph.py` 为静态编译 1 次的 `async` 3 节点真 LLM 反思闭环（`gather → reflect → report`），有/无 LLM 均可完整发布研报并带 `markdown_report`。
- [ ] `publish()` 坚持真实 `evidence_id` 溯源完整性，不再用逐字 `canonical` 相等拦截 LLM 总结。
- [ ] `research_sources.py` 彻底移除 `WEB` 9 词过滤并兼容 Tavily `published_at=None`（`retrieved_at`），同时保留未来发布时间截断。
