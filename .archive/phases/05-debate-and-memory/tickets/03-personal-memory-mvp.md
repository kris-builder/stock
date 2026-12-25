# 03-personal-memory-mvp — Personal Memory 分层记忆、冻结快照与后台 Dreaming 整理

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`done`（五项选型 A + 外部交叉审查 P0 1–4 / P1 5–9 边界已实现并通过 `gemini-helium` 独立审查与全量回归）
- **Blocked by**：`02-artifact-and-history-retrieval`（PR #24 已合入 `main`）

## 必读文档指针

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L33–L40`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，重点切片 `L17–L29`、`L79–L85`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L13–L49`）、`docs/DATABASE.md`（`L12–L44`）
- **一手参考源码**：
  - `reference/repos/deer-flow/backend/packages/harness/deerflow/agents/memory/tools.py`（`L31–L185`）
  - `reference/repos/deer-flow/backend/packages/harness/deerflow/agents/memory/manager.py`（`L112–L160`）
  - `reference/repos/deer-flow/backend/packages/harness/deerflow/agents/memory/judging.py`（`L30–L98`）

## 并行隔离边界与负边界

- **工作分支**：基于 `main` 的 `feat/05-03-personal-memory-mvp`
- **允许修改/新增范围**：
  - NEW：`backend/copilot/migrations/006_personal_memory.sql`、`backend/copilot/memory_store.py`、`backend/tests/test_copilot_p5_ticket03.py`、`.planning/phases/05-debate-and-memory/03-SUMMARY.md`
  - EDIT：`backend/copilot/chat_store.py`、`backend/copilot/mcp_server.py`、`backend/copilot/guardrails.py`、`backend/copilot/agent.py`、`backend/copilot/api.py`、`backend/copilot/service.py`
  - 既有测试兼容微调（仅同步工具数量 9→13 与迁移清单追加 `006_personal_memory.sql`）：`backend/tests/test_copilot_p4_wave1.py` / `wave2.py` / `wave3.py`、`backend/tests/test_copilot_p5_ticket01r.py`
- **严格负边界**：
  - 保持四张新表方案，严禁修改 `001–005` 历史迁移脚本；严禁新增 `007+` 业务表；
  - 严禁提前开发 Ticket 04（`Goals`、通用定时/事件后台任务调度器、`RunRegistry`）、Ticket 05（Sub-Agent/辩论）或复杂记忆图谱；
  - 严禁 `UPDATE`/`DELETE` `chat_entry` 既有行；严禁在任何 LLM 工具 Schema 中暴露 `owner_id` 或 `conversation_id`；
  - 严禁发第二条 `role="system"` 消息；保持 `usage_json`/`done.usage` 与 `handoff v2` 既有精确键集兼容。

## 已锁定技术选型（5 组均采方案 A）与 P0/P1 修订边界

### 1. PG 迁移 `006_personal_memory.sql`（4 张新表，统一 `copilot_uuidv7()` 主键）

