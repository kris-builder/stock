# Phase 4 新对话交接单（HANDOFF）

> 本文件用于开启干净新对话无缝接棒。所有状态均经 `git status` 与真实测试核验，无未验证假设。

## 1. 当前 Git 与环境真态

- **当前分支**：`feat/phase4-copilot-p0`（本地存在 **22 个未提交改动**，尚未 commit/push）。
- **关联 PR**：[PR #20](https://github.com/kris-builder/stock/pull/20)（`pr/04-copilot-slim-and-p0-wave-3` → `main`），**冻结状态，严禁未经人类明确批准推送或合并**。
- **临时工作树**：`E:/stockagent/stock-p4-04`（`feat/p4-04-mcp-sse-eod-brief`），保留至 PR #20 合并后一并清理。
- **本地容器**：Docker Compose `postgres`（`127.0.0.1:5432`, PG16 pgvector）、`redis`（`127.0.0.1:6379`）、`redis-lock`（`127.0.0.1:6380`）。
- **本地密钥**：`.env.local`（已 gitignore，含 DeepSeek + 阿里云百炼 Embedding/Rerank Key，严禁打印或入库）。

## 2. 未提交改动清单（全部已通过自动化测试）

### 后端（`backend/copilot/`）
- `migrations/004_copilot_p4_parent_child.sql`：`announcement_parent` + `announcement_chunk.parent_id` / `section_path`。
- `announcement_chunks.py`：改用官方 `langchain-text-splitters`（`MarkdownHeaderTextSplitter` + `RecursiveCharacterTextSplitter`）+ 20 行整表保护。
- `announcements.py`：双层父子块入库、`ingest_batch` 批量 Embedding（每批 10 条）、按 `start_date`/`end_date` 懒同步、Rerank 拼入 `section_path`、`parent_id` 去重批量回表。
- `market_intel.py`（新增）+ `akshare_worker.py`：ETF 行业分布/前十大重仓/分红穿透（`fund_portfolio_industry_allocation_em` / `fund_portfolio_hold_em` / `fund_etf_dividend_sina`）、按日期降序拉取巨潮/东财基金公告与个股新闻、财联社 7×24 电报（`stock_news_global_cls` Redis 5 分钟缓存）。
- `mcp_server.py`：`FastMCP` 单一真相源导出 OpenAI Tool Schema；6 个只读工具（新增 `get_market_news`；`search_announcements` 开放 `start_date`/`end_date`；`get_financial_metrics` 自动识别 ETF 返回持仓与行业分布）。
- `guardrails.py`：Pi `output-limit.ts` UTF-8 截断、DeerFlow 指纹防死循环（黄牌/红牌）、6 工具白名单与日期参数校验。
- `agent.py`：官方 `openai.OpenAI` SDK 真流式、`ThreadPoolExecutor` + `as_completed` 并行查工具 + `get_stream_writer()` 实时推送、可配步数/次数上限（默认 8/16）+ `tools=[]` 优雅收尾、OpenAI/HTTP `429/5xx` 重试策略、默认关闭 24 字输出正则憋字（交回 `SYSTEM_PROMPT` + 免责声明）。
- `service.py` & `pyproject.toml`：接线新数据源并声明 `langchain-text-splitters`、`openai`。

### 前端（`frontend/src/`）
- `package.json` / `package-lock.json`：安装 `react-markdown` + `remark-gfm`。
- `copilot-research.tsx` / `copilot-ui.tsx` / `copilot.css`：安全 Markdown 渲染、1 行可折叠人话查证步骤（隐藏 `postgresql_rag`/`redis_cache` 等内部名）、移除底部重复 `facts` 堆砌。

### 文档与测试
- `docs/ORCHESTRATOR.md`、`docs/ENGINEERING.md`、`.planning/STATE.md`：已写入双维调研、4 行签字卡、Reviewer 反硬编码/假实现一票否决清单，TOC 已同步。
- `backend/tests/test_copilot_p4_wave1.py` / `wave2.py` / `wave3.py`（**34 passed**）；`frontend/src/copilot.test.tsx`（**55 passed + typecheck + build**）。

## 3. 待人类决策 / 新对话首要事项

1. **真实冒烟验收**（优先）：启动本地后端 (`:8000`) 与前端 (`:15173`)，用真实标的（如 `515880` / `512890` / `600519`）做一次端到端实测（核验：实际流式体感、公告日期是否为 2025/2026 最新、查历史年份公告如 2020 是否正常、界面排版是否满意）。
2. **已知小缺口（待确认是否顺手补）**：`get_financial_metrics` 对个股目前返回近 4 期基础指标，尚未顺带附上 `breakdown.py` 算好的单季净利润环比与净现比。
3. **提交与 PR #20 决策**：实测满意后再由人类决定是否 commit/push 更新 PR #20、跑 GitHub CI 并合入 `main`，再开启 Phase 5。

## 4. 新对话操作红线（防止再次出现高错误率）

- **单会话聚焦**：每 15–20 轮或切换大模块就开新对话，避免长上下文压缩引发幻觉。
- **先查证再开口**：任何依赖/接口/调用链结论必须先读代码或跑命令亲眼核实，严禁凭记忆作答。
- **真数据冒烟门禁**：凡改外部数据源、RAG、SSE 流式或 UI，**除 mock 单测外，必须用真实标的跑一次端到端实测并核对真实日期/条数/耗时后再汇报**。
- **零擅自硬编码/手抄**：优先调官方轻包；动代码前先交 4 行签字卡获批。
