# 04-goals-and-background-tasks — 目标、后台任务与中断恢复

- **Status**：`in-progress`（已通过 GPT 交叉审查与人类拍板，采用方案 A 顺序推进）
- **Blocked by**：`03-personal-memory-mvp`
- **交付物**：阶段目录 `04-SUMMARY.md`（含命令、通过数、真实简报冒烟指标、三段取消延迟及「DeerFlow/Pi 原版 vs 本地实现差异自查表」）与独立复核 `04-VERIFICATION.md`。

## 必读文档指针

- `AGENTS.md`（全文，<=40 行）
- `.planning/STATE.md`（全文，<=40 行）
- `docs/specs/0006-agent-runtime-resilience.md` L41–44
- `docs/ARCHITECTURE.md` L13–18、L34–49
- `docs/DATABASE.md` L12–22、L36–49
- `docs/ENGINEERING.md` L17–29、L79–85

## 并行隔离边界与严格禁区

- **隔离工作树**：`E:\stockagent\stock-p5-04`，分支 `feat/p5-04-goals-and-background-tasks`（基于 `main`）。测试 API / Web 默认端口 `8104` / `5204`，使用独立测试 PG schema 和隔离 Redis DB（默认 DB 14）。
- **迁移脚本**：`backend/copilot/migrations/007_goals_and_tasks.sql`，全部新表主键统一使用 `UUID PRIMARY KEY DEFAULT copilot_uuidv7()`。
- **严禁触碰清单**：
  1. 严禁修改 `001`–`006` 历史迁移脚本；
  2. 严禁读取或修改 `docs/ORCHESTRATOR.md`；
  3. 严禁在本票实施独立待修「记忆修改建议与生效记忆分离」（该项另票在 04 后、05A 前验收）；
  4. 严禁在本票实现个股研究工具或 `008` 研究表（归属 05A）；
  5. 严禁给日常主聊天 LangGraph 主图挂 `PostgresSaver`（仅预留 `ApprovalWorkflowSeam` 顶层接入点）。

## 定稿技术契约（已吸收 GPT 交叉审查五项修订）

### 1. 数据模型与全局锁顺序（`007_goals_and_tasks.sql`）