1. **`memory_document`**：`id UUID PRIMARY KEY DEFAULT copilot_uuidv7()`、`owner_id TEXT NOT NULL DEFAULT 'default'`、`kind ('profile'|'core'|'daily')`、`status ('confirmed'|'candidate'|'forgotten')`、`category TEXT NOT NULL DEFAULT 'general'`、`title TEXT NOT NULL DEFAULT ''`、`content TEXT NOT NULL`、`content_hash TEXT NOT NULL`、`day_date DATE`（`kind='daily'` 必填）、`source_conversation_id TEXT`、`source_entry_id UUID`、`source_channel ('user'|'agent'|'dreaming')`、`version INTEGER NOT NULL DEFAULT 1`、`forgotten_at TIMESTAMPTZ`、`created_at`、`updated_at`、`fts_tsv`（`GIN`）；部分唯一索引 `UNIQUE(owner_id) WHERE kind='profile' AND status='confirmed'`。
2. **`memory_revision`**（纯追加演进记录）：`id UUIDv7`、`memory_id`、`version`、`action ('create'|'update'|'confirm'|'forget')`、`actor ('user'|'agent'|'dreaming')`、`prev_status`、`new_status`、`prev_content`、`new_content`、`reason`、`source_entry_id`、`created_at`，`UNIQUE(memory_id, version)`。
3. **`memory_consolidation_cursor`**：`id UUIDv7`、`conversation_id TEXT NOT NULL UNIQUE`、`last_processed_seq BIGINT NOT NULL DEFAULT 0`、`cursor_version INTEGER NOT NULL DEFAULT 1`、`handoff_draft_json JSONB NOT NULL DEFAULT '{}'::jsonb`（结构：`{epoch_seq, source_seq_start, source_seq_end, summary, version, generated_at}`）、`last_notified_revision_id UUID`、`last_run_status TEXT NOT NULL DEFAULT 'idle'`、`last_error TEXT`、`consecutive_failures INTEGER NOT NULL DEFAULT 0`、`updated_at`。
4. **`epoch_memory_snapshot`**：`id UUIDv7`、`conversation_id`、`epoch_seq`、`owner_id`、`snapshot_json JSONB`（`{profile, core_items, omitted_core_count, active_goals, token_count, frozen_at}`，记录每条快照条目的 `memory_id` 以便遗忘即时净化）、`created_at`，`UNIQUE(conversation_id, epoch_seq)`。

### 2. 双写入通道、读写执行分离与低风险白名单（P0-2 / P0-3 / P1-5 / P1-7）

- **读写工具分层与串行执行（P0-2）**：
  - `guardrails.py` 拆分 `READ_ONLY_TOOLS`（原 9 只 + `memory_search` = 10 只）与 `MEMORY_WRITE_TOOLS`（`memory_write`、`memory_update`、`memory_forget` = 3 只）。
  - `agent.py` `execute_tools` Phase 2：**纯读批次保持并行 `ThreadPoolExecutor`；只要批次含任意写工具，整批严格按原 `tool_call_id` 顺序串行执行**。
  - 写操作幂等：HTTP 写接口（`POST`/`PATCH`/`confirm`/`forget`）支持 `Idempotency-Key`（复用 `operation_receipt`，摘要冲突返回 `409 IDEMPOTENCY_CONFLICT`）；Agent 写工具按 `(conversation_id, turn_id, tool_call_id)` 幂等及同指纹去重。
  - **强制版本校验（P0-2）**：`memory_update`、`memory_forget` 及 HTTP `PATCH` / `confirm` / `forget` 均强制校验 `expected_version`（冲突返回 `409 VERSION_CONFLICT`）。
- **低风险自动生效白名单（P1-5）**：
  - 允许自动 `confirmed` 的低风险类别白名单：`communication_style`、`format_preference`、`workflow_preference`（须 `source_channel='agent'` + 明确用户原话依据 `basis='explicit_user_statement'` + 存在 `source_entry_id` + 未命中敏感规则）及 `kind='daily'`（不入冻结前缀）。
  - 凡敏感类别（`risk_tolerance`、`position_rule`、`investment_mandate`、`financial_situation`、`leverage`、`personal_identity` 等）、敏感关键词命中、缺乏明确依据的特征推断（`basis='inferred'`），或来自 `dreaming` 的 `profile`/`core`，**服务端一律强制落 `status='candidate'`**。
- **Profile 候选服务端合并预览 + 双版本原子提交（P1-7）**：
  - 新增 `GET /api/copilot/memory/{memory_id}/merge-preview`：由服务端基于当前生效 `User Profile`（返回 `base_profile_id`、`base_version`）与候选内容生成合并预览文本、Token 计数与超限状态。
  - `POST /api/copilot/memory/{memory_id}/confirm`：对 `kind='profile'` 候选接收用户确认的 `final_content`、`expected_version`（候选版本）与 `expected_base_version`（当前生效 Profile 版本，无则为 `0`），在单事务内同时校验双版本与 `COPILOT_MEMORY_PROFILE_MAX_TOKENS` 后原子提交并写 `memory_revision`。
