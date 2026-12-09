# StockQuant Agent — 阶段里程碑与 Dependency Wave 排期

> 本表由主协调者维护，明确各阶段依赖顺序、可并行 Wave 与共享资源所有者。

## 里程碑概览

| 阶段 | 阶段目录 | 业务目标 | 状态 | 前置依赖 |
| --- | --- | --- | --- | --- |
| `Phase 01` | `.archive/phases/01-quant-agent-mvp/` | A 股核心 ETF 量化研发（Walk-Forward + 稳健性门禁）+ LangGraph 反思闭环 + 纯自动模拟盘 + 专业量化工作台（含 Wave 4.5） | `verified` | 无 |
| `Phase 02` | `.archive/phases/02-alpha-and-wheels/` | 经典无量纲安全因子库 + 统一单步引擎 + 跨运行假设记忆池 + 多专家风控辩论引证 + 财搭子异动雷达与自然语言复盘（Spec `0003`） | `verified` | `Phase 01` |
| `Phase 03` | `.planning/phases/03-rolling-ml-alpha/` | Python 滚动机器学习多因子引擎（`Ridge` + `LightGBM`、严格标签隔离的 Walk-Forward 滚动训练、OOS IC/RankIC/ICIR 诊断与模拟盘自动重训） | `in_progress` | `Phase 02` |
| `Phase 04` | `.planning/backlog/` | 美股 `MarketAdapter`、沪深 300/中证 500 个股池、飞书/邮件定时日报与实盘桥接 | `pending` | `Phase 03` |

## Dependency Wave 排期规则

- **串行原则**：存在共享表结构迁移、公共路由/配置文件修改或上下游数据依赖的切片，必须划入不同 Wave 串行合入。
- **并行原则**：仅当两个切片的修改文件、端口、测试库与迁移编号完全正交时，才允许在同一 Wave 并行派发。

### Phase 03 Wave 划分（`03-rolling-ml-alpha`，2-Wave 高并发 DAG）

| Wave | 切片 | 并行性 | 共享资源/端口所有者 | 状态 |
| --- | --- | --- | --- | --- |
| `Wave 1` | `01-ml-dataset-and-rolling-engine` / `02-ml-alpha-workbench-ui` | **双路并行**（前后端与迁移零重叠） | `01` 独占 `pyproject.toml`、`backend/quant/ml_*`、Migration `009`、`backend/app.py` ML 路由、`18011`；`02` 独占 `frontend/`、`15173`（严格按 `API_CONTRACT.md` 开发） | `verified` |
| `Wave 2` | `03-ml-walkforward-gate-and-paper-eod`（ML Walk-Forward/稳健性门禁与模拟盘因果重训） | 串行收官（`Blocked by: 01`） | 独占 `backend/paper/` 因果重训接入、ML 门禁与晋升闭环、`18012` | `ready` |

### Phase 02 Wave 划分（`02-alpha-and-wheels`，3-Wave 高并发 DAG）

| Wave | 切片 | 并行性 | 共享资源/端口所有者 | 状态 |
| --- | --- | --- | --- | --- |
| `Wave 1` | `01-factor-library-and-stepper` / `02-market-anomaly-radar` / `03-research-knowledge-memory` | **三路并行**（目录与迁移零重叠） | `01` 独占 `backend/quant/` + `18006` + `app.py` 因子路由；`02` 独占 `backend/market/` + `18007` + `app.py` 异动路由；`03` 独占 `backend/agent/` + Migration `006` + `18008`（不改 `app.py`） | `verified` |
| `Wave 2` | `04-multi-expert-risk-debate` / `05-workbench-phase2-ux` | **双路并行**（前后端物理隔离） | `04` 独占 `backend/agent/` 风控/引证 + Migration `007` + `18009`；`05` 独占 `frontend/` + `15173`（严格按 `API_CONTRACT.md` 开发） | `verified` |
| `Wave 3` | `06-paper-stepper-overlay-and-reviews`（模拟盘单步同源、风控叠加与复盘归因） | 串行收官 | 独占 `backend/paper/` + Migration `008` + `18010`，全栈同源与真实行情联调收官 | `verified` |

### Phase 01 Wave 划分（`01-quant-agent-mvp`，高并发 3-Wave 优化 DAG）

| Wave | 切片 | 并行性 | 共享资源/端口所有者 | 状态 |
| --- | --- | --- | --- | --- |
| `Wave 1` | `tickets/01-market-sync-and-hygiene.md`（行情适配、数据质量门禁与本地数仓） | 串行基线 | 独占后端初始化、Migration `001`、端口 `18001` | `verified` |
| `Wave 2` | `tickets/02-sandbox-and-cn-backtest.md` / `tickets/06-quant-web-workbench.md` | **双路并行**（目录 100% 零重叠） | `02` 独占 `backend/quant/` + Migration `002` + `18002`；`06` 独占 `frontend/` + `15173`（按 `API_CONTRACT.md` 契约开发） | `verified` |
| `Wave 3` | `tickets/03-walkforward-and-promotion-gate.md` / `tickets/05-langgraph-research-agent.md` | **双路并行**（目录与迁移号零重叠） | `03` 独占 `backend/quant/` 门禁 + Migration `003` + `18003`；`05` 独占 `backend/agent/` + Migration `005` + `18005` | `verified` |
| `Wave 4` | `tickets/04-auto-paper-trading-ledger.md`（纯自动模拟盘账本 + 全栈端到端联调收官） | 串行收官 | 独占 `backend/paper/` + Migration `004` + `18004`，并由协调者统一全栈集成验收 | `verified` |
