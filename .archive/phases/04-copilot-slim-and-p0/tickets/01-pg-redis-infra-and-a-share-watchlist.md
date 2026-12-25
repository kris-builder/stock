# Ticket 01: PostgreSQL (pgvector) + Redis 底座与任意 A 股/ETF 自选行情缓存

- **Status**: `ready-for-agent`
- **Blocked by**: `None`
- **Dependency Wave**: `Wave 1`

## 必读文档指针

- `AGENTS.md`（全文）
- `.planning/STATE.md`（全文）
- `docs/specs/0005-personal-investment-copilot.md`（L1–L47）
- `docs/ARCHITECTURE.md`（L12–L39）
- `docs/DATABASE.md`（L12–L42）
- `.planning/phases/04-copilot-slim-and-p0/CONTEXT.md`（全文）
- `.planning/phases/04-copilot-slim-and-p0/API_CONTRACT.md`（L1–L113）

## 并行隔离边界

- **分支与工作树**：独立 Worktree `E:/stockagent/stock-p4-01`，分支 `feat/p4-01-pg-redis-watchlist`（基于 `feat/phase4-copilot-p0`）。
- **允许改动范围**：
  - 根级 `docker-compose.yml`、`pyproject.toml`、`.github/workflows/ci.yml`
  - 新增 `backend/copilot/` 下数据库、迁移、Redis 缓存、任意 A 股/ETF 证券目录与行情源适配、自选服务与 Wave 1 路由
  - 最小化接入 `backend/app.py`（挂载新 Copilot 路由，不破坏现有路由与 165 个旧单测）
  - 新增 V2 测试文件（独立命名，禁止删改旧单测文件）
- **严禁触碰**：`frontend/`、`docs/`、`docs/ORCHESTRATOR.md`、`.env.local`、历史 `backend/migrations/*.duckdb.sql` / `*.sqlite.sql`、以及 `reference/`。

## What to build

1. **Docker Compose 与 CI 真实容器底座**：
   - 新增 `docker-compose.yml`，定义 `postgres`（`pgvector/pgvector:pg16`，默认端口 `5432` 或支持 `PG_PORT` 覆盖，内存限额 `512m`）与 `redis`（`redis:7-alpine`，`--maxmemory 128mb --maxmemory-policy allkeys-lru`，内存限额 `192m`），配健康检查；
   - 更新 `pyproject.toml` 加入轻量依赖：`psycopg[binary]>=3.2,<4`、`redis>=5,<6`、`mcp>=1.0,<2`（严禁引入 PyTorch/sentence-transformers 等重型包）；
   - 更新 `.github/workflows/ci.yml` 的 `backend-tests` job，挂载 `pgvector/pgvector:pg16` 与 `redis:7-alpine` service 容器并注入 `DATABASE_URL`、`REDIS_URL`。
2. **PostgreSQL V2 增量迁移引擎与核心表（`001_copilot_p0_core.sql`）**：
   - 创建 V2 SQL 迁移目录与幂等迁移执行器（记录已执行版本，支持空库初始化与重复执行幂等）；
   - 建表严格对齐 `docs/DATABASE.md`：启用 `vector` 扩展，创建 `watchlist_item`、`market_bar_cache`、`financial_metric_snapshot`、`announcement_chunk`（含 `embedding vector(1024)`、`fts_tsv tsvector`、GIN 与 HNSW 索引）、`operation_receipt`，全部金额/价格/比率使用 `NUMERIC(20, 6)`、时间戳 `TIMESTAMPTZ`、交易日 `DATE`、UUID 主键。
3. **任意 A 股个股 + ETF 证券目录搜索与双源行情适配器**：
   - 支持代码规范化（`600519` → `600519.SH`、`300750` → `300750.SZ`、`510300` → `510300.SH`、`830799` → `830799.BJ`）及按名称/代码/简称搜索任意 A 股个股与 ETF（内置轻量常用种子+支持同步全量 A 股/ETF 列表并缓存至 Redis/PG）；
   - 扩展行情源适配器支持任意 A 股个股（`AKShare stock_zh_a_hist` + `Baostock` 回退）与 ETF（`AKShare fund_etf_hist_em` + `Baostock` 回退），并定义清晰协议接口便于测试替身注入。
4. **Redis 缓存 + Single-Flight 单飞锁 + 自选 API（严格按 `API_CONTRACT.md` §1–§2）**：
   - 实现 `quote:snap:{symbol}` TTL 缓存与 `lock:sync:{symbol}` 分布式/单飞并发锁，确保高并发查询同一标的时上游数据源仅被调用 1 次；
   - 实现 `GET /api/copilot/symbols/search`、`GET/POST /api/copilot/watchlist`、`DELETE /api/copilot/watchlist/{symbol}`、`GET /api/copilot/market/bars/{symbol}`，支持 `Idempotency-Key` 幂等写入 `operation_receipt`。

## Acceptance criteria

1. **真实 PostgreSQL + Redis 容器验证**：在真实 `pgvector:pg16` 与 `redis:7` 上运行迁移，空库初始化与重复迁移均幂等成功，表结构精度与 `vector(1024)` 列均存在。
2. **任意 A 股 + ETF 全链路验收**：使用注入源与真实接口分别覆盖 A 股个股（如 `600519.SH`、`300750.SZ`）和 ETF（如 `510300.SH`）的搜索、加入自选、重复加入 `409`、幂等头重放、删除自选、以及拉取 K 线。
3. **缓存与单飞防刷验证**：并发发起 5 次同一标的未命中缓存的 K 线请求，断言上游数据源适配器仅被调用 **1 次**，后续请求命中 `redis_cache` 且不触发上游调用。
4. **旧基线零破坏**：原 `backend/tests/` 165 个单测继续全部通过，新增 V2 测试全部通过。
5. **定向验证命令与产物**：将定向 pytest 输出重定向至 `logs/`，把执行结果与偏差说明写入 `.planning/phases/04-copilot-slim-and-p0/SUMMARY.md` 后提交分支。
