# 02-dual-graph-pg-checkpointer — 主聊与研究双图接入 PostgreSQL Checkpointer 与 State/config 重构（Phase 6A-2）

- **所属阶段**：`.planning/phases/06-generalized-research-and-checkpointer/`（Phase 6A-2）
- **关联文档**：`docs/specs/0007-phase6-generalized-research-and-checkpointer.md`（§2.3）
- **Status**：`ready-for-agent`
- **Blocked by**：`01-chat-interrupt-queue-and-citations-only`（Phase 6A-1）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`、`docs/specs/0007-phase6-generalized-research-and-checkpointer.md`（§2.3）
- `pyproject.toml`、`backend/copilot/db.py`、`backend/copilot/service.py`
- `backend/copilot/agent.py`（`AgentState`、`_TurnRuntime`、`_build_graph` / `CopilotAgent.__init__`、`astream_chat`）
- `backend/copilot/research_graph.py`（`ResearchState`、`_Context`、编译图与 `aexecute` / `execute`）
- `backend/copilot/guardrails.py`（`ToolCallGuardrail` / `TurnToolBudget` 可序列化状态抽取）
- `backend/tests/test_copilot_wave3a_chat.py`、`backend/tests/test_copilot_wave3b_research_graph.py`、`backend/tests/test_copilot_wave4c_schema.py`

## 修改范围与负边界

- **工作树**：独立 Phase 6A 工作树（分支 `feat/p6a-dev`）
- **允许修改/新增的文件**：
  - 修改 `pyproject.toml`（新增官方依赖 `langgraph-checkpoint-postgres>=2,<4`）
  - 新增 `backend/copilot/checkpointer.py`（极薄官方 `PostgresSaver` 封装：复用单一 PG16 + 独立 schema `langgraph_ckpt` + `asyncio.to_thread` 异步兼容桥，彻底免疫 Windows `ProactorEventLoop` 崩溃）
  - 修改 `backend/copilot/agent.py`、`backend/copilot/research_graph.py`、`backend/copilot/guardrails.py`、`backend/copilot/service.py`、`backend/copilot/research.py`（传入 checkpointer 与 `thread_id=str(task["id"])`）
  - 新增 `backend/tests/test_copilot_p6a2_checkpointer.py`；按需微调 `test_copilot_wave3a_chat.py` / `test_copilot_wave3b_research_graph.py` / `test_copilot_wave4c_schema.py`
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`
  - 严禁修改 `backend/copilot/memory_store.py` 或创建记忆双时间戳迁移（留待 6A-3）
  - 严禁新增 `plan` 节点或 3 个 Skill（留待 Phase 6B）
  - 严禁将 Checkpointer 4 张内部表写入业务 `public` / 测试业务 schema（必须隔离在独立 schema，默认 `langgraph_ckpt` 或按 `COPILOT_CHECKPOINT_SCHEMA` 可配，且测试隔离 schema 下同样隔离干净，保证业务 schema 精确维持 14 张核心表！）
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **接入官方 `langgraph-checkpoint-postgres`（`pyproject.toml` + `backend/copilot/checkpointer.py`）**：
   - 在 `pyproject.toml` 添加 `langgraph-checkpoint-postgres>=2,<4`，并在本地环境执行 `pip install "langgraph-checkpoint-postgres>=2,<4"` 确认安装成功；
   - 新增极简 `backend/copilot/checkpointer.py`（~80–120 行）：
     - 使用官方 `langgraph.checkpoint.postgres.PostgresSaver` + `psycopg_pool.ConnectionPool` 连接同一 PostgreSQL 16；
     - **独立 schema 隔离**：默认使用同库独立 schema（例如从业务 `search_path` 派生或 `COPILOT_CHECKPOINT_SCHEMA`，默认 `langgraph_ckpt`；当测试使用临时业务 schema `copilot_test_<hex>` 时自动使用 `<business_schema>_ckpt` 或通过 `CREATE SCHEMA IF NOT EXISTS` 创建并随连接隔离，不污染业务 schema 的 14 张核心表，也不在并行测试间互相干扰！）；
     - **Windows `ProactorEventLoop` 免疫桥接**：`PostgresSaver` 同步调用稳定支持 Windows & Linux，在 `AsyncCompatiblePostgresSaver` 薄子类中将 LangGraph `astream`/`ainvoke` 调用的异步方法（`aget_tuple`、`alist`、`aput`、`aput_writes`、`adelete_thread`）通过 `asyncio.to_thread` 委托给官方同步 `PostgresSaver` 对应方法（注意先核实已安装版本 `PostgresSaver` 是否已自带或需覆盖 `a*` 方法）；
     - 提供 `setup()`（幂等初始化）、`delete_thread(thread_id)`（单轮结束清理主聊检查点）与 `close()`（随 `CopilotService.close()` 干净释放连接池）；
     - 支持离线/无 DB 测试环境（如传入 `None` 或内存 `InMemorySaver` 回退），确保纯离线单测零 PG 依赖也能跑通。