- **完善遗忘语义与防再污染（P0-3）**：
  - `status='forgotten'` 明确为“停止使用”的软删墓碑（保留 `forgotten_at` 与 `memory_revision` 审计，非物理删除），绝不进入冻结快照或默认 `memory_search`。
  - **切断全部再污染通道**：遗忘时① 清除/失效对应会话的 `handoff_draft_json`；② Dreaming 读取增量对话时过滤/脱敏被撤销 `source_entry_id` 对应消息，且拒绝重新产出同 `content_hash` 或关联撤销来源的 `Daily` / `Core` / `Profile` 候选；③ 翻页确定性 `_handoff()` 过滤已撤销 `source_entry_id` 的摘录与引用；④ `MemoryStore.protected_artifact_ids()` 仅保护非 `forgotten` 记忆引用（接入 Ticket 02 `build_artifact_store(..., required_providers=("chat_entry", "memory"))`）。
  - **用户纠正与遗忘优先于缓存命中（P0-3）**：若被遗忘条目正处于当前 Epoch 冻结快照中，投影侧立即将其从快照视图中剔除（优先保证遗忘立刻生效，即便牺牲本次 Prefix Cache 命中）。

### 3. Epoch 冻结快照、HTTP 实时变更主动送达与累积 `Handoff Draft`（P0-1 / P1-6）

- **冻结快照顺序（绝不发第二条 `system`）**：`System Prompt` → `固定工具 Schema` → 冻结背景消息 `memory_snapshot`（含 `User Profile`、`Core Memory`、预留空 `active_goals`，全空时省略）→ `Handoff v2` → `当前段消息`。
- **Epoch 0 空快照与 HTTP 实时变更主动送达（P1-6）**：
  - Epoch 0 记忆为空时正常冻结空快照（同段普通修改不改动已冻结前缀，保 Prefix Cache）。
  - 用户通过 HTTP 修改/新增/确认/遗忘记忆产生 `actor='user'` 的 `memory_revision` 后，下一次 `begin_turn` 自动检测未送达的 `user` 修订（对比 `last_notified_revision_id`），将精简 `[记忆实时变更通知]` 冻结附着在**新这一轮的 `user_message.model_content` 尾部**并推进 `last_notified_revision_id`——既不改写历史前缀，也不依赖模型碰巧调用 `memory_search`。
- **增量记忆提取 vs 累积 `Handoff Draft` 分离（P0-1）**：
  - `handoff_draft_json` 必须携带 `{epoch_seq, source_seq_start, source_seq_end, summary, version, generated_at}`。
  - Dreaming 每次消费新增量时：若旧草稿 `epoch_seq == current_epoch_seq`，必须将旧草稿摘要 + 本批增量合并产出**覆盖完整区间 `source_seq_start..new_seq_end` 的累积摘要**并递增 `version`，**严禁用最新增量摘要覆盖整段旧草稿**；若跨过新 Epoch，则旧段增量仅提炼记忆、新段草稿重置 `epoch_seq` 与 `version=1`。
  - 翻页 `_handoff()` 仅在 `draft.epoch_seq == current_epoch_seq` 且区间合法时消费草稿；若草稿后仍有未整理轮次则拼接增量确定性摘录（总长受 `COPILOT_HANDOFF_SUMMARY_MAX_CHARS` 约束）。

### 4. Dreaming 单飞锁 + PG 水位线 CAS + 失败退避冷却（P0-4 / P1-8）

