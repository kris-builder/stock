# 04-SUMMARY — 纯自动模拟盘账本与幂等日终批处理

- **关联子票** `tickets/04-auto-paper-trading-ledger.md`
- **Source Branch / Source Commit** `feat/04-auto-paper-trading-ledger` / `6afaabab5011b5ece584e3e346c4e919293c7d48`
- **交付状态** `dev-complete`

## 1. 变更文件清单

- `backend/migrations/004_paper_trading.sqlite.sql` 新建持仓、订单、成交和净值快照，沿用既有模拟盘账户。
- `backend/paper/` 提供结算、列表和看板接口。结算使用历史前复权信号、当日不复权行情撮合与估值，原子提交账本和幂等回执。
- `backend/app.py` 挂载路由并通过 `paper_execution_terms` 配置佣金和滑点。
- `backend/tests/test_paper_trading.py` 通过真实 HTTP 应用入口验证迁移、自动撮合、并发重放、回滚和看板。
- `.planning/STATE.md` 记录日终结算的行情口径、日期约束和事务边界。

## 2. 验证与测试证据

| 验证项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| HTTP 定向集成测试 | `pytest backend/tests/test_paper_trading.py -v > logs/wave4-04-test.log 2>&1` | `0` | 6/6 通过，1 条 LangGraph 依赖警告 | `logs/wave4-04-test.log` |

- 同一命令的 TDD 红灯运行收集 5 项，5 项失败，退出码为 `1`。日志路径保留最后一次运行结果。
- **未验证项 / 阻塞** 全量套件和真实上游行情未运行。独立审查待协调者安排。

## 3. 偏差登记与知识晋升（Deviations & Promotion）

- **偏离原 Spec / Ticket 的改动** 无。同日重放按票据与 API 契约返回 HTTP 200 及原始结算结果。成交后的加权持仓成本计入买入佣金，部分卖出按份额比例扣除成本。
- **需晋升的长期规则** 已同步至 `.planning/STATE.md`。同日结算重放原订单与快照，新日期在写入前复核已提交的最新结算日。
