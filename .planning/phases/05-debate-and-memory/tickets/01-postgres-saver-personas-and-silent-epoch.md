# 01-postgres-saver-personas-and-silent-epoch — Ticket 01R：单表 `chat_entry` 事件日志、无状态 LangGraph 1.x 与预算驱动翻页

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`None`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L44–L104`、`L129–L165`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，重点切片 `L17–L29`、`L79–L85`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L12–L34`）、`docs/DATABASE.md`（`L12–L44`）

## 并行隔离边界

- **工作树 / 分支**：基线 `main`；新分支 `feat/05-01r-chat-entry-runtime`
- **独占 / 共享文件**：独占 `pyproject.toml`（`langgraph>=1.0,<2`、`langgraph-checkpoint-sqlite>=3.0,<4`、`psycopg-pool>=3.2,<4`，**不引入 `langgraph-checkpoint-postgres`**）、迁移 `005_copilot_p5_runtime.sql`（单权威表 `chat_entry`）、`backend/copilot/chat_store.py`（事件日志与上下文构建器）、以及同步更新 Phase 4 既有 3 处迁移文件列表断言
- **端口 / 测试库隔离**：集成测试复用本地 PG16 与双 Redis 容器，每个用例创建独立临时 PostgreSQL schema（`DROP SCHEMA ... CASCADE` 清理）与独立 Redis DB 索引

## What to build

按 2026-12-18 双模型交叉验证定稿的 **P3 改进版**，用 PostgreSQL 单表 Append-Only 事件日志 `chat_entry` + 无状态 `LangGraph 1.x` 主图取代双写 Checkpointer 架构，建立单主窗无限滚动与预算驱动无感翻页底座：

1. **依赖升级与连接池单例（`pyproject.toml`、`db.py`、`service.py`）**：
   - 升级 `langgraph>=1.0,<2`、`langgraph-checkpoint-sqlite>=3.0,<4`，新增 `psycopg-pool>=3.2,<4`（**不引入 `langgraph-checkpoint-postgres`**）；
   - `CopilotDatabase` 维护单例 `psycopg_pool.ConnectionPool`（`dict_row`，保留测试独立 `search_path` 连接参数），在 `CopilotService.close()` 统一关闭。
2. **PostgreSQL 迁移 `005_copilot_p5_runtime.sql`（单一权威表 `chat_entry`）**：
   - 建表 `chat_entry`：`id` UUID PK、`conversation_id`、`seq` BIGINT、`turn_id`、`request_id`、`entry_type`（`user_message` / `assistant_tool_call` / `tool_result` / `assistant_final` / `turn_failed` / `handoff` / `mask_cursor`）、`role`（`user` / `assistant` / `tool` / `system_event`）、`content`、`payload_json` JSONB、`usage_json` JSONB、`created_at`、`fts_tsv` 存储生成列；
   - 建立 `UNIQUE (conversation_id, seq)`、部分唯一索引 `UNIQUE (conversation_id, request_id) WHERE request_id IS NOT NULL`、`(conversation_id, entry_type, seq DESC)`、`(conversation_id, turn_id, seq)` 与 `GIN (fts_tsv)`；
   - 同步更新 `backend/tests/test_copilot_p4_wave1.py`、`backend/tests/test_copilot_p4_wave2.py` 中硬编码迁移文件列表至 `004` 的 3 处断言，确保全仓迁移测试 100% 全绿。
3. **事件持久化与 `seq` 并发锁（`backend/copilot/chat_store.py`）**：
   - 写入事件在事务内先拿会话级 `pg_advisory_xact_lock(hashtextextended('copilot:conv:' || conversation_id, 0))` 再分配严格递增 `seq`，杜绝并发写冲突；
   - 支持请求幂等：同一 `conversation_id` 重复提交已存在的 `request_id` 时返回显式幂等冲突（`409 DUPLICATE_REQUEST` 附带既有 `turn_id`）；
   - 持久化粒度仅落盘 `user_message`（含创建时冻结的 `payload_json["model_content"]` 带上海时间戳）、`assistant_tool_call`（保 `tool_calls` 与 `reasoning_content`）、`tool_result`、`assistant_final`（与 `card`/`symbol`/`headline`/`reasoning_content`/`usage_json` 单事务原子落盘）、`turn_failed`、`handoff`（不逐 Token 写库）；
   - `list_messages(conversation_id, *, limit=50, before_seq=None)` 按 `seq` 游标分页、时间正序返回跨 Epoch 可见用户提问与助手回答/卡片（过滤内部协议事件），返回 `epoch_seq`、`latest_seq`、`has_more`、`next_before_seq`、`projected_input_tokens`、`items`。
