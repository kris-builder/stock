# 06-main-chat-async-langgraph-and-3-tools — 主聊静态编译 `async` 2 节点 LangGraph + 删禁词重写与研究 3 工具收敛（Wave 3A）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`（Wave 3A）
- **关联文档**：`docs/ARCHITECTURE.md`、`.planning/backlog/ticket05b-stream-and-verifier-simplification.md`、`.planning/backlog/ticket05d-main-chat-research-simplification.md`
- **Status**：`ready-for-agent`
- **Blocked by**：无（基线分支 `refactor/p5.5-wave3-langgraph-and-research`）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`
- `backend/copilot/agent.py`、`backend/copilot/api.py`、`backend/copilot/evidence.py`
- `backend/copilot/research_tools.py`、`backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`
- `backend/copilot/research.py`（仅读 `write` / `change` / `tool` 中正则保安与 3 工具分发部分）
- `backend/tests/test_copilot_tool_registry.py`、`backend/tests/test_copilot_p5_ticket05b.py`、`backend/tests/test_copilot_p5_ticket05d.py`

## 修改范围与负边界

- **分支/工作树**：独立 Wave 3 工作树（分支 `refactor/p5.5-wave3-langgraph-and-research`）
- **允许修改/新增的文件**：
  - 修改 `backend/copilot/agent.py`、`backend/copilot/api.py`、`backend/copilot/evidence.py`、`backend/copilot/research_tools.py`、`backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`、`backend/copilot/research.py`（仅主聊 3 工具分发与删除 7+ 条中文意图/拒绝/指代正则保安）
  - 修改/新增对应定向测试：`backend/tests/test_copilot_tool_registry.py`、`backend/tests/test_copilot_wave3a_chat.py`（新增），并同步更新 `backend/tests/test_copilot_p5_ticket05b.py`、`backend/tests/test_copilot_p5_ticket05d.py`、`backend/tests/test_copilot_p4_wave3.py` 中已明确废弃的 `UNSAFE` 禁词重写 / `batch_receipt` / 6 工具旧断言
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`、`backend/copilot/migrations/*.sql`（不提前删 Wave 4 旧表）
  - 严禁修改 `backend/copilot/embeddings.py`、`backend/copilot/reranker.py`、`backend/copilot/announcement_chunks.py`
  - 严禁修改 `backend/copilot/research_graph.py`、`backend/copilot/research_sources.py`（留待 Wave 3B；若因删 `evidence.UNSAFE` 影响 `research_graph.py` import，仅在 `research_graph.py` 移除该单行 `UNSAFE` 过滤避免 ImportError）
  - 严禁修改 `backend/copilot/research_budget.py`、`backend/copilot/tasks.py`、`backend/copilot/runs.py`（留待 Wave 3C；若 `research_budget.py` 仅需把 `ResearchAutonomyPolicy.enabled` 默认值改为 `True` 可在 3A 或 3C 处理，优先 3C 统一改，3A 仅确保 `research.py` 移除正则保安）
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **主聊图重构为静态编译 1 次的 `async` 2 节点 LangGraph（`backend/copilot/agent.py` + `api.py`）**：
   - 在 `CopilotAgent.__init__` 静态编译 1 个可复用 `StateGraph(AgentState)`：仅保留 **2 个节点** `agent` ↔ `tools`（彻底删除 `synthesize` 节点、每轮重建图 `_build_graph`、`nonlocal` 闭包状态、`greeting` 硬正则特判、`clarify` 调研指代正则特判）。
   - 每轮运行态依赖（`guardrail`、`turn`、`turn_usage`、`budget`、`execution_context`、`control`、`llm`、`tool_schemas`、计数/校准字典等）通过一个轻量 dataclass `_TurnRuntime` 经 LangGraph `config={"configurable": {"runtime": rt}, "recursion_limit": ...}` 注入。
   - 节点全部 `async def`：
     - `_DeepSeekChatClient` 新增 `async def achat_stream(...)` 使用官方 `openai.AsyncOpenAI` 实现原生异步流式与取消（**彻底删除 `socket.shutdown(socket.SHUT_RDWR)` 强杀黑魔法**）；保留同步 `chat()` 供 `_dream_with_deepseek` 与同步 Mock 兼容（测试双支持 `achat_stream` / `chat_stream` / `chat` 三种注入）。
     - 同步 DB / `toolbox.execute` / `chat_store` 调用通过 `asyncio.to_thread` 桥接，并在跨线程调用中显式传递 `deadline_monotonic` `ContextVar`（保持 Wave 2 的 3 档超时生效）。
     - 同批次多只读工具用 `asyncio.as_completed` / `asyncio.gather` 并发执行并实时推送 `tool_end`；含写工具批次保持串行。
   - **恢复真流式直出**：当模型文本 delta 产生（非 `tool_calls`）时，立即通过 LangGraph `get_stream_writer()` 推送 `{"type": "token", "delta": delta}` → SSE `event: token` 实时下发客户端，不再憋整段草稿、不再用 `publish_text` 或 `research_tools.receipt` 覆盖模型回答！
   - `CopilotAgent` 提供主入口 `async def astream_chat(...) -> AsyncIterator[str]`；同时保留薄同步兼容桥 `def stream_chat(...)`（便于现有同步单测平稳运行）。
   - `backend/copilot/api.py`：
     - `/chat/stream` 改为 `async def chat_stream(...)`，直接流式返回 `service.agent.astream_chat(...)`，`ChatStreamingResponse` 在客户端断开时用 `anyio.CancelScope(shield=True)` 调用 `await astream.aclose()` 干净收尾。
     - `ChatStreamRequest.message` 最大长度改为可配置 `COPILOT_CHAT_MAX_MESSAGE_CHARS`（默认 `20000`，告别 2000 字硬限）。

