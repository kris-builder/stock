# 04-three-layer-storage-and-financials-fix — 3 层极简落库、PDF 迁磁盘、停公告默认向量化与修冷启动财报（Wave 2B）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`
- **关联文档**：`docs/DATABASE.md`、`docs/ARCHITECTURE.md`、`.planning/backlog/ticket05b-storage-slimming.md`、`.planning/backlog/ticket05b-announcement-no-rag.md`、`.planning/backlog/ticket05b-time-and-revision-simplification.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`03-tool-registry-and-timeouts`（Wave 2A）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`
- `backend/copilot/migrations/009_research_sources.sql`
- `backend/copilot/disclosures.py`、`backend/copilot/announcements.py`、`backend/copilot/service.py`
- `backend/copilot/research_sources.py`、`backend/copilot/research.py`（仅读 L115–L145 与 L425–L465）、`backend/copilot/financials.py`、`backend/copilot/public_web.py`（仅读 `web_items` L175–L228）
- `backend/tests/test_copilot_p5_ticket05b.py`、`backend/tests/test_copilot_p5_ticket05d.py`（仅读 L425–L455）

## 修改范围与负边界

- **分支**：`refactor/w2b-storage-financials`
- **允许修改/新增的文件**：
  - 新增前向迁移 `backend/copilot/migrations/011_wave2_storage_slimming.sql`
  - 修改 `backend/copilot/disclosures.py`、`backend/copilot/announcements.py`、`backend/copilot/service.py`、`backend/copilot/research_sources.py`、`backend/copilot/research.py`、`backend/copilot/public_web.py`（仅移除 `INSERT INTO public_web_document` 落库，其余留待 Wave 2C 替换）
  - 新增 `backend/tests/test_copilot_wave2b_storage.py`；同步更新 `backend/tests/test_copilot_p5_ticket05b.py`、`backend/tests/test_copilot_p5_ticket05d.py`
- **严禁触碰（负边界）**：
  - 严禁修改历史迁移文件 `backend/copilot/migrations/001_*.sql` 至 `010_*.sql`（只允许新增 `011_wave2_storage_slimming.sql`）
  - 严禁修改或删除通用 RAG 组件 `backend/copilot/embeddings.py`、`backend/copilot/reranker.py`、`backend/copilot/announcement_chunks.py`（保留备用，Wave 4 用于 `Episode` 经历回忆）
  - 严禁修改 `frontend/`、`backend/copilot/agent.py`、`backend/copilot/tool_registry.py`、`backend/copilot/guardrails.py`
  - 严禁在本切片重写 `public_web.py` 的搜索客户端（留待 Wave 2C）
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **新增前向迁移 `backend/copilot/migrations/011_wave2_storage_slimming.sql`（幂等安全）**：
   - 删除 `financial_metric_snapshot` 上的 `record_revision` 触发器、`append_revision()` 函数与 `financial_metric_revision` 表（`DROP ... IF EXISTS CASCADE`）。
   - 删除 `public_web_document` 表（`DROP TABLE IF EXISTS public_web_document CASCADE`）。
   - 改造 `announcement_document`：
     - 删除 `frozen_file` 触发器与 `guard_source()` 函数（`DROP ... IF EXISTS CASCADE`）；
     - 新增 `file_path text` 列保存本地持久化 PDF 路径；
     - 安全移除依赖 `raw_bytes` 的 `CHECK` 约束并删除 `raw_bytes` 列（`ALTER TABLE announcement_document DROP COLUMN IF EXISTS raw_bytes`），确保 PostgreSQL 零大二进制 PDF。
2. **PDF 迁本地磁盘 + 去双写 + 缓存复用 + 放开通用页级读取（`disclosures.py` & `research.py`）**：
   - 本地 PDF 持久化目录由 `COPILOT_DISCLOSURES_DIR` 控制（默认 `.data/disclosures`，自动创建目录），按内容 SHA-256 原子写入 `<dir>/<sha256>.pdf`（先写临时文件再 `os.replace`）。
   - `disclosures.store(...)` 将 PDF 落盘并把 `file_path` 写入 `announcement_document`（不再写 `raw_bytes`）；解析页文本仅单写 `announcement_chunk`（`parent_id = NULL`，不再同步双写一份完全相同的整页文本到 `announcement_parent`）。
   - `disclosures.original(...)`：
     - 命中本地已解析 `announcement_document` 且磁盘文件存在时，**直接复用本地磁盘 PDF**（修复原 `if prior and end < datetime.now(SHANGHAI)` 导致查最新公告仍重复下载的问题）；
     - 保留原有 `cash_cells` 精确表元匹配逻辑不破坏已有用例；当非现金流查询或无 `cell` 命中时，新增通用按页关键词检索回退，返回命中页的真实 `page_number` 与带上下文摘录 `excerpt`，不再一刀切报 `gap="missing_cell"`。
   - `research.py:attachment(...)`：从 `announcement_document.file_path` 读取磁盘 PDF 字节（做目录路径边界校验防止路径穿越；文件缺失按 `missing()` 返回 404）。
