# 架构设计（ARCHITECTURE）

> 本文档为系统级静态架构真相源，默认只读。读取前先看前 30 行目录再按行号切片；修改后必须运行 `node scripts/sync-doc-toc.mjs`。

## 快速定位目录

- 系统边界与技术栈：L13–L19
- 模块划分与依赖方向：L20–L29
- 事务与并发边界：L30–L35
- 外部依赖与隔离策略：L36–L40
- 当前有效架构决策：L41–L45

## 系统边界与技术栈

- **服务形态**：单体模块化后端（FastAPI）+ 专业量化 Web 工作台（Vite + React SPA），面向个人本地部署
- **核心运行时与框架**：Python 3.11+（FastAPI + LangGraph 极薄编排 + pandas/numpy + scikit-learn/lightgbm）+ TypeScript（Vite + React + TradingView Lightweight Charts）
- **持久化与中间件**：DuckDB（列式日线行情与因子数仓，收敛为单一写入口避免锁冲突）+ SQLite WAL（策略、回测、模拟盘账本与 LangGraph Checkpoint）
- **部署与工作树隔离**：每个并行开发工作树使用独立端口、独立本地数据目录（DuckDB/SQLite）与独立环境变量，互不污染。

## 模块划分与依赖方向

| 模块 | 职责边界 | 依赖方向 | 对应 Spec |
| --- | --- | --- | --- |
| `market` | `MarketAdapter` 抽象（A股 ETF 实现 + 美股契约）、AKShare+Baostock 校验同步、数据质量门禁与 DuckDB 查询、量价异动扫描 | 不依赖 Agent 或表现层 | `docs/specs/0002-quant-agent-mvp.md`、`docs/specs/0003-alpha-wheels-and-agent-loop.md` |
| `quant` | 确定性回测/风控引擎（T+1/涨跌停/费用滑点/Walk-Forward/参数稳健性）、无量纲安全因子库、滚动机器学习多因子引擎、统一单步引擎、`SandboxRunner` | 仅依赖 `market` 只读快照 | `docs/specs/0002-quant-agent-mvp.md`、`docs/specs/0003-alpha-wheels-and-agent-loop.md`、`docs/specs/0004-rolling-ml-alpha-engine.md` |
| `paper` | 纯自动模拟盘账户、订单/成交/净值账本、幂等日终批处理（支持 `RiskOverlay` 缩放、ML 因果重训与归因复盘） | 调用 `market` 与 `quant` 信号/撮合 | `docs/specs/0002-quant-agent-mvp.md`、`docs/specs/0003-alpha-wheels-and-agent-loop.md`、`docs/specs/0004-rolling-ml-alpha-engine.md` |
| `agent` | LangGraph 极薄状态机、跨运行假设记忆池、多专家风控辩论与 `EvidenceStore`、OpenAI 兼容多模型路由、Token/成本统计 | 调用 `market`、`quant` 与 `paper` 工具 | `docs/specs/0002-quant-agent-mvp.md`、`docs/specs/0003-alpha-wheels-and-agent-loop.md` |
| `api / web` | FastAPI HTTP+SSE 路由校验、Vite+React 专业量化图表/滚动 ML 模型工作台/风控面板/异动归因/Agent 轨迹工作台 | 调用下层领域服务，不含资金计算 | `docs/specs/0002-quant-agent-mvp.md`、`docs/specs/0003-alpha-wheels-and-agent-loop.md`、`docs/specs/0004-rolling-ml-alpha-engine.md` |

## 事务与并发边界

- **短事务原则**：数据库写事务仅包含状态校验与持久化写入；第三方 API 调用、消息推送、耗时计算一律置于事务之外。
- **固定加锁顺序**：多表并发更新时，所有写入口必须按全局约定的表与主键升序加锁（具体锁序见 `.planning/STATE.md`）。
- **乐观锁与幂等**：并发敏感实体使用版本号（如 `expectedVersion`）或条件更新；可重试写入口使用幂等键占位。

## 外部依赖与隔离策略

- 所有外部服务调用（支付、短信、地图、第三方 Webhook）必须通过防腐层接口隔离，测试环境使用可控替身或独立沙箱。
- 失败重试需区分可重试网络超时与不可重试业务拒绝，禁止无限重试。

## 当前有效架构决策

- 重大架构或跨模块契约变更，需按 `.planning/templates/adr.md` 记录决策并同步本节。
- **Phase 2+ 开源轮子复用边界（不重复造轮子）**：以 Phase 1 确定性撮合/防过拟合底座为核心，后续分别吸收 `microsoft/Qlib`（经典有效因子算子库）、`microsoft/RD-Agent`（Co-STEER 跨运行假设与成败记忆池）与 `TauricResearch/TradingAgents`（多专家辩论提纯为仓位/尾部风控开关），并遵循 `HKUDS/AI-Trader` 无污染样本外评测防线与 QMT/PTrade/QuantConnect 实盘桥接路线（详情见 `.planning/backlog/phase-02-reusable-wheels.md`）。