2. **瘦身 `backend/copilot/evidence.py`（彻底移除 `UNSAFE` 禁词正则与 `publish_text` 憋段重写）**：
   - 彻底删除 `FINANCIAL`、`UNSAFE`、`FOLLOW`、`REFUSAL` 与 `publish_text(...)`。
   - 保留确定性指标校验与卡片事实提取辅助函数：`session_window`、`decimal_match`、`period_matches`、`DIMENSIONS`、`supported_claim`（移除其中 `UNSAFE.search`）、`LABELS`、`render_metrics`、`report_facts`、`public_facts`。
   - 放宽 `public_facts` 粗暴截断：取消 `items[:3]` 与 `100/120` 字符硬切（放宽至最多 `10` 条、摘要 `400` 字符），并支持 `web_search` 结果进入结构化数据卡片（含 `title`/`source_url`/`published_at`/`source_name`）。
   - 清理 `research_graph.py` 对 `UNSAFE` 的单处引用（避免 ImportError，其余 `research_graph.py` 改动留待 Wave 3B）。

3. **主聊研究工具 6→3 收敛 + 砍掉 05D 中文正则意图保安**：
   - `backend/copilot/research_tools.py` & `tool_registry.py` & `mcp_server.py`：
     - 主聊研究工具从 6 个收敛为 **3 个**（总注册工具 24→21）：
       1. `start_stock_research(symbol, objective, questions=None, focus_areas=None, depth="quick", scope=None, as_of=None, force_refresh=False, parent_report_id=None)`（支持新建或基于 `parent_report_id` 续研，服务端自动去重在途任务）
       2. `get_research_status(task_id=None, symbol=None, status=None, kind="tasks", from_date=None, to_date=None, page=1, limit=10)`（查单任务进度，或按 `kind="tasks"|"reports"` 列出任务/历史报告，吸收原 `list_research_reports`）
       3. `read_research_report(report_id, section=None, page=1, page_size=5)`（读取研报摘要/正文/指定章节）
     - 删除 `continue_research`、`cancel_research`、`list_research_reports` 工具定义（页面取消继续走 HTTP `POST /api/copilot/research/tasks/{id}/cancel`）。
     - 删除 `CANCEL_REQUEST`、`batch_receipt()`、`receipt()` 机器人回执模板。
   - `backend/copilot/research.py`：
     - 删除主聊路径上的中文正则意图/拒绝/取消/指代保安（不再返回 `{"status": "ordinary"}` 或因未提股票名/含“它的/刚才”强退 `{"status": "clarify"}`，不再因匹配“先别/不要”拦截）。
     - 保持 `POST/GET/PATCH /api/copilot/research/*` HTTP 接口完全向后兼容。
   - 更新 `agent.py` 的 `SYSTEM_PROMPT` 与工具引导，反映 3 个研究工具、`web_search` 泛化搜索与自然流式输出。

4. **测试覆盖与交付总结**：
   - 新增 `backend/tests/test_copilot_wave3a_chat.py`（全离线 mock，秒级执行）：验证静态编译 2 节点图（`agent` / `tools`，无 `synthesize`，跨轮复用意图同一 compiled graph 对象）、真逐 token 流式下发不憋整段、包含“导致/因此/买入”等词不再被拦截重写、2000+ 字长输入放行、并行只读工具流式 `tool_end`、`deadline_monotonic` 跨 `asyncio.to_thread` 传播、3 个主聊研究工具 schema 与分发、`web_search` 卡片引用提取、取消时干净终止不走 `socket.shutdown`。
   - 同步更新 `backend/tests/test_copilot_tool_registry.py`（21 个工具及新 3 研究工具校验）与 `test_copilot_p5_ticket05b.py` / `test_copilot_p5_ticket05d.py` 中已废弃断言。
   - 写入 `.planning/phases/05.5-repo-slimming/06-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零旧禁词/socket强杀/旧3工具残留核查：`rg "publish_text|UNSAFE|batch_receipt|socket\.shutdown|continue_research|cancel_research|list_research_reports" backend/copilot/`（零匹配）
2. 语法与 Lint：
   - `python -m py_compile backend/copilot/agent.py backend/copilot/api.py backend/copilot/evidence.py backend/copilot/research_tools.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/copilot/research.py backend/copilot/research_graph.py backend/tests/test_copilot_wave3a_chat.py backend/tests/test_copilot_tool_registry.py`
   - `ruff check backend/copilot/agent.py backend/copilot/api.py backend/copilot/evidence.py backend/copilot/research_tools.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/copilot/research.py backend/tests/test_copilot_wave3a_chat.py backend/tests/test_copilot_tool_registry.py`
3. 秒级定向单测（严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_wave3a_chat.py backend/tests/test_copilot_tool_registry.py > logs/w3a-unit.log 2>&1`
4. 文档门禁：`node scripts/sync-doc-toc.mjs --check > logs/w3a-docs.log 2>&1`

## Acceptance criteria

- [ ] `CopilotAgent` 静态编译 1 次 `async` 2 节点图（`agent ↔ tools`），`astream_chat` 逐 token 真流式透传，无 `synthesize` 节点、无 `nonlocal` 闭包、无 `socket.shutdown`。
- [ ] `evidence.py` 彻底移除 `UNSAFE` 禁词与 `publish_text` 憋段重写，`ChatStreamRequest.message` 上限可配且默认 20000。
- [ ] 主聊研究工具收敛为 3 个（总工具 21 个），删除 `batch_receipt`/`receipt` 与中文正则意图保安，现有 `/api/copilot/research/*` HTTP 接口保持向后兼容。
