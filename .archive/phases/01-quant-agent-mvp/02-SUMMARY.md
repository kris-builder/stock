# 02-SUMMARY — 受控信号沙箱与 A 股 ETF 回测

- **关联子票**：`tickets/02-sandbox-and-cn-backtest.md`
- **Source Branch / Source Commit**：`feat/02-sandbox-and-cn-backtest` / `f26697128e2c60d17286254945c65b01b26842cf`
- **交付状态**：`dev-complete`，待独立审查。

## 1. 变更文件清单

- `backend/quant/sandbox.py`、`backend/quant/sandbox_worker.py`：可替换的沙箱接口、逐日数据传递、AST 与数值 API 白名单、进程内存和 5 秒时限、权重校验。
- `backend/quant/matching.py`、`backend/quant/backtest.py`：收盘信号驱动次日开盘撮合，校验涨跌停、停牌、T+1、买入手数与可用现金。用 Decimal 记账，并保留 `BacktestEvaluator` 扩展接口。
- `backend/quant/requests.py`、`backend/app.py`：策略、版本、基础回测五个 HTTP 入口。报告返回 `BACKTEST_ONLY` 与三个门禁空值。
- `backend/quant/strategy_store.py`、`backend/migrations/002_strategy.sqlite.sql`：同一 WAL 账本保存策略、不可变版本、尝试次数和成功报告。
- `backend/tests/test_quant_backtest.py`：临时双库和真实沙箱的 HTTP 测试，以及 HTTP 每日单次调仓无法产生的同日买卖撮合用例。
- `.planning/STATE.md`：同步迁移水位、行情与记账口径、涨跌停数据待决项。

## 2. 验证与测试证据

| 验证项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| TDD 红灯 | `pytest backend/tests/test_quant_backtest.py -v > logs/wave2-02-test.log 2>&1` | `1` | 0/18 通过，策略路由尚未注册，返回 404 | `logs/wave2-02-test.log`，后续运行覆盖 |
| 最终定向回归 | `pytest backend/tests/test_quant_backtest.py -v > logs/wave2-02-test.log 2>&1` | `0` | 22/22 通过，覆盖空库与 Wave 1 回执升级、持久化、并发版本、拒单、费用与资金守恒、沙箱超时和未来索引拦截 | `logs/wave2-02-test.log` |

- **未验证项 / 阻塞**：真实 AKShare/Baostock 行情和 Linux 沙箱内存限制未实测。独立 Reviewer 审查待协调者安排。

## 3. 偏差登记与知识晋升（Deviations & Promotion）

- **偏离原 Spec / Ticket 的改动**：涨跌停字段为空时跳过对应限制，待补齐可验证的行情来源或推导规则。回测按已落库序列对齐交易日，共同缺失的交易日取决于 Wave 1 的入库门禁。前复权行情沿用仓库快照，未验证复权因子的历史可得性。
- **实现口径**：以执行日开盘净值和不复权价格确定目标股数，资金不足整单拒绝。佣金保留费率乘积精度，滑点字段为每股绝对价差。年化按 252 个交易日，胜率为净值上涨日占比。`walk_forward` 请求字段传入评估接口，Wave 2 评估器始终返回基础回测报告。
- **已晋升至 `.planning/STATE.md` 的长期规则**：前复权信号、不复权撮合与估值，进入沙箱前递增尝试次数，失败保留最近成功报告。
