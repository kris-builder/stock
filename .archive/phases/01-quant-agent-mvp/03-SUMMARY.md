# 03-SUMMARY — 滚动样本外回测与模拟盘晋升

- **关联子票** `tickets/03-walkforward-and-promotion-gate.md`
- **Source Branch / Source Commit** `feat/03-walkforward-and-promotion-gate` / `8d0142fee59bf3f0cbf905ecad3cc9afdcc666fd`
- **交付状态** `dev-complete`
- **独立审查** 复审通过

## 1. 变更文件清单

- `backend/quant/backtest.py` 实现滚动样本外回测、净值和持仓跨段延续、分市况归因、参数稳健性与晋升门禁。
- `backend/quant/strategy_store.py` 和 `backend/migrations/003_walkforward_promote.sqlite.sql` 持久化门禁尝试、报告和策略状态，在同一 SQLite 事务中提交模拟盘账户与幂等回执。
- `backend/app.py` 和 `backend/quant/requests.py` 装配默认评估器和晋升路由。
- `backend/tests/test_walkforward_promote.py` 和 `backend/tests/test_quant_backtest.py` 覆盖 300 个交易日回测、门禁拒绝、并发同键晋升、回执冲突、升级迁移与基础回测兼容性。
- `.planning/STATE.md` 同步样本外口径、门禁并发规则和事务边界。

## 2. 验证与测试证据

| 验证项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| 定向测试 | `pytest backend/tests/test_walkforward_promote.py backend/tests/test_quant_backtest.py -v > logs/wave3-03-test.log 2>&1` | `0` | 29/29 通过，含 22 项 Wave 2 测试 | `logs/wave3-03-test.log` |

- **TDD 红灯** 同一命令在实现前退出码为 1，首批 4 个新增场景均失败。表中日志为最终绿灯结果。
- **未验证项** 真实行情与全量测试留给阶段验收。本次定向测试使用 Stub 行情和真实 DuckDB、SQLite、沙箱和 FastAPI 应用。晋升同键并发有自动测试，重叠回测的报告排序和状态更新经过静态复审。

## 3. 偏差登记与知识晋升（Deviations & Promotion）

- **测试调整** Wave 2 的报告持久化用例改走默认基础回测。原用例以 7 个交易日显式请求样本外回测，该输入现按契约返回 `422 INSUFFICIENT_MARKET_DATA`，由新增测试单独覆盖。
- **Spec 与接口契约差异** Spec 第 75 行提到完整 IS/OOS 指标。既定返回结构沿用 `API_CONTRACT.md` 第 3 节，`metrics` 与 `walk_forward.oos_metrics` 同为样本外口径，确保顶层指标与拼接净值和成交一致。各折提供 IS 日期范围，缺少独立 IS 指标。
- **实现口径已晋升** `.planning/STATE.md` 记录 30 个交易日预热、3 个样本外窗口、基准 ±5% 的市况界线、−15% 的大幅亏损界线、扰动失败的落库方式及原子晋升事务。
