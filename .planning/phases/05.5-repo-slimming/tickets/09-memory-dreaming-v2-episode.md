# 09-memory-dreaming-v2-episode — 备忘录式记忆 2+1 + 缓存友好型 Dreaming v2 + Episode 混合回忆（Wave 4A）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`（Wave 4A）
- **关联文档**：`.planning/backlog/ticket03-memory-simplification.md`、`docs/DATABASE.md`
- **Status**：`ready-for-agent`
- **Blocked by**：无（基线分支 `refactor/p5.5-wave4-slimming`）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`、`.planning/backlog/ticket03-memory-simplification.md`
- `backend/copilot/memory_store.py`、`backend/copilot/memory_recovery.py`、`backend/copilot/chat_store.py`
- `backend/copilot/embeddings.py`、`backend/copilot/reranker.py`、`backend/copilot/service.py`
- `backend/copilot/api.py`（仅 `/memory*` 端点）、`backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`、`backend/copilot/agent.py`（仅 memory/history 工具提示段）
- `backend/copilot/migrations/006_personal_memory.sql`、`backend/copilot/migrations/007b_memory_amendment_candidates.sql`

## 修改范围与负边界

- **工作树**：独立 Wave 4 工作树（分支 `refactor/p5.5-wave4-slimming`）
- **允许修改/新增/删除的文件**：
  - 新增 `backend/copilot/migrations/012_wave4_schema_slimming.sql`（本切片先写入 **Section 1: Memory 2+1 + `kv_cache` + 删除记忆审计/快照旧表**，后续 4B/4C 追加其余段落）
  - 修改 `backend/copilot/memory_store.py`、`backend/copilot/chat_store.py`、`backend/copilot/service.py`、`backend/copilot/api.py`（仅 `/memory*` 端点）、`backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`、`backend/copilot/agent.py`（仅 `SYSTEM_PROMPT` 与工具描述）
  - 删除 `backend/copilot/memory_recovery.py`（并清理全部引用）
  - 新增 `backend/tests/test_copilot_wave4a_memory.py`；同步瘦身/更新 `backend/tests/test_copilot_p5_ticket03.py`、`backend/tests/test_copilot_p5_ticket03b.py`、`backend/tests/test_copilot_tool_registry.py`、`backend/tests/test_copilot_p5_ticket02.py` 中与已删除机制绑定的旧断言
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`
  - 严禁修改 `backend/copilot/proactive.py`、`backend/copilot/goals.py`、`backend/copilot/notifications.py`（留待 Wave 4B）
  - 严禁修改 `backend/copilot/research.py`、`backend/copilot/research_graph.py`、`backend/copilot/research_budget.py`、`backend/copilot/tasks.py`、`backend/copilot/runs.py`（留待 Wave 4C；`chat_store.py` 中暂保留对 `goals` 的已有调用待 4B 清理）
  - 严禁修改 `backend/copilot/embeddings.py`、`backend/copilot/reranker.py`、`backend/copilot/announcement_chunks.py`（直接复用，不改其公共契约）
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **前向迁移 `backend/copilot/migrations/012_wave4_schema_slimming.sql`（Section 1：Memory 2+1 与 `kv_cache`）**：
   - 创建极简通用键值表 `kv_cache`（`key TEXT PRIMARY KEY, value_json JSONB NOT NULL DEFAULT '{}'::jsonb, expires_at TIMESTAMPTZ, updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`），用于存放 Dreaming 水位与草稿（key=`dreaming:cursor:<conversation_id>`）及后续跨重启轻缓存。
   - 演进 `memory_document` 表为 **2+1 备忘录结构**（`profile` / `core` / `episode`）：
     - 先将存量 `kind='daily'` 迁移为 `kind='episode'`，将存量 `status='candidate'` 迁为 `'confirmed'`（或清理 `rejected`/`applied`/`forgotten` 非活跃行），更新 `kind` 检查约束允许 `('profile', 'core', 'episode')`、去掉 `kind <> 'daily' OR day_date IS NOT NULL` 约束；
     - 增加列：`prev_content TEXT`（支持单步撤销）、`seq_ranges JSONB NOT NULL DEFAULT '[]'::jsonb`（紧凑区间如 `[[10, 18]]`）、`embedding vector(1024)`（可空，仅对 `episode` 计算向量；加 HNSW 或 IVFFlat/常规索引，注意空表兼容）。
   - 删除 3 张已退役记忆旧表：`DROP TABLE IF EXISTS memory_revision CASCADE;`、`DROP TABLE IF EXISTS epoch_memory_snapshot CASCADE;`、`DROP TABLE IF EXISTS memory_consolidation_cursor CASCADE;`（如存量 `memory_consolidation_cursor` 有数据，删除前先迁移到 `kv_cache`）。

