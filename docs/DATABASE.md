# 数据库与迁移规范（DATABASE）

> 本文档为数据模型与迁移的静态真相源，默认只读。读取前先看前 30 行目录再按行号切片；修改后必须运行 `node scripts/sync-doc-toc.mjs`。

## 快速定位目录

- 通用建表与类型约定：L13–L18
- 迁移文件与版本控制：L19–L24
- 幂等与审计表约定：L25–L29
- 核心表目录：L30–L44
- 并发与索引验证要求：L45–L48

## 通用建表与类型约定

- **主键与标识**：业务对外标识与内部自增/雪花主键分离，避免暴露连续自增 ID。
- **时间与时区**：全链路统一使用约定基准时区（如 UTC 或 `+08:00`），数据库会话、连接池与应用层时间源保持一致。
- **字符集与大小写**：精确编码/单号字段使用区分大小写与前导零的排序规则（如 `BINARY` / `utf8mb4_0900_bin` 或等效类型）。

## 迁移文件与版本控制

- **只增不改原则**：已合入主线的迁移脚本严禁修改或重排，结构演进一律通过新增迁移版本完成。
- **并行防冲突**：多切片并行时，迁移版本号由主协调者统一分配或按 Wave 串行合入，禁止不同分支抢占同一版本号。
- **空库与升级双验证**：每次涉及表结构或索引变更，必须同时验证“空库全量初始化”与“已有数据基线增量升级”。

## 幂等与审计表约定

- **幂等占位表**：建议保留统一的 `operation_receipt`（或等效幂等记录表），以 `(actor_scope, idempotency_key)` 为唯一键，持久化 `request_hash`（SHA-256）与响应快照。
- **状态流转审计**：核心业务实体的关键状态变更需记录操作者、时间戳与关联 `request_id`。

## 核心表目录

| 表名 | 用途 | 关键索引 / 唯一约束 | 所属模块 |
| --- | --- | --- | --- |
| `market_bars_daily`（DuckDB） | 日线行情（前复权/不复权/涨跌停/停牌） | `PRIMARY KEY(market, symbol, trade_date)` | `market` |
| `trading_calendar`（DuckDB） | 市场交易日历 | `PRIMARY KEY(market, trade_date)` | `market` |
| `strategy`（SQLite） | 策略主实体与当前生命周期状态 | `PRIMARY KEY(id)`, `INDEX(status)` | `quant` |
| `strategy_version`（SQLite） | 不可变策略信号代码版本与参数快照 | `PRIMARY KEY(id)`, `UNIQUE(strategy_id, version_no)` | `quant` |
| `research_run`（SQLite） | Agent 研发会话、节点轨迹与 Token 成本 | `PRIMARY KEY(id)`, `INDEX(created_at)` | `agent` |
| `backtest_report`（SQLite） | IS/OOS 回测指标、净值与门禁判定 | `PRIMARY KEY(id)`, `INDEX(strategy_version_id)` | `quant` |
| `paper_portfolio`（SQLite） | 纯自动模拟盘账户与当前现金 | `PRIMARY KEY(id)`, `UNIQUE(active_strategy_version_id)` | `paper` |
| `paper_order` / `paper_fill`（SQLite） | 模拟盘委托单（含拒单原因）与成交明细 | `PRIMARY KEY(id)`, `INDEX(portfolio_id, trade_date)` | `paper` |
| `paper_nav_snapshot`（SQLite） | 模拟盘每日净值、回撤与基准对比快照 | `UNIQUE(portfolio_id, trade_date)` | `paper` |
| `operation_receipt`（SQLite） | 写操作幂等占位与重放 | `UNIQUE(actor_scope, idempotency_key)` | `core` |

## 并发与索引验证要求

- 涉及锁序、唯一约束冲突、事务回滚与关键查询索引的逻辑，必须在真实数据库引擎（而非仅内存 Mock）上完成并发与回归测试。
