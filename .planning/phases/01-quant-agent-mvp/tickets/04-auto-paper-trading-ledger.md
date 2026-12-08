# 04-auto-paper-trading-ledger — 纯自动模拟盘账本与幂等日终批处理

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`03-walkforward-and-promotion-gate`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L19–L21`、`L44–L53`、`L66–L96`）
- **跨切片统一契约**：`.planning/phases/01-quant-agent-mvp/API_CONTRACT.md`（必须逐字段匹配第 1、6 节 DTO、枚举、错误码与十进制字符串精度）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L20–L35`）、`docs/DATABASE.md`（`L25–L48`）

## 并行隔离边界

- **工作树 / 分支**：基于 Wave 3 合入后的 `phase/01-quant-agent-mvp`；分支 `feat/04-auto-paper-trading-ledger`
- **独占 / 共享文件**：独占 `backend/paper/`、`backend/migrations/004_paper_trading.sqlite.sql`、`backend/tests/test_paper_trading.py`，并在 `backend/app.py` 挂载 `/api/v1/paper/*` 路由
- **端口 / 测试库隔离**：测试端口 `18004`；使用独立临时 DuckDB/SQLite 目录

## What to build

构建纯自动模拟盘持久化账本与盘后幂等批处理闭环（严格对齐 `API_CONTRACT.md` 第 1、6 节）：

1. **兼容 Migration `003` 的持久化账本（Migration `004`）**：`paper_portfolio` 表已由 Migration `003` 建立（`id, strategy_id, active_strategy_version_id UNIQUE, initial_cash, cash, status, created_at, updated_at`），**严禁破坏或重建该表**；Migration `004` 新增 `paper_position`、`paper_order`、`paper_fill`、`paper_nav_snapshot`（`UNIQUE(portfolio_id, trade_date)`），全部资金/价格/净值/回撤字段使用精确 `Decimal` 字符串存储。
2. **防未来函数与确定性日终批处理（`POST /api/v1/paper/portfolios/{portfolio_id}/run-eod`）**：
   - 强制校验 `Idempotency-Key`（缺失返回 `400 MISSING_IDEMPOTENCY_KEY`），结合 `operation_receipt` 校验 `request_hash`（冲突返回 `409 IDEMPOTENCY_KEY_CONFLICT`，同键重放原响应）；不存在账户返回 `404 PORTFOLIO_NOT_FOUND`；若 `as_of_date` 不在 `trading_calendar` 返回 `409 NOT_TRADING_DAY`；若该 `as_of_date` 已在 `paper_nav_snapshot` 结算过则幂等返回原快照（不重复下单扣款）；若传入早于最后结算日的历史交易日返回 `409 OUT_OF_ORDER_SETTLEMENT_DATE`（或等效清晰 `409`）。
   - **交易日结算流程（严禁未来函数，直接复用 `backend/quant/matching.py` 与 `SandboxRunner`）**：
     1) 日初将前一结算日留存的 `frozen_qty` 自动解冻合入 `available_qty`；
     2) 仅取严格早于 `as_of_date`（`trade_date < as_of_date`）的前复权历史行情喂入 `SandboxRunner` 生成当日开盘目标权重（若之前无历史行情则保持空仓目标）；
     3) 使用 `backend/quant/matching.Portfolio` 按 `as_of_date` 不复权开盘价（`raw`）及 A 股规则（100 股一手、T+1 冻结、涨跌停/停牌拒单、可配佣金/滑点）撮合记账；
     4) 以 `as_of_date` 不复权收盘价估值持仓，计算净值、`drawdown` 与归一化 `benchmark_equity`（按初始资金与 `510300.SH` `qfq` 收盘价序列），同一 SQLite 事务提交 `paper_portfolio.cash`、`paper_position`、`paper_order`、`paper_fill`、`paper_nav_snapshot` 与 `operation_receipt`。
3. **模拟盘列表与看板接口**：暴露 `GET /api/v1/paper/portfolios` 与 `GET /api/v1/paper/portfolios/{portfolio_id}/dashboard`（含 `positions` 可用/冻结分离、`avg_cost`、`unrealized_pnl`、`nav_curve`、`monthly_returns`、`orders`），逐字段对齐 `API_CONTRACT.md` 与 `frontend/src/contract.ts`。

## 负边界与严禁事项（Forbidden Scope）

- **严禁触碰**：`frontend/`、`backend/market/*`（只读）、`backend/agent/*`、`backend/quant/*`（只读复用 `matching.py`/`sandbox.py`/`backtest.py`）、`pyproject.toml`、`docs/*`、`.planning/backlog/*`、`.archive/*`。
- **定向验证命令**：开发完成后仅运行定向单测并重定向日志：
  `pytest backend/tests/test_paper_trading.py -v > logs/wave4-04-test.log 2>&1`
- **交付动作**：将实际执行的命令、退出码、通过数、日志路径与 `Deviations & Promotion` 写入 `.planning/phases/01-quant-agent-mvp/04-SUMMARY.md` 后 `git commit`（严禁 push `main` 或 `--no-verify`）。

## Acceptance criteria

- [ ] **场景 1（多日连续自动撮合与 T+1 解冻）**：连续推进 3 个交易日调用 `/run-eod`，验证首日买入份额计入 `frozen_qty`、次日自动解冻转 `available_qty` 并可卖出，账户现金+持仓市值与净值快照精确一致。
- [ ] **场景 2（同日重跑与非交易日边界）**：对已结算的同一 `as_of_date` 重复调用 `/run-eod` 返回幂等原快照（不重复下单扣款）；传入休市日返回 `409 NOT_TRADING_DAY`。
- [ ] **场景 3（看板归因数据完整性）**：调用 `/dashboard` 返回完整的净值 vs 基准序列、最大回撤、水下回撤点位与每笔成交/拒单记录。
