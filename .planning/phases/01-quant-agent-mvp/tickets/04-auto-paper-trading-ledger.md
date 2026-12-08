# 04-auto-paper-trading-ledger — 纯自动模拟盘账本与幂等日终批处理

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`03-walkforward-and-promotion-gate`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L19–L21`、`L44–L53`、`L66–L96`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L20–L35`）、`docs/DATABASE.md`（`L25–L48`）

## 并行隔离边界

- **工作树 / 分支**：基于 Wave 3 合入后的基线；分支 `feat/04-auto-paper-trading-ledger`（可与 `05` 并行）
- **独占 / 共享文件**：独占 `paper` 模块、SQLite 迁移 `004`（`paper_portfolio`、`paper_order`、`paper_fill`、`paper_nav_snapshot`）与 `/api/v1/paper/*` 路由
- **端口 / 测试库隔离**：测试端口 `18004`；使用独立临时 DuckDB/SQLite 目录

## What to build

构建纯自动模拟盘持久化账本与盘后幂等批处理闭环：

1. 持久化模拟盘账户现金、持仓明细（含 `available_qty` 与 `frozen_qty`）、委托单（含 `REJECTED` 拒单原因）、成交明细与每日净值/回撤/基准对比快照（全部 `Decimal` 精度）。
2. 暴露 `POST /api/v1/paper/portfolios/{portfolio_id}/run-eod`（输入 `as_of_date` 与 `Idempotency-Key`）：校验 `as_of_date` 为有效交易日、自动解冻前一交易日 T+1 冻结份额、调用活跃策略信号沙箱生成目标权重、按确定性 A 股规则撮合记账并落盘当日 `paper_nav_snapshot`。
3. 暴露 `GET /api/v1/paper/portfolios/{portfolio_id}/dashboard`，输出当前现金、持仓、累计净值 vs 沪深 300 基准曲线、水下回撤序列、月度收益矩阵与成交历史。

## Acceptance criteria

- [ ] **场景 1（多日连续自动撮合与 T+1 解冻）**：连续推进 3 个交易日调用 `/run-eod`，验证首日买入份额计入 `frozen_qty`、次日自动解冻转 `available_qty` 并可卖出，账户现金+持仓市值与净值快照精确一致。
- [ ] **场景 2（同日重跑与非交易日边界）**：对已结算的同一 `as_of_date` 重复调用 `/run-eod` 返回幂等原快照（不重复下单扣款）；传入休市日返回 `409 NOT_TRADING_DAY`。
- [ ] **场景 3（看板归因数据完整性）**：调用 `/dashboard` 返回完整的净值 vs 基准序列、最大回撤、水下回撤点位与每笔成交/拒单记录。
