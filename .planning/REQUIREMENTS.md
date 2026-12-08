# StockQuant Agent — 需求总表与 MVP 验收清单

> 需求变更需经主协调者确认后更新本表与对应 `docs/specs/`；开发过程仅从本表及阶段 `tickets/` 领票。

## 1. 功能需求总表

| 需求 ID | 模块 | 需求描述 | 对应 Spec | 优先级 | 状态 |
| --- | --- | --- | --- | --- | --- |
| `REQ-001` | `market` | `MarketAdapter`（A 股 ETF 实现 + 美股契约）、AKShare/Baostock 校验同步、数据质量门禁与 DuckDB/SQLite 持久化 | `docs/specs/0002-quant-agent-mvp.md` | `P0` | `ready-for-agent` |
| `REQ-002` | `quant` | `SandboxRunner` 受控信号沙箱（AST 白名单、超时、防未来函数）与 A 股确定性撮合回测引擎（`Decimal` 账本） | `docs/specs/0002-quant-agent-mvp.md` | `P0` | `pending` |
| `REQ-003` | `quant` | 滚动 Walk-Forward（3+ 窗口）、参数 `±10%` 稳健性检验、分市况/水下回撤归因、`trials_count` 与晋升门禁 | `docs/specs/0002-quant-agent-mvp.md` | `P0` | `pending` |
| `REQ-004` | `paper` | 纯自动模拟盘持久化账本、T+1 跨日解冻、幂等日终批处理（`run-eod`）与基准归因看板 | `docs/specs/0002-quant-agent-mvp.md` | `P0` | `pending` |
| `REQ-005` | `agent` | 极薄 LangGraph 4 节点策略研发与反思闭环（上限 3 轮）、多模型路由、Token/成本统计与 SSE 事件流 | `docs/specs/0002-quant-agent-mvp.md` | `P0` | `pending` |
| `REQ-006` | `web` | Vite + React + TradingView Lightweight Charts 专业量化工作台（对话/轨迹、回测诊断、模拟盘看板） | `docs/specs/0002-quant-agent-mvp.md` | `P0` | `pending` |

## 2. 非功能与工程门禁需求

- **量化防作弊与过拟合**：撮合与风控引擎对 Agent 不可篡改；脏数据硬阻断；未过 Walk-Forward 与稳健性门禁禁止晋升 `PAPER_ACTIVE`。
- **幂等与精度**：同步、晋升、日终批处理强制 `Idempotency-Key` 幂等；资金/价格/份额/费用账本严格使用 `Decimal`。
- **可观测性**：关键写操作与异常路径保留 `X-Request-Id`，Agent 研发运行落盘精确 Token 与估算成本。

## 3. MVP 总体验收清单

- [ ] 单一主测试接缝（FastAPI HTTP+SSE + 外缘 `MarketDataSource`/`LLMProvider` Stub）全量通过并留存 `logs/` 证据
- [ ] 空库初始化与增量迁移均已验证，DuckDB 单写口与 SQLite WAL 无锁冲突
- [ ] `node scripts/sync-doc-toc.mjs --check` 与 `STATE.md <= 100` 行校验全部通过