- **全局唯一锁序（防死锁）**：`copilot:memory:{owner}` → `copilot:goal:{owner}` → `copilot:conv:{conversation_id}` → `copilot_goal` 行锁 → `background_task` 行锁 → `chat_run_lease` 行锁；外部网络、LLM 与简报计算严禁持有 PG 事务。
- **迁移前冲突校验**：在创建 `chat_entry` 唯一终态索引前，用 `DO $$` 检查是否已有同一 `(conversation_id, turn_id)` 存在多条 `assistant_final`/`turn_failed`；若存在则 `RAISE EXCEPTION` 报告冲突清单，**严禁自动删改历史数据**。
- **关键表与约束**：
  - `owner_goal_seq (owner_id TEXT PRIMARY KEY, last_revision_seq BIGINT NOT NULL DEFAULT 0)`：在 `copilot:goal:{owner}` 事务锁内分配严格单调 `revision_seq`（不依赖 UUIDv7 作为提交序）。
  - `copilot_goal`：`id (UUIDv7)`、`owner_id`、`title`、`objective`、`status (active/paused/completed/cancelled)`、`source_type (user/agent/research_report)`、`source_conversation_id`、`source_entry_id (FK chat_entry)`、`source_ref_id`、`task_type`、`task_payload_json`、`schedule_type (none/once/interval/cron)`、`schedule_spec_json`、`timezone ('Asia/Shanghai')`、`next_run_at`、`auth_scope_json`（含 `authorized: bool`、`level`、`allowed_task_types`、`min_interval_seconds`）、`notification_prefs_json`、`version`、`last_dispatched_at`、`created_at`、`updated_at`。
  - `goal_revision`：`id (UUIDv7)`、`goal_id (FK)`、`owner_id`、`revision_seq BIGINT NOT NULL`、`version`、`action`、`actor`、`prev_status`、`new_status`、`snapshot_json`、`created_at`；`UNIQUE(goal_id, version)`、`UNIQUE(owner_id, revision_seq)`。仅目标内容、状态、调度规则或授权版本变更时写入；**仅 `next_run_at` 推进或心跳不得写入**。
  - `conversation_goal_cursor`：`id (UUIDv7)`、`owner_id`、`conversation_id`、`last_notified_revision_seq BIGINT NOT NULL DEFAULT 0`、`updated_at`；`UNIQUE(owner_id, conversation_id)`。
  - 升级 `epoch_memory_snapshot`：移除旧 `UNIQUE(conversation_id, epoch_seq)`，改为 `UNIQUE(owner_id, conversation_id, epoch_seq)`，确保两个 `owner` 使用同名会话时快照严格隔离。
  - `background_task`：`id (UUIDv7)`、`owner_id`、`source_channel (http/agent/scheduler/event)`、`trigger_type (once/scheduled/event)`、`goal_id (nullable FK)`、`conversation_id (nullable)`、`turn_id (nullable)`、`task_type`、`idempotency_key (nullable)`、`request_hash`、`payload_json`、`payload_summary`、`status (pending/running/succeeded/failed/cancelled)`、`stage`、`progress (0..100)`、`error_code`、`error_message`、`retry_count`、`max_retries`、`next_retry_at`、`worker_id`、`heartbeat_at`、`lease_expires_at`、`execution_deadline_at`、`lease_epoch`、`cancel_requested_at`、`result_ref_json`、`result_summary_json`、`created_at`、`started_at`、`finished_at`、`updated_at`。部分唯一索引：`UNIQUE(owner_id, idempotency_key) WHERE idempotency_key IS NOT NULL`。
  - `task_event`：`id (UUIDv7)`、`task_id (FK)`、`owner_id`、`lease_epoch`、`event_type`、`stage`、`progress`、`detail_json`、`created_at`。
  - `task_callback_outbox`：`id (UUIDv7)`、`task_id (FK)`、`owner_id`、`consumer_name`、`terminal_status`、`payload_json`、`delivery_status (pending/delivering/delivered/dead)`、`attempts`、`max_attempts`、`next_attempt_at`、`worker_id`、`lease_epoch`、`lease_expires_at`、`last_error`、`delivered_at`、`created_at`；`UNIQUE(task_id, consumer_name)`。
  - `task_callback_receipt`：`id (UUIDv7)`、`consumer_name`、`task_id`、`processed_at`；`UNIQUE(consumer_name, task_id)`（与本地消费业务效果同事务提交）。
  - `chat_run_lease`：`run_id UUID PRIMARY KEY DEFAULT copilot_uuidv7()`、`owner_id`、`conversation_id`、`turn_id`、`status (running/completed/cancelled/failed/recovered)`、`worker_id`、`lease_epoch`、`heartbeat_at`、`lease_expires_at`、`execution_deadline_at`、`cancel_requested_at`、`error_code`、`started_at`、`finished_at`、`updated_at`；部分唯一索引 `UNIQUE(owner_id, conversation_id) WHERE status = 'running'`。
  - `chat_entry` 新增部分唯一索引：`UNIQUE(conversation_id, turn_id) WHERE entry_type IN ('assistant_final', 'turn_failed')`。

### 2. Goals 管理、授权门禁、快照与段内增量