2. **主聊图按“断电重启测试法”重构 `State` 与 `config`（`backend/copilot/agent.py` + `guardrails.py`）**：
   - **迁入 `AgentState`（100% 可 `json.dumps` 序列化，必须通过 `json.dumps` 检查）**：
     - `messages`、`pending_tool_calls`、`citations`、`research`、`step`、`mode`、`final_reasoning`；
     - 从 `_TurnRuntime` 迁入的可变执行态：`tool_calls_count: int`、`call_fingerprints: dict[str, int]`（替代 `ToolCallGuardrail` 内部私有计数状态）、`remaining_tool_budget: int`（或 `tool_budget_used: int`）、`turn_usage: dict[str, Any]`、`transient_attempts: int`、`consecutive_bad_batches: int`、`applied_mask_seq: int`、`calibration: float`；
   - **保留在 `config["configurable"]["runtime"]`（仅不可序列化/进程级句柄）**：
     - `turn`（或仅传不可变标识）、`control`、`llm`、`tool_schemas`、`execution_context`、`expires_at`、`run_sync`；
   - **明确与 `chat_entry` 边界防双写打架**：
     - `chat_entry` 继续是 UI 展示、Dreaming 整理与历史检索的唯一真相源；
     - 主聊编译图绑定 `checkpointer`，单轮执行时传入 `config={"configurable": {"thread_id": f"chat:{turn.turn_id}", "runtime": rt}, "recursion_limit": ...}`；
     - 单轮正常/异常结束后（`finally` 中）异步清理该轮临时检查点 `delete_thread(f"chat:{turn.turn_id}")`（可选经 `COPILOT_CHECKPOINT_KEEP_CHAT_THREADS=1` 保留用于调试），防止主聊检查点无限膨胀并与 `chat_entry` 双写漂移。

3. **研究图接入 Checkpointer 支持真断点续跑（`backend/copilot/research_graph.py` + `research.py`）**：
   - 核实 `ResearchState` 所有字段均为纯 JSON 可序列化类型（如 `run` 仅存轻量标量/dict，不含不可序列化对象；将 `_Context` 中可变的 `completed: list[str]` 与 `steps_left: int | None` 迁入 `ResearchState`，`_Context` 仅保留 `engine`、`task`、`llm`、`max_rounds`、`deadline`、`call`）；
   - 研究图绑定 `checkpointer`，执行时传入 `config={"configurable": {"thread_id": f"research:{task['id']}", "ctx": ctx}}`；
   - **真实断点续跑与不重复发布**：当研究任务在 `gather` 或 `reflect` 节点中断后以同一 `task_id`（相同 `thread_id`）重启执行时，LangGraph 自动从 PostgreSQL Checkpointer 读取最近完成节点状态恢复（若 `thread_id` 已有 checkpoint 且未完成，调用 `ainvoke(None, config)` 续跑；若已发过报告则跳过不重复发布），同时结合 `background_task.steps_json` 保持幂等；任务终态成功后按需保留或清理（默认保留供排查，重试产生新 `task_id` 自然使用新 `thread_id`）。

4. **测试覆盖与交付总结**：
   - 新增 `backend/tests/test_copilot_p6a2_checkpointer.py`：
     - 断言主聊与研究图 `State` 全部字段严格可 `json.dumps` 序列化；
     - 真实 PG16 集成测试：验证独立 schema 隔离（业务 schema 依然精确 14 张核心表，Checkpointer 4 表位于独立 `*_ckpt` schema）；
     - 真实 PG16 断点续跑测试：模拟研究图在 `gather` 完成后、`reflect` 抛异常中断 → 再次用相同 `task_id` 恢复执行，验证 **`gather` 未重复执行、直接从 `reflect → report` 续跑并只发布 1 份 `research_report`**；
     - 真实 PG16 主聊测试：验证主聊走 Checkpointer 正常逐 token 流式输出、`State` 记录 `tool_calls_count`/`call_fingerprints`/`turn_usage`，结束后临时 `chat:<turn_id>` 检查点被干净清理且 `chat_entry` 零双写重复。
   - 写入 `.planning/phases/06-generalized-research-and-checkpointer/02-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 语法与 Lint：
   - `python -m py_compile backend/copilot/checkpointer.py backend/copilot/agent.py backend/copilot/research_graph.py backend/copilot/guardrails.py backend/copilot/service.py backend/copilot/research.py backend/tests/test_copilot_p6a2_checkpointer.py`
   - `ruff check backend/copilot/checkpointer.py backend/copilot/agent.py backend/copilot/research_graph.py backend/copilot/guardrails.py backend/copilot/service.py backend/copilot/research.py backend/tests/test_copilot_p6a2_checkpointer.py`
2. 真实 PG16 定向单测（`DATABASE_URL`）：
   - `$env:DATABASE_URL="postgresql://copilot:copilot@127.0.0.1:5432/copilot"; python -m pytest -q backend/tests/test_copilot_p6a2_checkpointer.py backend/tests/test_copilot_wave3a_chat.py backend/tests/test_copilot_wave3b_research_graph.py backend/tests/test_copilot_wave4c_schema.py > logs/p6a2-unit.log 2>&1`

## Acceptance criteria

- [ ] `pyproject.toml` 接入官方 `langgraph-checkpoint-postgres`，同步 `PostgresSaver` + `asyncio.to_thread` 桥接在 Windows 与 Linux 均零事件循环冲突，Checkpointer 内部表隔离在独立 schema。
- [ ] 主聊与研究图严格按断电重启法则拆分 `State`（100% JSON 可序列化）与 `config`（仅不可序列化句柄），且 `chat_entry` 与主聊检查点零双写打架。
- [ ] 真实 PG16 实测研究图崩溃中断后可从上一节点续跑且不重复发布报告。