2. **`backend/copilot/memory_store.py` 彻底瘦身 + Dreaming v2 + Episode 混合检索（删除 `memory_recovery.py`）**：
   - **砍掉全部金融审计重壳**：彻底删除 `SENSITIVE` 正则黑名单、`LOW_RISK` 白名单、候选审批流（`merge_preview` / `confirm` / `reject` / `_retire` / `_base` / `base_memory_id`）、双版本乐观锁强制冲突、`memory_revision` 写入、`delta()` 变更通知游标、`epoch_memory_snapshot` 冻结表、以及全网遗忘子串打码（`revoked()` / `redact()` / `revoked_turns()` / `filter_rows()` / `filter_handoff()`）。
   - **备忘录式 2+1 读写**：
     - 用户和 Agent 创建/更新 `profile` / `core` / `episode` **直接生效**（`status='confirmed'`）；`profile` 保持唯一（再次写入 `profile` 直接覆盖更新旧 `profile` 并将旧正文写入 `prev_content`）；
     - 更新任意记忆时保留上一版内容到 `prev_content`，提供 `undo(memory_id, owner)` 交换恢复 `prev_content`（单步撤销）；
     - 删除/遗忘直接硬删该条记录（或物理 `DELETE`），不再维护墓碑与全网打码；
     - 提供 `active_memory_context(conn, owner)` 读取当前生效 `profile` + 预算内 `core` 条目（供新篇章首条系统/上下文注入，替代原 `epoch_memory_snapshot` 查表）。
   - **缓存友好型 Dreaming v2**：
     - 水位与草稿读写 `kv_cache`（key=`dreaming:cursor:<conversation_id>`，包含 `last_processed_seq`、`handoff_draft_json`、`consecutive_failures`、`last_run_status`、`last_error`）；**任何 LLM 超时/JSON 非法/校验失败均绝不推进 `last_processed_seq`**；
     - 触发时机解耦：
       - 非 `force` 模式下，检查上次闭合回合时间距今是否 >= `COPILOT_DREAMING_IDLE_MINUTES`（默认 `30` 分钟）且累计新增闭合回合 >= `COPILOT_DREAMING_MIN_NEW_TURNS`（默认 `4`），或者当前篇章估算 token >= `COPILOT_EPOCH_MAX_TOKENS * COPILOT_DREAMING_TRIGGER_RATIO`（默认 `60000 * 0.75`）提前预热 1 次；
       - 保留进程内单飞锁与冷却退避。
     - 单次完整输入给 `dreaming_llm`：
       - `prior_handoff_draft`（上一版完整交接稿）+ `existing_memories`（当前全部 `profile` 与 `core`，带 `id`/`kind`/`title`/`content`）+ `turns`（本次新增闭合回合，含 `seq`/`role`/`content`）+ `epoch_seq`；
     - 清晰三项结构化产出（同时平滑兼容测试 mock 简化输出）：
       1. `handoff_draft`（字符串或含 `summary` 的对象）：模型结合 `prior_handoff_draft` 直接重写一份干净完整的续聊交接稿覆盖旧稿（**彻底删除 600 字机械拼接 `combine_summary()`**，可配 `COPILOT_HANDOFF_SUMMARY_MAX_CHARS` 默认 `2400`）；
       2. `profile_core_ops`（列表，每项 `op: "add"|"update"|"delete"`、`kind: "profile"|"core"`、`memory_id`（update/delete 时）、`title`、`content`、`category`）：对照旧记忆去重消冲突，直接生效；
       3. `episodes`（列表，每项 `title`、`content`、`seq_ranges: [[start_seq, end_seq], ...]`、`category`、`day_date`）：仅沉淀有长期回忆价值的深度讨论/决策卡，普通查股价闲聊不生成；校验 `seq_ranges` 为合法闭区间正整数对，禁止跨天硬合并为单一长区间；仅对新写入的 `Episode` 调用 `embed_literals(self.embeddings, ...)` 写入 `memory_document.embedding`（未配 `EMBEDDING_API_KEY` 时静默为 `NULL`）。
   - **两级混合回忆 `search(...)`**：
     - 复用 `embeddings.py`（`embed_literals`）与 `reranker.py`（`reranker.rerank`）；
     - 在 `service.py` 中独立初始化记忆专用 `memory_embeddings`（只要配了 `EMBEDDING_API_KEY` 或注入了 `embeddings` 就启用，**不再依赖 `COPILOT_ANNOUNCEMENT_RAG_ENABLED=1`**）；
     - 当 `query` 非空时：若 `memory_embeddings` 可用且库内存在非空 `embedding`，合并 **pgvector 余弦 Top-K + PostgreSQL FTS/子串 Top-K**（RRF 或并集去重），如 `reranker` 可用则重排后截取 `limit`；无 `embedding`/未配 Key 时自动无缝回退 **PostgreSQL FTS + 子串 + 时间倒序**；返回每条包含 `seq_ranges`、`prev_content`（或 `can_undo`）。

