# Phase 4 Wave 1 独立审查与集成验证记录（VERIFICATION）

## 1. 独立只读交叉审查结论

- **审查对象**：`feat/p4-01-pg-redis-watchlist`（Ticket `01-pg-redis-infra-and-a-share-watchlist`）
- **审查结论**：**`APPROVED`**（零阻塞缺陷）
- **逐项核对结果**：
  1. **API 契约一致性**：5 个 Wave 1 接口路径、查询参数、状态码、JSON 字段、枚举（`asset_type` / `exchange` / `cache_status`）与错误码（`INVALID_SYMBOL` / `DUPLICATE_WATCHLIST_ITEM` / `IDEMPOTENCY_CONFLICT` / `NOT_FOUND` / `UPSTREAM_RATE_LIMITED` / `DATA_SOURCE_UNAVAILABLE`）与 `API_CONTRACT.md` 100% 一致；`Idempotency-Key` 通过 `operation_receipt` 同事务原子占位，失败回滚、成功重放。
  2. **数据库与迁移精度**：`001_copilot_p0_core.sql` 启用 `vector` 扩展，价格/金额/比率统一 `NUMERIC(20, 6)`，时间 `TIMESTAMPTZ`，交易日 `DATE`，主键 `UUID`；`announcement_chunk` 预置 `embedding vector(1024)` + HNSW 索引与 `fts_tsv` GIN 索引；迁移通过 `pg_advisory_xact_lock` 串行化幂等执行。
  3. **Redis 缓存、单飞锁与安全**：`quote:snap:{symbol}` 分交易时段动态 TTL；`lock:sync:{symbol}` 采用 Token 归属锁并叠加 PostgreSQL `pg_advisory_lock` 防 Redis 驱逐并发击穿；全部 SQL 参数化，无密钥泄露，无重型本地 ML 依赖。
  4. **范围与热记忆同步**：未触碰 `frontend/`、`docs/`、`.env.local`、`reference/` 与历史迁移；`.planning/STATE.md` 29 行（`<= 100`）已同步。

## 2. 协调者集中集成验证（本地真实 Docker + 实时 A 股/ETF Smoke）

- **后端全量回归**（真实 `pgvector/pgvector:pg16` + `redis:7-alpine`）：**`174 passed`**（165 原基线 + 9 新增 V2 真实容器测试，`PYTEST_EXIT=0`）。
- **前端回归检查**：`npx vitest run` **`46 passed`**（零回归）。
- **文档目录与编码校验**：`node scripts/sync-doc-toc.mjs --check` 通过（`TOC_EXIT=0`）。
- **实时 A 股/ETF 端到端 HTTP Smoke**：
  - 中文与拼音首字母搜索命中：`茅台 -> 600519.SH (贵州茅台)`、`ndsd -> 300750.SZ (宁德时代)`；
  - `600519.SH`、`300750.SZ`、`510300.SH` 加入自选（`201` + 幂等键）并拉取 10 根真实日线（截至 `2026-12-11`：茅台 `1542.00 / +1.08%`、宁德时代 `206.34 / +2.09%`、沪深 300 ETF `4.067 / -0.64%`）；
  - 实测期间 AKShare 日线遭遇上游限流，双源适配器自动无感回退 BaoStock 成功入库并二次命中 `redis_cache`。

## 3. 生产级松绑升级与定向复核（双 Redis 物理隔离 + BaoStock 主源优先）

- **定向独立复核结论**：**`APPROVED`**（零阻塞缺陷；核对双 Redis `allkeys-lru` / `noeviction` 物理路由隔离、无静默回退、`BaoStock` 主源优先、以及 `STATE.md` / `ARCHITECTURE.md` / `DATABASE.md` 同步）。
- **协调者本地实测**：真实 `postgres` (`5432`) + `redis` (`6379`, `allkeys-lru`) + `redis-lock` (`6380`, `noeviction`) 三容器全健康；`test_copilot_p4_wave1.py` **`11 passed`**（覆盖跨 Redis 实例隔离断言与默认日线源顺序断言），`node scripts/sync-doc-toc.mjs --check` 通过。

## 4. Phase 4 Wave 2 跨前后端独立审查与实测（Ticket 02 ∥ Ticket 03）

