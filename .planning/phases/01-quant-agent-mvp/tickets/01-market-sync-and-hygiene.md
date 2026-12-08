# 01-market-sync-and-hygiene — 行情适配、数据质量门禁与本地数仓闭环

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`None`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L12–L21`、`L31–L43`、`L60–L96`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L13–L40`）、`docs/DATABASE.md`（`L13–L48`）

## 并行隔离边界

- **工作树 / 分支**：基线 `main`；分支 `feat/01-market-sync-and-hygiene`
- **独占 / 共享文件**：Wave 1 串行基线，独占后端项目初始化配置、DuckDB/SQLite 初始化迁移脚本（Migration `001`）与 `market` 模块
- **端口 / 测试库隔离**：测试端口 `18001`；测试使用独立临时 DuckDB/SQLite 目录，不污染本地正式数据目录

## What to build

建立后端 FastAPI 应用骨架（Python 3.11+，`backend/` 目录 + `pyproject.toml`）、DuckDB（单写口列式行情数仓）+ SQLite WAL（含 `operation_receipt` 幂等表）基础设施与 `market` 模块端到端闭环：

1. 定义统一 `MarketAdapter` 抽象接口，落地 A 股 ETF 实现（AKShare 主源 + Baostock 交叉校验/兜底，内置默认 15–30 只高流动性核心 ETF 池清单，含 `510300.SH` 基准）与美股占位契约接口。
2. 实现**数据质量门禁（Data Hygiene）**：入库前校验对照交易日历的缺失交易日、OHLC 非正值或高低价逻辑倒挂（`high >= max(open, close) >= min(open, close) >= low`）、以及复权异常跳变；任一校验失败拒绝落库并返回 `422 DATA_QUALITY_VIOLATION`（响应含 `code`、`message`、`details`），不得覆盖污染已有干净数据。
3. 暴露接口契约（所有响应带 `X-Request-Id` 头）：
   - `POST /api/v1/market/sync`：Header `Idempotency-Key`（必填，缺失返回 `400 MISSING_IDEMPOTENCY_KEY`）；Body `{ market?: "CN_ETF", symbols?: string[], start_date: "YYYY-MM-DD", end_date: "YYYY-MM-DD" }`；200 返回 `{ market, synced_symbols, inserted_rows, updated_rows, latest_trade_date, source_used }`。
   - `GET /api/v1/market/bars`：Query `symbol`, `start_date`, `end_date`, `adjust`（默认 `qfq`）；200 返回 `{ symbol, market, adjust, bars: [{ trade_date, open, high, low, close, volume, amount, pct_chg, upper_limit, lower_limit, is_suspended }] }`。
4. 通过唯一主测试接缝（FastAPI HTTP 应用 + `MarketDataSource` Stub，使用独立临时 DuckDB/SQLite 目录）完成 TDD 红绿测试。

## 负边界与严禁事项（Forbidden Scope）

- **严禁触碰**：`docs/ORCHESTRATOR.md`、`docs/ARCHITECTURE.md`、`docs/DATABASE.md`、`docs/specs/*`、`.planning/backlog/*`、`.archive/*`、前端目录（本票不写前端）。
- **严禁越界实现**：本票不实现回测引擎、信号沙箱、模拟盘账本或 LangGraph Agent。
- **定向验证命令**：开发完成后仅运行定向单测并重定向日志：
  `pytest backend/tests/test_market_sync.py -v > logs/wave1-01-test.log 2>&1`
- **交付动作**：将实际执行的测试命令、退出码、通过数、日志路径与 `Deviations & Promotion` 写入 `.planning/phases/01-quant-agent-mvp/01-SUMMARY.md` 后执行 `git commit`（严禁 push `main` 或使用 `--no-verify`）。

## Acceptance criteria

- [ ] **场景 1（正常同步与查询）**：注入正常 A 股 ETF 日线夹具调用 `POST /api/v1/market/sync`，返回新增/更新行数与最新交易日；随后调用 `GET /api/v1/market/bars` 返回与前复权口径一致的日线序列与交易日历对齐结果。
- [ ] **场景 2（数据质量门禁阻断）**：注入含非正价格、高低价倒挂或交易日缺口的脏数据调用 `/market/sync`，接口返回 `422 DATA_QUALITY_VIOLATION` 与具体异常明细，且本地 DuckDB 原有干净数据未被污染。
- [ ] **场景 3（主源失败兜底与上游错误）**：主数据源超时/异常时自动降级至兜底数据源完成校验入库；双源均不可用时返回 `502 UPSTREAM_DATA_ERROR`。
- [ ] **场景 4（幂等与边界校验）**：携带相同 `Idempotency-Key` 重复调用 `/market/sync` 返回缓存响应快照且不产生重复行；传入非法日期区间返回 `400 INVALID_DATE_RANGE`，查询不存在标的返回 `404 SYMBOL_NOT_FOUND`。
