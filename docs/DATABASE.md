# 数据库与迁移规范（DATABASE）

> 本文档为数据模型与缓存的静态真相源，默认只读。读取前先看前 30 行目录再按行号切片；修改后必须运行 `node scripts/sync-doc-toc.mjs`。
> 2027-01-02 已随 Phase 5.5 Wave 4（迁移 `012`）与 Phase 6A（迁移 `013`）完成校准：业务 schema 保持 **14 张核心表**（0 新表、0 Redis）；LangGraph Checkpointer 的 4 张内部表通过官方 `PostgresSaver` 隔离在同库独立 `*_ckpt` schema（默认 `langgraph_ckpt`）。

## 快速定位目录

- 通用建表与精度约定：L14–L19
- 迁移文件与版本控制：L20–L24
- 3 层极简落库与核心保留表：L25–L44
- Wave 1–4 已清理与合并的旧表清单：L45–L59
- 缓存与并发边界（0 Redis 目标态）：L60–L65

## 通用建表与精度约定

- **单一数据库引擎**：仅保留 **`PostgreSQL 16`** 作为持久化存储（暂缓公告默认向量 RAG，不再要求额外运行 Redis 实例；历史 Phase 1–3 的 `SQLite/DuckDB` 迁移随 Wave 1 删除，备份留存于独立归档）。
- **数值精度与时间**：价格、涨跌幅、财务指标统一使用 `NUMERIC(20, 6)`（Python 层映射为 `Decimal`），严禁浮点近似累计；时间戳统一存 `TIMESTAMPTZ`（UTC），A 股交易日使用 `DATE`（`Asia/Shanghai`）。
- **主键策略**：新增表统一使用时间有序 RFC 9562 **`UUIDv7`**（`copilot_uuidv7()`），不暴露连续自增数字 ID；历史迁移 `001–004` 保持原样不回溯改写。

## 迁移文件与版本控制

- **增量迁移**：PostgreSQL 迁移脚本位于 `backend/copilot/migrations/`，按序号递增，已合入主干的历史脚本不就地修改；Wave 1–4 瘦身统一通过新增清理/精简迁移脚本向前演进。
- **双模式验证**：任何表结构变更必须在真实 `PostgreSQL 16` 上验证空库初始化与增量升级。

## 3 层极简落库与核心保留表

全仓落库收敛为清晰的 3 层（实落 **14 张核心表**，另含迁移元数据表 `copilot_schema_migration`）：① 轻量业务缓存（随时可删可重拉）、② 本地持久化文件目录（公告 PDF 原件与大 Artifact，不占 DB 体积）、③ 永久对话/记忆/报告与引用证据留档。

| 表名 | 所属层级 | 用途 | 核心约束 |
| --- | --- | --- | --- |
| `symbol_catalog` | 轻量缓存 | A 股个股与 ETF 代码/简称/拼音首字母搜索索引 | `PRIMARY KEY(symbol)` |
| `watchlist_item` | 核心业务 | 自选股与关注清单合一（含一句话 `watch_focus`、提醒开关、静默时段与异动阈值） | `UNIQUE(symbol)` |
| `market_bar_cache` / `market_bar_sync` | 轻量缓存 | A 股/ETF 日线缓存与同步水位 | `PRIMARY KEY(symbol, trade_date, adjust)` |
| `financial_metric_snapshot` | 轻量缓存 | 按需拉取 + 缓存的结构化财报核心指标快照 | `UNIQUE(symbol, report_period)` |
| `announcement_directory` | 轻量缓存 | 法定公告轻量目录索引（标题、链接、披露时间、附件地址） | 唯一目录约束 |
| `announcement_document`（`011` 瘦身） | 本地文件索引 | 记录本地磁盘 PDF 原件路径（`file_path`，默认 `.data/disclosures/<sha256>.pdf`）、SHA-256、页数与解析状态 | 内容哈希去重 |
| `announcement_chunk`（`012` 瘦身） | 轻量正文缓存 | 按页存储公告原文供翻页检索（已删除 `announcement_parent`，默认停向量化） | `UUIDv7`, `GIN(fts_tsv)` |
| `kv_cache`（`012` 新增） | 轻量缓存 | 极简通用带 TTL 键值表，存放 Dreaming 水位/草稿与需跨重启保留的轻缓存 | `PRIMARY KEY(key)` |
| `chat_entry` | 永久留档 | 单一主对话 Append-Only 事件日志（消息、工具结果、卡片、用量与 `Handoff v2`） | `UNIQUE(conversation_id, seq)`, `GIN(fts_tsv)` |
| `memory_document`（`012`/`013`） | 永久留档 | 1 张 2+1 备忘录记忆表（`profile`/`core`/`episode`，含 `valid_at`/`invalid_at` 双时间戳软失效、`prev_content` 单步撤销、`seq_ranges` 与可选 `vector(1024)` 混合回忆） | `UUIDv7`, `GIN(fts_tsv)`, `HNSW(embedding)`, `UNIQUE(owner_id) WHERE kind='profile' AND invalid_at IS NULL` |
| `background_task`（`012` 合并） | 核心运行态 | 极简异步任务表（`stock_research` / `eod_brief`，吸收原计划/运行/步骤核心字段） | `UUIDv7` |
| `research_report`（`012` 合并） | 永久留档 | 方案 B 高熵减结构化研报 + `markdown_report` + 最终引用证据快照（单表留档） | `UUIDv7` |
| `proactive_notification`（`012` 瘦身） | 永久留档 | 极简站内轻提醒（标题、LLM 2 句快评、原链接、已读/忽略、关联报告 ID） | `UUIDv7` |

