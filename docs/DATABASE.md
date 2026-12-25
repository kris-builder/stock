# 数据库与迁移规范（DATABASE）

> 本文档为数据模型与缓存的静态真相源，默认只读。读取前先看前 30 行目录再按行号切片；修改后必须运行 `node scripts/sync-doc-toc.mjs`。

## 快速定位目录

- 通用建表与精度约定：L12–L17
- 迁移文件与版本控制：L18–L24
- 核心表目录：L25–L59
- Redis 缓存键与并发边界：L60–L67

## 通用建表与精度约定

- **数据库引擎**：统一采用 **`PostgreSQL 16`（启用 `vector` 扩展）** 作为主持久化存储，配合两套物理隔离的 **`Redis 7`** 实例存放缓存和锁（历史阶段 `SQLite/DuckDB` 迁移保留在归档记录）。
- **数值精度与时间**：资金、持仓成本、份额、财务比率统一使用 `NUMERIC(20, 6)`（Python 层映射为 `Decimal`），严禁使用浮点近似累计；时间戳统一存 `TIMESTAMPTZ`（UTC），交易日使用 `DATE`（A 股自然日 `Asia/Shanghai`）。
- **主键策略**：新增业务表必须使用时间有序的 RFC 9562 **`UUIDv7`**（PostgreSQL 16 统一采用原生 `UUID` 列配合 `copilot_uuidv7()`，禁止在新增表中继续使用无序 `UUIDv4` `gen_random_uuid()` 主键），并严禁暴露连续自增数字 ID；已合入主干的历史迁移表（`001–004`）保持原样不回溯修改。

## 迁移文件与版本控制

- **增量只增不改**：V2 PostgreSQL 迁移脚本集中于版本化迁移目录（按 `001_...sql` 递增），已合入主干的迁移禁止修改或重排。
- **双模式验证**：任何结构变更必须同时在真实 `PostgreSQL + pgvector` 容器上验证空库初始化与增量升级。

- **007b 记忆升级**：在 007 后追加，迁移仅用 NOTICE 报告历史原地降级数量。运维在受控终端运行 `python -m backend.copilot.memory_recovery --dry-run` 核对原文与提案，输出含个人数据。显式改用 `--apply` 后按 owner 加事务锁复查，原行追加确认版本并拆出候选，重复执行跳过已恢复行。遇遗忘、重复提案或现存确认画像等冲突整批回滚。

## 核心表目录