- **三阶段无长事务并发控制（P0-4）**：
  1. 持 `redis-lock`（`lock:dreaming:{conversation_id}`）+ 检查 `redis-cache` 冷却键；短读事务拉取 `cursor`（`last_processed_seq`、`cursor_version`、`handoff_draft_json`）、连续已闭合 Turn（遇未闭合 Turn 立即止步不跳过）及已遗忘指纹/撤销来源集合，**立即释放数据库连接**；
  2. 在**无任何数据库事务**状态下调用可插拔 `dreaming_llm`；
  3. 短写事务以 `WHERE conversation_id=%s AND last_processed_seq=%s AND cursor_version=%s` 执行 **PG CAS**；CAS 命中 0 行（锁过期后旧任务滞后返回）直接整事务回滚零写入；CAS 成功后同事务提交 `Daily` + `Core`/`Profile` 候选 + 累积 `handoff_draft_json` 并清零失败计数。
- **失败冷却与指数退避（P1-8）**：
  - Dreaming 异常或坏输出时不推进水位线、递增 `consecutive_failures` 并写入 `redis-cache` 冷却键（`min(COPILOT_DREAMING_MAX_BACKOFF_SECONDS, COPILOT_DREAMING_RETRY_COOLDOWN_SECONDS * 2**(failures-1))`）；手动触发接口支持 `force=true` 绕过冷却；本票不提前实现 Ticket 04 通用调度器。

### 5. 全部可配参数表

- `COPILOT_MEMORY_PROFILE_MAX_TOKENS=800`、`COPILOT_MEMORY_CORE_MAX_TOKENS=1500`、`COPILOT_MEMORY_CORE_ITEM_MAX_TOKENS=200`
- `COPILOT_DREAMING_LOCK_TTL_SECONDS=120`、`COPILOT_DREAMING_MIN_NEW_TURNS=2`、`COPILOT_DREAMING_TRIGGER_RATIO=0.75`
- `COPILOT_DREAMING_RETRY_COOLDOWN_SECONDS=300`、`COPILOT_DREAMING_MAX_BACKOFF_SECONDS=3600`

## 验收与跨时间语义评测矩阵（含 P1-9）

- [x] **场景 1（低风险白名单、串行写安全、幂等与双版本确认）**：低风险偏好经 `memory_write` 自动 `confirmed`，含写批次按调用顺序串行且支持幂等；HTTP `PATCH`/`confirm`/`forget` 缺失或错 `expected_version` 返回 `409 VERSION_CONFLICT`；Profile 候选支持 `/merge-preview` 及双版本原子确认；`memory_revision` 完整留痕。
- [x] **场景 2（敏感与弱依据隔离 + 双层 Token 封顶）**：敏感类别/敏感词/无依据推断及 Dreaming 产出强制落 `candidate` 不进冻结快照；Profile 写入超预算拦截，Core 注入严格不超过 `COPILOT_MEMORY_CORE_MAX_TOKENS` 并输出 `omitted_core_count`。
- [x] **场景 3（Dreaming Redis 单飞 + PG CAS + 累积草稿 + 失败退避）**：模拟锁过期后旧任务晚返回被 PG CAS 回滚零覆盖；验证累积 `handoff_draft_json`（`epoch_seq`、`source_seq_start..end`、`version` 递增）不被单批增量覆盖；遇未闭合 Turn 水位线止步；失败不推水位线并触发指数退避冷却。
- [x] **场景 4（冻结前缀稳定 + HTTP 变更主动送达 + 遗忘优先于缓存）**：Epoch 0 空快照冻结；同 Epoch 内 HTTP 新增/普通修改记忆，历史前缀逐字节不变且下轮 `user_message.model_content` 主动送达实时变更通知；遗忘当前快照内记忆时立即从投影清除（优先于缓存命中）、失效 `handoff_draft_json` 并解除非遗忘外老 Artifact 保护；全局永远仅 1 条 `system`。
- [x] **场景 5（跨时间语义评测 P1-9）**：覆盖 6 类真实长时序语义用例——临时兴趣（仅进 Daily 不污染 Core）、长期研究（候选确认进 Core）、观点变化（版本演进 v1→v2）、猜想与明确决定区分、跨越 ≥3 个 Epoch 连续性、以及遗忘后经 Dreaming/Daily/Handoff Draft 全通道防复活。