## Wave 1–4 已清理与合并的旧表清单

> 当前迁移已演进至 `013_phase6a_memory_bitemporal.sql`（`011` 删 2 张 + `012` 删 22 张 + `013` 0 新表仅增 2 列，业务 schema 精准保持 **14 张核心表**；Checkpointer 内部 4 表独立存放于 `*_ckpt` schema）：

| 已清理旧表 | 原因 | 状态 / 波次 |
| --- | --- | --- |
| `financial_metric_revision`（及触发器） | 砍掉“历史复盘模式”与财报修订日记本，改用 `financial_metric_snapshot` 按需拉取 | **已清理（Wave 2 · `011`）** |
| `public_web_document` | 不再囤积全部失败/无关网页；仅最终引用的条目随报告证据快照留档 | **已清理（Wave 2 · `011`）** |
| `announcement_parent` | 取消 PDF 整页双写，仅保留单页 `announcement_chunk` | **已清理（Wave 4 · `012`）** |
| `operation_receipt`、`research_receipt` | 取消本地单人多租户级跨表幂等回执表 | **已清理（Wave 4 · `012`）** |
| `research_plan`、`research_plan_version`、`research_run`、`research_run_step`、`research_budget_ledger`、`research_report_section`、`research_evidence_snapshot` | 合并进极简 `background_task` 与 `research_report` 单表（砍草稿版本锁与 5 维预算双账本） | **已清理（Wave 4 · `012`）** |
| `task_event`、`task_callback_outbox`、`task_callback_receipt`、`chat_run_lease` | 砍掉多机租约心跳与跨表消息箱，改单进程 `runs.py` 内存注册表与极简 `background_task` | **已清理（Wave 4 · `012`）** |
| `memory_revision`、`memory_consolidation_cursor`、`epoch_memory_snapshot` | 砍掉记忆审计流水、实时变更游标与冻结快照表，收敛为 `memory_document` + `kv_cache` | **已清理（Wave 4 · `012`）** |
| `copilot_goal`、`owner_goal_seq`、`goal_revision`、`conversation_goal_cursor`、`proactive_event_log` | 砍掉目标增量 3 表、L1–L4 授权链与事件队列状态机，收敛为 `watchlist_item` + `proactive_notification` | **已清理（Wave 4 · `012`）** |

## 缓存与并发边界（0 Redis 目标态）

- **彻底移除双 Redis（Wave 1）**：删除 `redis`、`redis-lock` 容器与全部 Lua 续租脚本。
- **并发防重**：单进程内使用内存 `Lock`（`threading.Lock` / `asyncio.Lock`）做按标的单飞锁与会话防重，零网络开销、零锁过期漂移。
- **热缓存与退避**：快讯、简报、短退避标记存进程内存 `TTLCache`；行情日线、财报快照与公告目录已持久在 PostgreSQL，需跨重启保留的轻缓存（如 ETF 持仓）按需写入 PG `kv_cache`。