- **服务端零信任归属**：新增 FastAPI 依赖 `get_owner_id(request)`（默认本地单人 `"default"`，严禁读取客户端 body/header 伪造身份，支持 `request.state.owner_id` 与测试 `dependency_overrides`）；跨用户读/改/取消 Goal、Task、Callback、Artifact、Chat Run 均返回同构 `404`。
- **移除 Agent 的 `auth_scope` 写权限**：FastMCP 注册 `goal_create` / `goal_update` / `goal_list`（入 `guardrails.py` 白名单，写工具串行执行，Schema 严禁暴露 `owner_id` / `conversation_id` / `auth_scope`）。Agent 创建或修改目标不得提高授权等级、开启未委托循环任务或恢复已撤销授权；仅可保存未授权计划（`authorized=false`），由用户 HTTP 入口显式授权后方可执行；扩大任务类型、范围或提高频率须重新用户授权。
- **HTTP 接口（`/api/copilot` 前缀）**：`POST /goals`（201，支持 `Idempotency-Key`）、`GET /goals`、`GET /goals/{id}`、`PATCH /goals/{id}`（必传 `expected_version`，冲突 `409 VERSION_CONFLICT`，支持 `Idempotency-Key`）。状态机：`active <-> paused`，`active/paused -> completed/cancelled`，终态不可重激活（`409 INVALID_GOAL_STATE`）。
- **Epoch 0 / 翻页快照与增量同基线**：
  - `memory_store.snapshot()` 与 `chat_store.begin_turn()` 按 `owner_id` 隔离读写 `epoch_memory_snapshot`；在冻结快照时写入活跃 Goal 简表（受 `COPILOT_GOAL_SNAPSHOT_MAX_ITEMS=20`、`COPILOT_GOAL_SNAPSHOT_MAX_TOKENS=600` 约束，附 `omitted_goal_count`），并在同事务把 `conversation_goal_cursor.last_notified_revision_seq` 初始化到同一 `revision_seq` 基线（零重复、零漏发）。
  - 仅有活跃 Goal 而无画像/核心记忆时也正常冻结并注入快照（保留 Ticket 03 无记忆且无目标时返回 `None` 的兼容行为）。
  - 段内 Goal 语义变更通过 `[目标实时变更通知]` 写入新轮 `user_message.model_content` 并同事务推进游标；模型可随时调用 `goal_list` 实时读取；所有执行授权校验始终直读 PG。

### 3. 通用后台任务引擎、定时/事件派发与 Outbox

- **统一派发入口（HTTP / Agent / Scheduler / Event 四入口共用）**：校验归属、Goal 激活状态与用户授权；首版仅开放 `task_type = "eod_brief"`（严格校验 `payload_json = {"trade_date": YYYY-MM-DD | None}`）；事件触发仅提供服务端方法 `dispatch_event_task(owner_id, goal_id, event_id, task_type, payload)`。
- **去重与调度语义**：
  - 引入轻包 `croniter`（写入 `pyproject.toml` 并锁定实测通过版本），支持上海时区 `Asia/Shanghai`、错过触发与夏令时 `fold=1` 过滤（借鉴 DeerFlow `schedules.py`）。
  - 定时去重键 `goal:{goal_id}:sched:{scheduled_for_utc}`；事件去重键 `goal:{goal_id}:event:{event_id}`；手动提交支持 `Idempotency-Key`（同参返回原任务，异参 `409 IDEMPOTENCY_CONFLICT`）。
  - 停机补跑策略：周期 `eod_brief` 默认**仅补最新一期**（跳过中间积压期次），推进 `next_run_at` 到未来；失败/超时重试**沿用原冻结 `trade_date`**。
  - **暂停与取消对关联任务的影响**：Goal `paused` 阻断新派发并冻结未启动 `pending` 任务（领取 SQL 校验 `goal_id IS NULL OR goal.status = 'active'`），恢复后去重续跑，不强杀已在途 `running` 任务；Goal `cancelled` 同事务撤销关联 `pending` 任务（含事件与 Outbox）并对 `running` 任务写 `cancel_requested_at`。
- **HTTP 接口（`/api/copilot` 前缀）**：
  - `POST /tasks`（202）、`GET /tasks`、`GET /tasks/{id}`、`POST /tasks/{id}/cancel`（`pending` 直接取消返回 `200`；`running` 写取消标记返回 `202`；已终态返回 `200`；不可见 `404`）；
  - `GET /tasks/{id}/callbacks`、`POST /tasks/{id}/callbacks/redrive`（202，重投 `dead` Outbox）；
  - `GET /tasks/{id}/artifact`（按任务 `owner_id` 回读外置产物，覆盖 `conversation_id IS NULL` 的独立任务，不可见 `404`）。
