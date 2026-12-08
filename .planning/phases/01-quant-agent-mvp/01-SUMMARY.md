# 01-SUMMARY — 行情同步与数据质量门禁

- **关联子票** `tickets/01-market-sync-and-hygiene.md`
- **Source Branch / Source Commit** `feat/01-market-sync-and-hygiene` / `d9d43768870dbe427593454c528ac179d635c509`
- **交付状态** `dev-complete`

## 1. 变更文件清单

- `pyproject.toml` 与 `.gitignore` 建立 Python 3.11+ 后端依赖与本地运行目录隔离。
- `backend/app.py` 暴露行情同步与查询 HTTP 接口，为成功与错误响应返回 `X-Request-Id`。
- `backend/market/` 定义市场适配契约，提供 20 只默认 A 股 ETF、AKShare 主源、Baostock 故障降级、美股占位、入库质量门禁及跨库幂等重放。
- `backend/migrations/` 建立 DuckDB 日线、交易日历、同步快照与 SQLite WAL 回执的 Migration 001。
- `backend/tests/test_market_sync.py` 以 HTTP 入口和真实临时数据库验证同步、查询、原子阻断、并发、重启恢复及错误处理。
- `.planning/STATE.md` 更新迁移水位与单写进程、回执恢复及质量门禁约束。

## 2. 验证与测试证据

| 验证项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| TDD 红灯 | `pytest backend/tests/test_market_sync.py -v > logs/wave1-01-test.log 2>&1` | `2` | 0 条执行，缺少后端模块导致收集报错 | `logs/wave1-01-test.log`（后续绿灯覆盖） |
| 最终定向站内集成测试 | `pytest backend/tests/test_market_sync.py -v > logs/wave1-01-test.log 2>&1` | `0` | 17/17 通过 | `logs/wave1-01-test.log` |

- **未验证项 / 阻塞** 测试用外缘 Stub 模拟真实行情与故障。真实 AKShare 和 Baostock 的 ETF 覆盖率、字段口径、可用性等待验。跨库恢复以人工保留待完成回执模拟中断点，经应用重启重放。此次交付验证了空库初始化和复用现有 001 数据启动，尚无旧版本迁移基线。独立 Reviewer 审查与合入待协调者安排。

## 3. 偏差登记与知识晋升（Deviations & Promotion）

- **偏离原 Spec / Ticket 的改动** 主源结果通过独立交易日历与复权门禁，Baostock 在主源请求失败时接管整批。当前未逐日比较两个行情源的报价。真实源未提供涨跌停价时，接口字段返回 `null`。默认池在各标的全区间上市时使用，上市前窗口会按交易日缺口规则被拦截。
- **实现口径** 前复权相邻收盘跳变阈值为 30%，检查同步窗口及已持久化的相邻交易日。前复权因权益事件重算后，须重同步所用历史窗口以统一口径。幂等键绑定规范化请求，同键不同请求返回 409。服务使用单个 Uvicorn worker，开发启动命令为 `uvicorn backend.app:app --port 18001`，可通过 `QUANT_AGENT_DATA_DIR` 指定持久化目录。
- **需晋升至 `.planning/STATE.md` 或 `docs/` 的长期规则** 已同步单进程写入、跨库回执恢复与缺失涨跌停价处理到 `.planning/STATE.md`。撮合切片待确认涨跌停价来源或推导规则。