4. **上下文构建器、协议保真与预算驱动翻页（`chat_store.py`、`agent.py`、`mcp_server.py`、`api.py`）**：
   - `CopilotAgent` 保留无状态 `LangGraph StateGraph` 执行（不挂 Checkpointer）；`mcp_server.py` 递归稳定排序工具 Schema 键序；
   - 上下文构建器从最新 `handoff` 起向后加载，严格冻结每轮历史 `model_content`（不修改/移除历史时间戳），同段完整回传 `reasoning_content` 与 `tool_calls` 协议组；
   - 预算驱动翻页（可配环境变量 + 可注入测试时钟 `now_fn`）：仅在无未闭合活跃轮次的完整 Turn 边界检查——满足 `projected_input_tokens >= COPILOT_EPOCH_MAX_TOKENS(60000)` **OR**（`idle_hours >= COPILOT_EPOCH_IDLE_HOURS(4)` **AND** `projected_input_tokens >= COPILOT_EPOCH_IDLE_MIN_TOKENS(20000)`）时写入 `handoff` 事件；同时暴露独立硬预算校验函数 `input_tokens + reserved_output + safety_margin <= model_context_limit`；
   - 新版确定性 Structured Handoff（`schema_version: 1`, `source_seq_end`, `focus_symbols`, `confirmed_facts`, `active_hypotheses`, `invalidation_conditions`, `open_questions`, `evidence_refs`, 受 `COPILOT_EPOCH_KEEP_RECENT_TURNS=2` 与 `COPILOT_HANDOFF_RECENT_MAX_CHARS=2400` 限制的 `recent_exchanges`, `as_of`），在新段以非指令权限的普通背景摘录 `user` 消息注入（不发第二条 `system` 消息，不伪造剥离协议字段的原生 `assistant` 消息）；
   - `_DeepSeekChatClient`（同步/流式）完整透传 `reasoning_content` 并记录 `usage_json`（`prompt_tokens`、`prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`、`completion_tokens`、`ttft_ms`）；
   - HTTP 接口：`POST /api/copilot/chat/stream`（`conversation_id` / `session_id` / `request_id` 校验 `1..255` 无 NUL，非法 `400`，重复 `request_id` 返回 `409 DUPLICATE_REQUEST`，`agent_start` 含 `run_id`/`session_id`/`conversation_id`/`turn_id`/`epoch_seq`/`epoch_rotated`，`done` 含 `usage`）与 `GET /api/copilot/conversations/{conversation_id}/messages?limit=50&before_seq=...`。

## Acceptance criteria

- [ ] **场景 1（单表多轮延续、前缀冻结与协议保真）**：向同一 `conversation_id` 连续发送两轮请求，验证第 2 轮发往 LLM 的消息历史里第 1 轮 `model_content`（含冻结时间戳）逐字节不变、无重复 `system`、同段 `reasoning_content` 与 `tool_calls` 原样回传、第 2 轮卡片证据不串第 1 轮；同 `request_id` 重复提交返回 `409 (DUPLICATE_REQUEST)`。
- [ ] **场景 2（预算驱动翻页与 Structured Handoff 边界）**：验证 ① `idle >= 4h` 但 `projected_input_tokens < 20K` 时**不误翻页**；② `idle >= 4h` 且 `>= 20K` 时翻页；③ `>= 60K` 时翻页；④ 存在未闭合活跃轮次时不翻页；翻页后新段仅 1 条 `system` 消息，Structured Handoff 含完整结构化字段与受预算约束的 `recent_exchanges` 且作为普通历史背景数据注入（不伪造原生 `assistant` 消息）。
- [ ] **场景 3（`seq` 游标分页、并发安全与 `usage_json` 观测）**：跨 Epoch 调用 `GET /api/copilot/conversations/{conversation_id}/messages` 支持 `limit` 与 `before_seq` 向前分页并按 `seq` 正序返回可见消息（不泄露内部 `handoff`/`tool_result`）；并发写入同一 `conversation_id` 无 `seq` 冲突；`usage_json` 正确记录 `prompt_tokens`、`prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`、`completion_tokens` 与 `ttft_ms`。
- [ ] **场景 4（向后兼容、迁移双模式与全仓回归）**：空库建表与 `001..004 -> 005` 增量升级双模式通过；传旧 `session_id` 或不传（默认 `"main"`）兼容；超 255 字符或非法参数返回 `400`；全仓 `pytest backend/tests/`（含旧 `backend/agent/` 与 Phase 4 全部测试）在 `langgraph 1.x` 下 100% 全绿通过。