- **跨切片独立只读审查结论**：**`PASS WITH MERGE CHECKLIST`**（零阻塞缺陷；逐字段核对 Backend 02 ↔ Frontend 03 ↔ `API_CONTRACT.md` 全量 DTO、枚举值、SSE 事件帧、XSS/URL 安全过滤、零 LLM 心算、Markdown 整表保留与 1024 维混合 RRF）。
- **Merge Checklist 收口**：已同步更新 `test_copilot_p4_wave1.py` 迁移列表断言（`001` + `002`）及 `.planning/STATE.md`（29 行 `<= 100`）。
- **本地实测结果**：
  - 后端 V2 容器测试（`test_copilot_p4_wave1.py` + `test_copilot_p4_wave2.py`）：**`21 passed`**（真实 PG 16 + 双 Redis）；
  - 前端四项门禁：`npm ci` / `typecheck` / `vitest`（**`55 passed`**）/ `build` 全部通过；
  - 真实阿里云百炼 `text-embedding-v3`（1024 维）混合 RAG + 真实贵州茅台三季报 Smoke：`INGEST 200`（3 切片，Markdown 财务表完整保留 `has_table=True`），`SEARCH_MODE=hybrid` 命中 3 条，`FIN_STATUS=OK`（`computed_by=deterministic_python`，4 期真实指标，截至 `2026-09-30` 营收同比 `1.96%`、净利同比 `-0.25%`、ROE `25.00%`），`BREAKDOWN=OK`（2 亮点、1 风险、2 条可追溯出处）。

## 5. Wave 2 顶配 RAG 升级审查与实测（Small-to-Big 邻块扩展 + 云端 `qwen3-rerank` 精排）

- **全量 Diff 审查结论**：通过（零缺陷；核对 `003_copilot_p4_rag_window.sql`、`unnest` 单次批量邻块查询零 N+1、`stitch_chunks` 重叠去重与表格保持、以及 `OpenAICompatibleReranker` 严格响应校验与异常优雅降级回 RRF）。
- **本地实测结果**：
  - 真实 PG16 + 双 Redis 测试（`test_copilot_p4_wave1.py` + `test_copilot_p4_wave2.py`）：**`24 passed`**（新增断章取义邻块扩展、Reranker 精排/降级、表格拼接 3 项硬核测试全过）；
  - 真实阿里云百炼 **`text-embedding-v3` (1024 维) + `qwen3-rerank`** 端到端实测：`MODE=hybrid`、`RERANKED=True`，精排将核心现金流说明块以 `0.9027` 分顶至首位（无关续租公告 `0.5116`）；`chunk 0 (1000字)` 与 `chunk 1 (233字)` 经 `stitch_chunks` 邻块扩展后合并为 `1113` 字（精确去除中间 `120` 字重叠尾巴），无论命中哪块均完整保留前后转折句，彻底根治断章取义。

## 6. Phase 4 Wave 3 审计、实测与全栈联调（Ticket 04：5 工具 MCP + 双护栏 + LangGraph SSE + 盘后异动日报）

- **全量 Diff 审计结论**：通过（零缺陷；逐行核对 `guardrails.py`、`brief.py`、`mcp_server.py`、`agent.py`、`api.py`、`service.py` 与 `frontend/src/copilot-contract.ts` 逐字段一致，并补充 `LangGraph` `stream_mode="updates"` 增量工具进度流与离线中文简称识别）。
- **本地回归验证**：
  - 真实 PG16 + 双 Redis 全量后端回归：**`196 passed`**；Wave 1–3 定向容器测试（`test_copilot_p4_wave1/2/3.py`）：**`31 passed`**（含中文分层按句号切分与小数点安全保护）；
  - 前端 `npm run typecheck` + `npx vitest run`：**`55 passed`**；`node scripts/sync-doc-toc.mjs --check` 通过；`.planning/STATE.md` 29 行（`<= 100`）。
- **真实 DeepSeek + PG16/双 Redis 端到端活体联调 Smoke**：
  - `GET /api/copilot/brief/eod` 返回 `200`；
  - `POST /api/copilot/chat/stream`（真实 DeepSeek 自主编排 `get_financial_metrics`、`get_market_snapshot`、`search_announcements` 三工具）返回 `text/event-stream; charset=utf-8`，完整输出 `agent_start -> tool_start/tool_end -> token -> card -> done`（`compliance_triggered=False`），输出 1,443 字基于真实 2026Q3 确定性财务指标的客观解读。
