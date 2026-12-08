# StockQuant Agent — 阶段里程碑与 Dependency Wave 排期

> 本表由主协调者维护，明确各阶段依赖顺序、可并行 Wave 与共享资源所有者。

## 里程碑概览

| 阶段 | 阶段目录 | 业务目标 | 状态 | 前置依赖 |
| --- | --- | --- | --- | --- |
| `Phase 01` | `.planning/phases/01-quant-agent-mvp/` | A 股核心 ETF 量化研发（Walk-Forward + 稳健性门禁）+ LangGraph 反思闭环 + 纯自动模拟盘 + 专业量化工作台 | `planned` | 无 |
| `Phase 02` | `.planning/phases/02-research-rag-and-us/` | 财搭子式多专家新闻/财报 RAG 投研因子、沪深 300/中证 500 个股池、美股 `MarketAdapter` 与飞书/邮件日报 | `pending` | `Phase 01` |

## Dependency Wave 排期规则

- **串行原则**：存在共享表结构迁移、公共路由/配置文件修改或上下游数据依赖的切片，必须划入不同 Wave 串行合入。
- **并行原则**：仅当两个切片的修改文件、端口、测试库与迁移编号完全正交时，才允许在同一 Wave 并行派发。

### Phase 01 Wave 划分（`01-quant-agent-mvp`）

| Wave | 切片 | 并行性 | 共享资源/端口所有者 | 状态 |
| --- | --- | --- | --- | --- |
| `Wave 1` | `tickets/01-market-sync-and-hygiene.md`（行情适配、数据质量门禁与本地数仓） | 串行基线 | 独占后端初始化、Migration `001`、端口 `18001` | `verified` |
| `Wave 2` | `tickets/02-sandbox-and-cn-backtest.md`（受控信号沙箱与 A 股确定性撮合回测） | 串行 | 独占 `quant` 核心、Migration `002`、端口 `18002` | `ready-for-agent` |
| `Wave 3` | `tickets/03-walkforward-and-promotion-gate.md`（Walk-Forward、参数稳健性与晋升门禁） | 串行 | 独占评估门禁、Migration `003`、端口 `18003` | `pending` |
| `Wave 4` | `tickets/04-auto-paper-trading-ledger.md` / `tickets/05-langgraph-research-agent.md` | **可并行**（隔离工作树） | `04` 独占 `paper` + Migration `004` + `18004`；`05` 独占 `agent` + Migration `005` + `18005` | `pending` |
| `Wave 5` | `tickets/06-quant-web-workbench.md`（Vite + React 专业量化工作台） | 串行收官 | 独占前端工作台目录、前端端口 `15173` / 后端 `18006` | `pending` |