- **执行槽、租约、硬超时与栅栏**：
  - **先占本进程 `Semaphore(max_workers)` 槽位再执行 PG `FOR UPDATE SKIP LOCKED` 领取**（明确 `max_workers` 为每进程上限）；线程卡死超时后保持实际占槽计数，严禁无限补开线程。
  - 每次领取分别设置 `lease_expires_at`（心跳每 `lease/3` 续租）与不可延长的 `execution_deadline_at`（硬超时）。**到期即禁止原执行者续租/报进度/提交**，失效后禁止续租复活；`grace_seconds` 仅延迟其他 Worker 接管回收。
  - 终态提交、取消、失败、重试耗尽、失活回收均在行锁内校验 `status`、`worker_id`、`lease_epoch`、有效期与 `cancel_requested_at`，且**同事务**写入 `task_event` 与 `task_callback_outbox`。取消先提交则后续异常不得重试；成功先提交则取消返回 `200`。
  - Outbox 投递采用 `SKIP LOCKED` 领取租约 + 过期回收；重试耗尽进入 `dead`；消费端将 `task_callback_receipt` 与本地业务效果同事务提交。
  - 将 `background_task` 注册进 `ArtifactStore` 保护列表（保留期由 `COPILOT_TASK_RESULT_TTL_DAYS` 控制，默认 30 天）。
  - 内置只读 `eod_brief` 处理器（分阶段执行并在阶段间查取消）；预留 `ApprovalWorkflowSeam` Protocol 接入点。

### 4. 主对话并发互斥、跨进程取消与三时机崩溃恢复

- **同事务开轮**：`run_id` 在 `begin_turn` 前生成 UUIDv7 并透传给 SSE `agent_start`；先查 `request_id`（命中返回 `409 DUPLICATE_REQUEST`）→ 尝试本会话失活恢复 → 获 `redis-lock`（token=`{worker_id}:{run_id}`）→ **同一 PG 事务**写 `chat_run_lease(status='running')`（冲突回滚返 `409 SESSION_BUSY` 且不写聊天记录）+ 翻页 + 写 `user_message`；失败全回滚且仅按本轮 token 释放 Redis 锁。
- **统一终结与执行权复核**：正常完成、显式取消、SSE 断开（含 `_ChatStream` 首帧前关闭）、异常与失活回收统一调用 `finalize_chat_run()`，同事务写唯一终态与关闭租约。工具结果追加及 Agent 记忆/目标写入须复核本轮 `chat_run_lease` 仍有效，防止迟到线程在 `turn_failed` 后继续追加。
- **跨进程显式取消**：`POST /api/copilot/chat/cancel/{run_id}` 写 PG `cancel_requested_at` 并尝试本地 `RunRegistry` 通知（运行中 `202`、已结束 `200`、不可见同构 `404`）。执行端以 `COPILOT_CANCEL_POLL_INTERVAL_SECONDS`（默认 1s）轮询 PG 取消标记并触发**本轮专属关流钩子**；上游 LLM 配置显式 `httpx.Timeout`（覆盖等待响应头），且**严禁关闭共享 HTTP 客户端**。取消时在 `turn_failed` 保留已验证工具证据与片段；记录取消受理、停止输出、资源释放三段耗时。SSE 断流/关页绝不取消独立后台任务。
- **三时机恢复（启动 / 定期 / 新轮次前）**：在会话锁内校对 `chat_run_lease`（`RunRegistry` 仅作通知，不拥有永久否决恢复权）；有租约且 `LEAST(lease_expires_at, execution_deadline_at) + grace <= now` 确认失活时追加唯一 `turn_failed` 并关闭租约。无租约旧轮次恢复规则**仅限 `007` 迁移前遗留数据（或无租约历史数据）**：被后续闭合轮次越过超宽限（60s）或超出旧数据超时（24h）才闭合，绝不用 24h 兜底新孤儿，且 100% 保留 `01R` 五小时未闭合回归。

### 5. 全量环境变量可配项

