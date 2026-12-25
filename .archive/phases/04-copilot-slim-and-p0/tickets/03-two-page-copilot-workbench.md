# Ticket 03: 前端大瘦身——2 页极简「投研搭子」卡片流与自选工作台

- **Status**: `ready-for-agent`
- **Blocked by**: `01-pg-redis-infra-and-a-share-watchlist`
- **Dependency Wave**: `Wave 2`（与 Ticket 02 后端并行，物理目录零重叠）

## 必读文档指针

- `AGENTS.md`（全文）
- `.planning/STATE.md`（全文）
- `docs/specs/0005-personal-investment-copilot.md`（L1–L47）
- `.planning/phases/04-copilot-slim-and-p0/CONTEXT.md`（全文）
- `.planning/phases/04-copilot-slim-and-p0/API_CONTRACT.md`（全文）

## 并行隔离边界

- **分支与工作树**：独立 Worktree `E:/stockagent/stock-p4-03`，分支 `feat/p4-03-two-page-workbench`。
- **允许改动范围**：仅限 `frontend/` 目录内源码、样式与 Vitest 测试。
- **严禁触碰**：`backend/`、`docker-compose.yml`、`docs/`、`docs/ORCHESTRATOR.md`、`.env.local`、`reference/`。

## What to build

1. **导航大瘦身（6 Tab → 2 极简投资者页面）**：
   - 彻底从主导航与应用入口移除旧版 6 个量化工程页（行情数仓、策略研发、量化诊断、机器学习、模拟盘、旧风控）；
   - 仅保留 2 个清晰页面：**「投研搭子」**（默认首页）与 **「我的自选与持仓」**，整体克制干净、零工程黑话、面向个人投资者日常阅读。
2. **页面 1：「投研搭子」（对标财搭子卡片流 + SSE 流式交互）**：
   - 顶部：**今日自选异动简报卡片**（调用 `GET /api/copilot/brief/eod`，展示异动标的涨跌幅、放量倍数、归因摘要与出处链接；空自选时引导前往添加自选）；
   - 中部：**3–5 个动态快捷提问胶囊**（来自 `prompt_chips`，一键点击即发送）；
   - 对话区：完整对接 `POST /api/copilot/chat/stream` SSE 事件流——收到 `tool_start` 显示“正在查某股数据…”状态条，收到 `tool_end` 亮出带时间戳的来源小徽章，收到 `token` 逐字渲染，收到 `replace` 原地覆写合规版本，收到 `card` 渲染结构化结论卡片（核心事实 + 可点击出处 + 底部固定客观免责提示）。
3. **页面 2：「我的自选与持仓」（任意 A 股/ETF 搜索 + 专业 K 线 + 财报拆解抽屉/面板）**：
   - 顶部实时搜索框对接 `GET /api/copilot/symbols/search`，支持搜任意 A 股个股或 ETF 并一键加入自选（`POST /api/copilot/watchlist`）或移除（`DELETE /api/copilot/watchlist/{symbol}`）；
   - 列表清晰展示最新价、涨跌幅（红涨绿跌、2 位小数）、异动标签与缓存状态；
   - 点击任意自选标的复用已有专业 `TradingView Lightweight Charts` 组件展示日线 K 线（`GET /api/copilot/market/bars/{symbol}`），并提供“一键财报白话拆解”面板（`GET /api/copilot/financials/{symbol}/breakdown`），展示超预期点、风险雷区、核心指标表与出处。
4. **前端类型契约与 Vitest 单测覆盖**：
   - 严格逐字段对齐 `API_CONTRACT.md` 定义 TypeScript DTO 与 SSE 解析器；
   - 覆盖 2 页导航渲染、任意 A 股搜索增删自选、SSE `tool_start -> tool_end -> token -> replace -> card -> done` 完整流式状态机与财报拆解卡片渲染测试。

## Acceptance criteria

1. **彻底瘦身断言**：首页仅可见「投研搭子」与「我的自选与持仓」2 个导航入口，不再渲染 ML 调参表单、因子库、模拟盘撮合或旧量化 Tab。
2. **契约逐字段对齐**：所有请求路径、查询参数、DTO 字段、SSE 事件名 100% 匹配 `API_CONTRACT.md`。
3. **前端全绿门禁**：`npm run typecheck`、`npx vitest run`、`npm run build` 全部通过（日志重定向至 `logs/`），结果写入 `SUMMARY.md` 后提交分支。