| 表名 / 结构 | 用途 | 关键索引 / 约束 | 所属层级 |
| --- | --- | --- | --- |
| `watchlist_item` | 用户自选任意 A 股个股与 ETF 池及分组规则 | `UNIQUE(symbol)`, `INDEX(updated_at)` | `market_data` |
| `market_bar_cache` | A 股/ETF 前复权与不复权日线缓存 | `PRIMARY KEY(symbol, trade_date, adjust)` | `market_data` |
| `financial_metric_snapshot` | 结构化财报核心指标（营收、净利、ROE、现金流等） | `UNIQUE(symbol, report_period)` | `market_data` |
| `announcement_chunk` | 保留 Markdown 表格结构的公告/研报切片、来源 URL、发布时间与向量列 | `HNSW(embedding)`, `GIN(fts_tsv)`, `INDEX(symbol, published_at)` | `rag_memory` |
| `user_portfolio` | 个人真实/模拟持仓成本、份额、行业标签与预设止盈止损线 | `UNIQUE(symbol)` | `rag_memory` |
| `trade_journal` | 每次决策的买入逻辑快照、预期假设与 30 天/平仓后复盘报告 | `INDEX(symbol, created_at)` | `rag_memory` |
| `user_profile` | 个人风险偏好、常犯错误标签与动态系统提示词模板 | `PRIMARY KEY(id)` | `rag_memory` |
| `debate_session` | 多空 2 轮交叉辩论记录、3 大反证假设、模型路由与耗时/Token 审计 | `INDEX(symbol, created_at)` | `copilot_agent` |
| `eval_run` | `FinS-Pilot` 风格 50–100 题防幻觉评测执行记录与分项得分 | `INDEX(created_at)` | `copilot_agent` |
| `chat_entry` | 个人投研单主窗 Append-Only 对话事件日志（消息、冻结模型文本、协议字段、卡片、用量与 `handoff`） | `UNIQUE(conversation_id, seq)`, `UNIQUE(conversation_id, request_id) WHERE request_id IS NOT NULL`, `GIN(fts_tsv)` | `copilot_agent` |
| `memory_document` | 个人分层记忆（`User Profile` / `Core Memory` / `Daily Memory`，仅 `confirmed` 生效，`candidate` 修改提案成对绑定 `base_memory_id` 与 `base_version`。双版本确认后提案为 `applied`，拒绝为 `rejected`，原行 `forgotten` 时联动拒绝待审提案） | `UUIDv7`, `UNIQUE(owner_id) WHERE kind='profile' AND status='confirmed'`, `memory_base_candidate_idx(owner_id, base_memory_id)`, `GIN(fts_tsv)` | `rag_memory` |
| `memory_revision` | 个人记忆纯追加演进审计日志（记录创建、编辑、确认、应用、拒绝、遗忘与来源） | `UUIDv7`, `UNIQUE(memory_id, version)` | `rag_memory` |
| `memory_consolidation_cursor` | 后台异步 Dreaming 增量整理水位线、CAS 版本、累积 `handoff_draft_json` 与 HTTP 修订通知游标 | `UUIDv7`, `UNIQUE(conversation_id)` | `rag_memory` |
| `epoch_memory_snapshot` | 按 `(owner_id, conversation_id, epoch_seq)` 冻结的记忆与活跃目标快照（保 Prefix Cache 并支持遗忘即时净化） | `UUIDv7`, `UNIQUE(owner_id, conversation_id, epoch_seq)` | `copilot_agent` |
| `copilot_goal` / `owner_goal_seq` / `goal_revision` | 目标、用户授权与语义修订。用户锁内按提交顺序分配序号，仅推进调度时间不产生修订 | UUIDv7 主键，序列表唯一 owner_id，修订唯一 (owner_id, revision_seq) 和 (goal_id, version) | `rag_memory` |
| `conversation_goal_cursor` | 冻结目标和通知增量共用同一事务基线 | 唯一 (owner_id, conversation_id) | `rag_memory` |
| `background_task` / `task_event` | 一次、定时、事件任务及进度。领取递增 lease_epoch，心跳不得延长硬截止，任务产物默认保护 30 天 | 非空 (owner_id, idempotency_key) 唯一 | `copilot_agent` |
| `task_callback_outbox` / `task_callback_receipt` | 终态与投递记录同事务，消费回执和本地效果同事务 | 各自唯一 (task_id, consumer_name) | `copilot_agent` |
| `chat_run_lease` | UUIDv7 run_id，取消标记与租约。开轮和终结分别同事务写入 chat_entry，迁移遇重复终态中止 | 每用户会话最多一条 running，chat_entry 每 (conversation_id, turn_id) 最多一个终态 | `copilot_agent` |
| `announcement_directory` / `announcement_document` | 009 目录仅证披露。原件 bytea、哈希、解析器与版本不可改删，父子块按 document_id 绑定物理页、段落与原表，旧占位、基金和媒体分开标记 | UUIDv7，目录内版本唯一，目录、哈希与解析器组合唯一 | `rag_memory` |
| `financial_metric_revision` | 009 快照写锁内只比较相邻负荷，A→B→A 保留三次观察。历史同时要求披露、观察可见，PE/PB 单查 valuation_date。旧快照不倒推观察时间 | UUIDv7，唯一 (source_name,symbol,report_period,revision_seq)，禁止更新删除 | `copilot_agent` |
| `public_web_document` | 009 原页请求、跳转终点、来源域、时间精度、摘录、内容哈希和失败信号。摘要不作证据 | UUIDv7 | `copilot_agent` |
| `research_plan` / `research_plan_version` / `research_receipt` | 008 个人草案、确认快照与请求回执，冻结与任务入队同事务 | 唯一 (plan_id,version) 和 (owner_id,key) | `copilot_agent` |
| `research_run` / `research_run_step` | 首领总截止、补充和取证进度。先锁任务再锁运行，手动重试沿用预算账户 | 初次启动部分唯一 (plan_id,plan_version)，步骤唯一 (run_id,step_key) | `copilot_agent` |
| `research_budget_ledger` | 规划和执行分别预扣，未决与未知费用均占额，按 reservation_id 条件结算 | 唯一 reservation_id，索引 (scope_type,scope_id) | `copilot_agent` |
| `research_report` / `research_report_section` / `research_evidence_snapshot` | 永久只追加，指纹、分支与披露精度可追溯。报告、成功终态与回调同事务 | 唯一 task_id、branch_id 和 (report_id,section) | `copilot_agent` |
| `copilot_goal` / `background_task` | 010_proactive_notifications.sql 为显式订阅保存 origin_report_id、latest_report_id、baseline_established_at、last_checked_at、last_sync_at、covered_through、sync_error、next_sync_retry_at、pending_visible_json 与 observed_json。监控水位不变更 version，watch_version 只在执行授权变化时推进。任务通过 goal_version、event_log_id 绑定授权与事件 | 报告、事件外键，沿用 task_goal 和 goal_due | `copilot_agent` |
| `proactive_event_log` | 记录 owner、目标授权版本、标的、事件类型、业务键与指纹、可见与首次观察时间、状态、原因、尝试次数、冻结资料及任务和报告。公告按来源与内容版本，收盘按交易日，到期按计划时间 | UUIDv7，唯一 (owner_id,goal_id,event_key)，队列索引 (goal_id,status,first_observed_at) | `copilot_agent` |
| `proactive_notification` | 站内主动提醒绑定目标、版本、事件、任务、父子报告和自主等级，保留价值原因、摘要及新证据和假设更新。deliver_after 控制延迟，delivered_at、read_at、dismissed_at 独立，上海自然日按实际送达计数 | UUIDv7，非空 event_log_id 部分唯一，索引 (owner_id,status,deliver_after)、(owner_id,goal_id,event_fingerprint,delivered_at DESC)、(owner_id,delivered_at DESC) | `copilot_agent` |
| `operation_receipt` | 异步同步、持仓更新与日报推送幂等回执 | `UNIQUE(actor_scope, idempotency_key)` | `core` |

## Redis 缓存键与并发边界

- **每日简报缓存**使用 `brief:eod:v3:{trade_date}:{version}:{symbols}`，五分钟失效。新版本隔离旧归因结果，自选或资料变更通过 `brief:eod:*` 失效。通知幂等由后续任务独立保证。
- **缓存实例** `redis-cache`（`allkeys-lru`）存放行情 `quote:snap:{symbol}`、证券目录刷新标记及报告缓存。日线缺失或过期时默认先用 BaoStock 获取，失败回退 AKShare。
- **锁实例** `redis-lock`（`noeviction`）存放 `lock:sync:{symbol}` 等短 TTL 单飞锁。行情同步额外持有 PostgreSQL 会话级 `pg_advisory_lock`，覆盖锁过期或 Redis 重启时的并发窗口。
- **运行互斥** 使用 `lock:chat:{conversation_id}` 和 worker_id、run_id 组合令牌，按令牌续期和释放。PG 加锁依次为用户记忆、目标、会话、目标行、任务行、聊天租约行。租约与硬截止取先到者，宽限期只推迟回收。外部调用在事务外执行。
- **部署档**以本地生产级 Compose 为主，2C2G 为 Phase 6 可选轻量档。