3. **`backend/copilot/chat_store.py` 翻页时机与历史直搜两处微修**：
   - 清理 `chat_store.py` 中全部 `revoked`/`redact`/`_expired_personal_results`/`filter_rows`/`filter_handoff`/`memory.delta`/`memory_revocation_count` 胶水；
   - 主对话翻页时机（`begin_turn` 中 `rotated`）：
     - 仅在 **硬上限** `tokens >= COPILOT_EPOCH_MAX_TOKENS`（默认 `60000`），或 **缓存冷了再翻页** `idle_hours >= COPILOT_EPOCH_IDLE_HOURS`（默认 `2`，支持小数如 `2.0`）且 `tokens >= COPILOT_EPOCH_IDLE_MIN_TOKENS`（默认 `15000`）时触发；
     - 翻页时直接零延迟吃下 `kv_cache` 中预热好的 `handoff_draft`（有未覆盖尾部时追加简要回退摘要，不再 600 字硬截断），并注入最新 `active_memory_context`（`profile` + `core`）。
   - **确定性直搜与二级溯源微修**：
     - `read_history(...)` 新增闭区间参数 `start_seq: int | None = None`、`end_seq: int | None = None` 与 `turn_id: str | None = None`（精确按 `turn_id` 或闭区间 `seq >= start_seq AND seq <= end_seq` 返回，兼容保留 `after_seq`/`before_seq`）；
     - `search_history(...)` 返回的每条 item 补上 `seq` 字段（命中消息序号），可直接衔接 `read_history(start_seq=..., end_seq=...)` 上下翻读。

4. **API & 工具注册同步更新**：
   - `backend/copilot/api.py`：保留 `GET /memory`、`POST /memory`、`PATCH /memory/{memory_id}`、`DELETE /memory/{memory_id}`（兼容 `POST /memory/{memory_id}/forget`）、新增 `POST /memory/{memory_id}/undo`、保留 `POST /memory/dreaming/run`；移除 `/memory/{memory_id}/merge-preview`、`/confirm`、`/reject`。
   - `backend/copilot/tool_registry.py` & `mcp_server.py`：
     - `MemoryKind = Literal["profile", "core", "episode"]`；
     - `MemorySearch` 工具描述明确 **“摘要够用即停；仅当用户追问具体原话、反驳细节或摘要缺少精确数字时，再按返回的 `seq_ranges` 调用 `read_chat_history` 展开原文”**；
     - `ReadChatHistory` 参数补齐 `start_seq`、`end_seq`、`turn_id`；
     - 更新 `agent.py` 中 `SYSTEM_PROMPT` 对应记忆与历史回溯指引。

5. **测试与交付总结**：
   - 新增 `backend/tests/test_copilot_wave4a_memory.py`（全离线 mock + 独立 PG 测试）：覆盖 2+1 备忘录直写/含敏感词“持仓/仓位/亏损/风控”直接生效/单步撤销/删除；Dreaming v2 空闲 30m 防抖 & 75% 预热、失败不推水位线、重写完整 Handoff（无 600 字截断）、`profile_core_ops` 增改删去重、`episodes` 写入与 `seq_ranges` 校验；Episode 混合检索（mock 向量 + rerank 及无 Key 回退 FTS）；翻页条件（60k 硬顶 / 2h+15k 冷缓存翻页）；`read_chat_history` 闭区间含首尾 & `turn_id` 精确读；`search_chat_history` 返回 `seq`。
   - 同步精简/更新 `test_copilot_p5_ticket03.py`、`test_copilot_p5_ticket03b.py`、`test_copilot_tool_registry.py`、`test_copilot_p5_ticket02.py`。
   - 写入 `.planning/phases/05.5-repo-slimming/09-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零旧记忆重壳残留核查：`Select-String -Path backend/copilot/*.py -Pattern "memory_recovery|memory_revision|epoch_memory_snapshot|memory_consolidation_cursor|combine_summary|merge_preview|SENSITIVE"`（零匹配）
2. 语法与 Lint：
   - `python -m py_compile backend/copilot/memory_store.py backend/copilot/chat_store.py backend/copilot/service.py backend/copilot/api.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/copilot/agent.py backend/tests/test_copilot_wave4a_memory.py`
   - `ruff check backend/copilot/memory_store.py backend/copilot/chat_store.py backend/copilot/service.py backend/copilot/api.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/copilot/agent.py backend/tests/test_copilot_wave4a_memory.py backend/tests/test_copilot_tool_registry.py`
3. 秒级定向单测（严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_wave4a_memory.py backend/tests/test_copilot_tool_registry.py backend/tests/test_copilot_p5_ticket03.py backend/tests/test_copilot_p5_ticket03b.py backend/tests/test_copilot_p5_ticket02.py > logs/w4a-unit.log 2>&1`

## Acceptance criteria

- [ ] 彻底移除 `SENSITIVE` 黑名单、候选审批流、全网遗忘打码、`memory_recovery.py` 及 3 张记忆冗余旧表，落盘 `012` 迁移 Section 1 + `kv_cache`。
- [ ] Dreaming v2 实现空闲防抖/75% 预热、完整重写 `handoff_draft`、`profile_core_ops` 增改删、高价值 `Episode`（含 `seq_ranges`）向量化与混合回忆（无 Key 无缝回退 FTS）。
- [ ] `read_chat_history` 支持 `start_seq`/`end_seq` 闭区间与 `turn_id` 精确读，`search_chat_history` 返回 `seq`。
