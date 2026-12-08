# 02-sandbox-and-cn-backtest — 受控信号沙箱与 A 股确定性撮合回测引擎

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`01-market-sync-and-hygiene`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L31–L59`、`L66–L96`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L13–L35`）、`docs/DATABASE.md`（`L13–L48`）

## 并行隔离边界

- **工作树 / 分支**：基于 Wave 1 合入后的基线；分支 `feat/02-sandbox-and-cn-backtest`
- **独占 / 共享文件**：独占 `quant` 模块、SQLite 迁移 `002`（`strategy`、`strategy_version`）与回测 API 路由
- **端口 / 测试库隔离**：测试端口 `18002`；使用独立临时 DuckDB/SQLite 目录

## What to build

实现确定性量化回测引擎与受控信号代码沙箱的端到端闭环：

1. 抽象 `SandboxRunner` 接口并实现 Phase 1 的 `SubprocessSandbox`：
   - 静态 AST 白名单校验，拦截 `os`/`sys`/`subprocess`/`socket`/`open`/`eval`/`exec`/`__import__` 等高危节点；
   - 强制标准信号签名 `generate_target_weights(history_df, current_positions, params) -> dict[str, float]`；
   - 按交易日步进仅向信号函数喂入截至 `t` 日的历史切片（从结构上杜绝未来函数）；校验目标权重非负且总和 `<= 1.0`；强制执行超时（默认 `5s`）。
2. 实现 A 股 ETF 确定性撮合引擎：买入按 `100` 股一手向下取整、T+1 冻结（当日买入次日开盘前解冻）、涨停买单拒单、跌停卖单拒单、停牌拒单、可配佣金（默认万三、最低 `5.00` 元）与滑点（默认 `5 bps`），所有资金/持仓/费用账本严格使用 `Decimal` 精确结算。
3. 落地策略与不可变版本持久化，暴露基础回测入口 `POST /api/v1/strategies/{strategy_id}/backtest`，通过 FastAPI HTTP 接缝完成端到端验收。

## Acceptance criteria

- [ ] **场景 1（正常撮合与资金守恒）**：运行合法均线/动量 ETF 策略回测，验证买入为 100 股整数倍、佣金（含最低 5 元保底）与滑点精确扣减、每日净值曲线与期末现金+持仓市值精确守恒（零浮点漂移）。
- [ ] **场景 2（A 股微观规则真实性）**：在含涨停、跌停、停牌及连续买卖信号的测试行情夹具上运行回测，验证当日买入份额当日不可卖出（T+1）、涨停买单/跌停卖单/停牌单均标记 `REJECTED` 并附明确 `reject_reason`。
- [ ] **场景 3（沙箱安全与权重拦截）**：提交含非法 import（如 `os`）、文件读写、非法权重（负值或总和 > 1）的策略代码返回 `400 SANDBOX_VIOLATION`；提交死循环代码触发 `408 SANDBOX_TIMEOUT`。
- [ ] **场景 4（结构性防未来函数）**：策略在 `t` 日试图访问 `t+1` 日行情索引时无法获取未来数据，不会产生未来函数收益泄漏。