`COPILOT_TASK_MAX_WORKERS=4`、`COPILOT_TASK_POLL_INTERVAL_SECONDS=2`、`COPILOT_TASK_LEASE_SECONDS=60`、`COPILOT_TASK_LEASE_GRACE_SECONDS=10`、`COPILOT_TASK_EXECUTION_TIMEOUT_SECONDS=300`、`COPILOT_TASK_DEFAULT_MAX_RETRIES=3`、`COPILOT_TASK_RETRY_BASE_SECONDS=5`、`COPILOT_TASK_RETRY_MAX_SECONDS=300`、`COPILOT_TASK_CALLBACK_MAX_ATTEMPTS=5`、`COPILOT_TASK_CALLBACK_LEASE_SECONDS=30`、`COPILOT_TASK_CALLBACK_RETRY_BASE_SECONDS=5`、`COPILOT_TASK_RESULT_TTL_DAYS=30`、`COPILOT_CHAT_LEASE_SECONDS=30`、`COPILOT_CHAT_LEASE_GRACE_SECONDS=10`、`COPILOT_CHAT_EXECUTION_TIMEOUT_SECONDS=180`、`COPILOT_CANCEL_POLL_INTERVAL_SECONDS=1`、`COPILOT_RECOVERY_SWEEP_INTERVAL_SECONDS=15`、`COPILOT_LEGACY_SUPERSEDED_GRACE_SECONDS=60`、`COPILOT_LEGACY_TURN_STALE_SECONDS=86400`、`COPILOT_GOAL_SNAPSHOT_MAX_ITEMS=20`、`COPILOT_GOAL_SNAPSHOT_MAX_TOKENS=600`。

## Acceptance criteria（原 4 项 + GPT 新增 6 组反例）

- [ ] **原 AC1**：同请求重试只产生一个任务，异参 `409`；并行抢占、旧执行者迟到和取消撞上成功时，仅一个终态、一次有效回调；其他用户读或取消全部返回同构 `404`。
- [ ] **原 AC2**：任务运行时主聊天正常回复；显式取消、关页重开、同会话双发（`409 SESSION_BUSY`）各自行为正确，后台任务可查询；Goal 跨段保留，暂停/取消后定时与事件均不派发；Agent 无法自授或提升 `auth_scope`。
- [ ] **原 AC3**：复现遗留未闭合轮接三轮已完成对话，模拟进程重启并清理失效租约；仅追加一条终态，Dreaming 水位继续推进，压低预算后能翻页；重复恢复不重复写入，仍在心跳的轮次不受影响。
- [ ] **原 AC4**：验证空库与 `006 → 007` 增量升级、双 Redis、重试耗尽、断网和进程重启；全量通过既有 `01R / 02 / 03` 消息、用量、取消与 `test_epoch_gate_and_history` 回归。
- [ ] **反例 1（派发竞争与越权）**：两调度器抢同一时点 + 提交后崩溃 + 同事件重复送达 → 每触发实例仅创建 1 个任务，暂停或未授权不可绕过；停机补跑仅补最新一期、重试沿用原交易日。
- [ ] **反例 2（开轮原子性）**：领取租约后、用户消息提交前进程异常退出 → 两条记录同生共死，恢复后可继续聊天。
- [ ] **反例 3（硬超时与迟到）**：处理器卡住但心跳正常（触发 `execution_deadline_at`）+ 旧执行者在回收前后分两次迟到 → 到期即禁止提交、有限重试、不重复发布；占槽线程不无限扩张。
- [ ] **反例 4（跨进程取消与三段延迟）**：模拟 A 进程执行、B 进程写取消，上游分别卡在首包前和流中 → 跨进程取消可达、不关闭共享客户端、其他流不受影响、终态唯一、实测记录取消受理/停止输出/资源释放三段耗时。
- [ ] **反例 5（Outbox 崩溃与死信重投）**：消费完成后、Outbox 标记前崩溃 + 重试耗尽进 `dead` 后人工重投 → 本地业务效果仅生效一次，失败可查可恢复。
- [ ] **反例 6（同名会话多 owner 与独立产物）**：两个 `owner` 使用同名会话，仅有 Goal 无画像，独立任务（`conversation_id IS NULL`）产物保护与过期清理 → 快照与任务不串用户、越权同构 `404`、有效证据可按任务回读。
- [ ] **文档同步与真数据冒烟**：同步更新 `docs/DATABASE.md`（执行 `node scripts/sync-doc-toc.mjs`）与 `.planning/STATE.md`（保持 `<= 100` 行）；用真实自选标的跑一次真实 `eod_brief` 后台任务并核对真实交易日、条数、耗时与重启查询结果，全部写入 `04-SUMMARY.md`。
