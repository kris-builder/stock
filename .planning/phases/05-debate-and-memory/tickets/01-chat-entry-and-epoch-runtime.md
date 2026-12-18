# 01-chat-entry-and-epoch-runtime — Ticket 01R：主 Agent 上下文基础设施（`chat_entry` + 通用 `Handoff v2`）

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`（R2 定稿）
- **Status**：`done`（核心底座、`UUIDv7` 与通用 `Handoff v2` 瘦身均已完成并通过回归，准备合入 `main`）
- **Blocked by**：`None`

## 必读文档指针

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L1–L27`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，重点切片 `L17–L29`、`L79–L85`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L12–L34`）、`docs/DATABASE.md`（`L12–L44`）

## 并行隔离边界

- **工作树 / 分支**：基线 `main`；当前分支 `feat/05-01r-chat-entry-runtime`
- **独占 / 共享文件**：`pyproject.toml`（`langgraph>=1.0,<2`、`langgraph-checkpoint-sqlite>=3.0,<4`、`psycopg-pool>=3.2,<4`）、`005_copilot_p5_runtime.sql`（单权威表 `chat_entry` + `copilot_uuidv7()`）、`backend/copilot/chat_store.py`、`agent.py`、`api.py`、`db.py`、`mcp_server.py`、`service.py`

## What to build

1. **已完成并过审**：
   - `LangGraph 1.3.4` 升级 + `psycopg-pool` 单例连接池（主图无状态，不引入 `langgraph-checkpoint-postgres`）；
   - `005_copilot_p5_runtime.sql` 单权威表 `chat_entry`（RFC 9562 `copilot_uuidv7()` 时间有序主键、`pg_advisory_xact_lock` 严格递增 `seq`、`request_id` 部分唯一索引幂等、`fts_tsv`）；
   - 冻结单轮时间戳 `model_content`、DeepSeek `reasoning_content` 协议保真、`usage_json` 5 指标埋点、预算驱动翻页（`>=60K` 或 `idle>=4h & >=20K`）、`before_seq` 游标分页历史接口与 Phase 4 迁移断言同步。
2. **R2 路线瘦身收尾项（PR 前补齐）**：
   - 删除 `backend/copilot/chat_store.py` 中的 `HANDOFF_LABELS`、强制证券标的提取、固定投资假设/反证提取、无条件 `prior` 继承以及仅保留最后一个证据轮次的规则；
   - 将 Handoff 简化为通用上下文压缩记录 `schema_version: 2`：`{ schema_version: 2, source_seq_start, source_seq_end, summary, recent_exchanges, related_refs, as_of }`（预留优先读取后台 `Handoff Draft` 接口，无草稿时零延迟确定性生成简洁摘要、近期原文与来源引用，继续以非指令 `historical_context` 用户背景注入）。

## Acceptance criteria

- [x] **场景 1**：单表 `chat_entry`（`UUIDv7`）多轮延续、冻结历史时间戳、DeepSeek `reasoning_content` 协议保真与 `request_id` 幂等（`409 DUPLICATE_REQUEST`）。
- [x] **场景 2**：预算驱动翻页（`idle>=4h` 且 `<20K` 不翻页、`>=20K` 翻页、`>=60K` 翻页、活跃未闭合轮次不翻页）与 `before_seq` 游标跨段分页。
- [x] **场景 3**：`usage_json` 记录缓存命中/未命中与 `ttft_ms`，全量后端 226+ 项回归与 `515880.SH` 真 DeepSeek 冒烟通过。
- [x] **场景 4（R2 瘦身收尾）**：`chat_store.py` 彻底移除 `HANDOFF_LABELS` 与证券强耦合字段，输出 `schema_version: 2` 通用 Handoff（含 `source_seq_start`/`source_seq_end`/`summary`/`recent_exchanges`/`related_refs`）且不无条件继承旧段 `prior`，回归全绿。