3. **默认关闭公告向量化（`service.py` & `announcements.py`）**：
   - `service.py`：默认不再把 `OpenAIEmbeddings.from_environment()` 传给 `Announcements`（仅当显式注入 `embeddings` 参数或设置 `COPILOT_ANNOUNCEMENT_RAG_ENABLED=1` 时开启），日常公告走 PG 全文检索 + 目录按需直查。
   - `announcements.py`：当 `self.embeddings is None` 时，在 `ingest_batch` / `ingest` 中直接跳过批量嵌入循环（不白跑 `embed_literals`），同时完全保留显式注入 `embeddings` 时的语义向量写入与查询能力。
4. **修复冷启动财报 Bug + 移除 `financial_metric_revision` 与全局复盘锁（`research_sources.py` & `research.py`）**：
   - `research_sources.py` `collect(FINANCE)`：改查 `financial_metric_snapshot`；当库中无该标的财报或已过期且 `s.financials.source` 可用时，通过 `fetch(lambda: s.financials._reports(sym))` 按需拉取并回写快照，彻底修复首次研究新股票财报永远为空的冷启动 Bug（若测试 stub 了无数据源或拉取失败则优雅返回空列表）。
   - `research_sources.py` `financial(rows, end)`：移除 `and x["updated_at"] <= end` 历史复盘硬锁（保留 `visible(x["published_at"], end, ...)` 发布时间过滤与 `visible_valuation` 15:00 收盘估值口径，避免今天刚冷启动拉到的历史年报因 `updated_at > end` 被错误丢弃）。
   - `research.py` 复用判断（原 L441）：将 `financial_metric_revision` 查询替换为 `financial_metric_snapshot where symbol=%s and (updated_at>%s or published_at>%s)`。
   - `public_web.py:web_items`：移除 `INSERT INTO public_web_document` SQL，改为内存生成 `document_id = str(uuid4())` 返回结果（搜索实现本体留待 Wave 2C 替换）。
5. **测试同步与定向单测**：
   - 更新 `test_copilot_p5_ticket05b.py`（更新 `test_upgrade_versions` 适配 `011_wave2_storage_slimming.sql`、更新 `test_review_cold` 验证冷启动按需回源而非依赖废弃修订表、更新 `test_review_intraday_reuse` 验证磁盘 PDF 复用）与 `test_copilot_p5_ticket05d.py:435`（改写 `financial_metric_snapshot`）。
   - 新增纯内存/本地临时目录定向单测 `backend/tests/test_copilot_wave2b_storage.py`，覆盖：磁盘 PDF 原子写入与复用、`disclosures` 通用页级关键词回退、`announcements` `embeddings=None` 零向量调用、`financial()` 移除 `updated_at <= end` 锁后正确保留今日同步的历史财报、`011_wave2_storage_slimming.sql` 语法与关键 DDL 断言。
6. **交付总结**：写入 `.planning/phases/05.5-repo-slimming/04-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零废弃表残留核查：`rg -i "financial_metric_revision|public_web_document|raw_bytes" backend/copilot/ backend/tests/ --glob '!backend/copilot/migrations/009_*.sql' --glob '!backend/copilot/migrations/011_*.sql'`（零匹配）
2. 保护文件未改动核查：`git diff --name-only -- backend/copilot/embeddings.py backend/copilot/reranker.py backend/copilot/announcement_chunks.py backend/copilot/migrations/00*.sql backend/copilot/migrations/010_*.sql`（必须为空）
3. 语法与 Lint：
   - `python -m py_compile backend/copilot/disclosures.py backend/copilot/announcements.py backend/copilot/service.py backend/copilot/research_sources.py backend/copilot/research.py backend/copilot/public_web.py backend/tests/test_copilot_wave2b_storage.py backend/tests/test_copilot_p5_ticket05b.py backend/tests/test_copilot_p5_ticket05d.py`
   - `ruff check backend/copilot/disclosures.py backend/copilot/announcements.py backend/copilot/service.py backend/copilot/research_sources.py backend/copilot/research.py backend/copilot/public_web.py backend/tests/test_copilot_wave2b_storage.py`
4. 秒级定向测试（严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_wave2b_storage.py > logs/w2b-storage.log 2>&1`
   - `python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py -k "test_original or test_table or test_review_close" > logs/w2b-compat.log 2>&1`
5. 文档门禁：`node scripts/sync-doc-toc.mjs --check > logs/w2b-docs.log 2>&1`

## Acceptance criteria

- [ ] 新增 `011_wave2_storage_slimming.sql` 干净删除 `financial_metric_revision`、`public_web_document` 与 `announcement_document.raw_bytes`，新增 `file_path`。
- [ ] PDF 原子存盘 `.data/disclosures/<sha256>.pdf`、停止整页双写、查询当前公告复用本地磁盘 PDF，并支持非现金流通用页级关键词检索。
- [ ] 默认关闭公告向量化且 `embeddings.py`/`reranker.py`/`announcement_chunks.py` 零改动；冷启动财报 Bug 已修复。
