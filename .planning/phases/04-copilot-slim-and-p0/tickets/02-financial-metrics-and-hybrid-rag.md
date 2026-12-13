# Ticket 02: 财报确定性指标计算与表格保留混合 RAG 公告拆解

- **Status**: `ready-for-agent`
- **Blocked by**: `01-pg-redis-infra-and-a-share-watchlist`
- **Dependency Wave**: `Wave 2`（与 Ticket 03 前端瘦身并行）

## 必读文档指针

- `AGENTS.md`（全文）
- `.planning/STATE.md`（全文）
- `docs/specs/0005-personal-investment-copilot.md`（L1–L47）
- `docs/DATABASE.md`（L12–L42）
- `.planning/phases/04-copilot-slim-and-p0/CONTEXT.md`（全文）
- `.planning/phases/04-copilot-slim-and-p0/API_CONTRACT.md`（L1–L30, L114–L185）

## 并行隔离边界

- **分支与工作树**：独立 Worktree `E:/stockagent/stock-p4-02`，分支 `feat/p4-02-financials-hybrid-rag`。
- **允许改动范围**：
  - `backend/copilot/` 新增财报采集与确定性计算模块、表格保留分片器、云端 OpenAI 兼容 Embedding 客户端（含 FTS 优雅降级）、混合检索引擎、财报拆解服务与路由注册
  - 新增对应后端单测与真实 PG 集成测试
- **严禁触碰**：`frontend/`、`docs/`、`docs/ORCHESTRATOR.md`、`.env.local`、`docker-compose.yml`、以及 Ticket 01 已冻结的表结构迁移文件（若需新索引仅追加新编号迁移）。

## What to build

1. **结构化财报采集与确定性 Python 计算引擎**：
   - 从结构化财务接口（`AKShare` 财务摘要/估值指标，可注入替身）拉取任意 A 股最近多期核心指标落库 `financial_metric_snapshot`；
   - 所有营收同比、净利润同比、毛利率、ROE、经营现金流/净利比均由 `Decimal/Pandas` 确定性算出（保留底层高精度，返回契约格式化 2 位小数字符串），并显式标注 `computed_by: "deterministic_python"`、`as_of`、`source`；
   - 查无数据时显式返回 `status: "NO_EVIDENCE"`，严禁补零或编造。
2. **表格保留分片与云端 Embedding 混合 RAG**：
   - 实现 Markdown 表格感知切片器：严禁将完整 Markdown 表格拦腰截断（单表作为一个原子块或保留表头拆分），普通正文段落按长度分片并保留 `chunk_overlap` 重叠尾巴；
   - 实现 OpenAI 兼容云端 Embedding 客户端（读取 `EMBEDDING_API_KEY`、`EMBEDDING_BASE_URL`、`EMBEDDING_MODEL`、`EMBEDDING_DIMENSIONS=1024`，零本地模型依赖）；未配置 Key 时自动优雅降级为 PostgreSQL FTS/Trigram 检索并标明 `retrieval_mode: "fts_only"`；
   - 配置 Key 或注入测试向量时执行 **PG FTS + `pgvector` 余弦距离 RRF 融合排序**（`retrieval_mode: "hybrid"`），强制返回 `title`、`published_at`、`source_name`、`source_url`、`has_table`、`excerpt`。
3. **财报白话拆解与 HTTP 接口（严格按 `API_CONTRACT.md` §3）**：
   - 实现 `GET /api/copilot/financials/{symbol}`、`POST /api/copilot/announcements/ingest`、`GET /api/copilot/announcements/search`、`GET /api/copilot/financials/{symbol}/breakdown`；
   - 拆解卡片输出客观“超预期点 / 风险雷区 / 核心指标表 / 出处列表 / 固定免责提示”，在无 LLM Key 时具备纯确定性模板降级输出。

## Acceptance criteria

1. **零数值幻觉断言**：构造含跨期营收/净利润数据验证 Python 确定性同比与现金流背离检测与手工公式 100% 精确一致；空数据返回 `NO_EVIDENCE`。
2. **表格保留与重叠切片测试**：输入含多行 Markdown 财务表格与长段落的公告，断言表格块结构完整（`has_table: true` 且表头未丢失）、相邻普通切片存在重叠尾巴。
3. **混合检索与降级测试**：在真实 PostgreSQL (`pgvector`) 上分别验证 `hybrid`（带 1024 维向量 RRF 融合）与 `fts_only`（无 Key 降级）两种检索路径及完整出处字段。
4. **定向 pytest 全绿**：重定向输出至 `logs/`，更新阶段 `SUMMARY.md` 后提交分支。
