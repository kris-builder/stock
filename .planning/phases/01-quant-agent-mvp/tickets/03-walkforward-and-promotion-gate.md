# 03-walkforward-and-promotion-gate — 滚动 Walk-Forward、参数稳健性检验与晋升门禁

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`02-sandbox-and-cn-backtest`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L44–L96`）
- **跨切片统一契约**：`.planning/phases/01-quant-agent-mvp/API_CONTRACT.md`（必须逐字段匹配第 1、3、4 节 DTO、枚举与错误码）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L20–L35`）、`docs/DATABASE.md`（`L30–L48`）

## 并行隔离边界

- **工作树 / 分支**：基于 Wave 2 合入后的 `phase/01-quant-agent-mvp`；分支 `feat/03-walkforward-and-promotion-gate`（与 `05` 并行）
- **独占 / 共享文件**：独占 `backend/quant/`（扩展 `WalkForwardBacktestEvaluator`、参数稳健性、门禁与晋升服务）、`backend/migrations/003_walkforward_promote.sqlite.sql`、`backend/tests/test_walkforward_promote.py`，并在 `backend/app.py` 注册 `/promote` 与装配默认 `WalkForwardBacktestEvaluator`
- **端口 / 测试库隔离**：测试端口 `18003`；使用独立临时 DuckDB/SQLite 目录

## What to build

将回测评估升级为高标准防过拟合体系，并打通策略生命周期状态机与晋升门禁（严格对齐 `API_CONTRACT.md` 第 1、3、4 节）：

1. **滚动向前验证（Walk-Forward）**：实现满足 `BacktestEvaluator` 契约的 `WalkForwardBacktestEvaluator`。保留 `BacktestRequest.walk_forward: bool = False` 默认值以兼容 Wave 2 基础测试；当 `walk_forward=True` 时，按时间顺序切分至少 3 段连续滚动样本外（OOS）窗口（每段默认不少于 `90` 个交易日，支持按日历切片无未来函数），拼接全样本外净值曲线，计算 `oos_metrics`（含 `max_underwater_days`、年化、夏普、最大回撤、相对 `510300.SH` 超额收益）与分市况（`BULL` / `BEAR` / `SIDEWAYS`）拆解。
2. **参数稳健性检验与多重检验计数**：对策略 `params` 中数值型（`int` / `float`，排除 `bool`）关键参数逐一执行 `±10%` 扰动复测（基于 OOS 口径），若扰动后 OOS 夏普相对基线断崖下跌超过 `40%` 或收益由正转大幅亏损，判定 `robustness.passed = false`；持久化 `trials_count` 至 `backtest_report`。
3. **强制晋升门禁与状态机**：
   - 当 `walk_forward=True` 时，硬门槛校验：OOS 夏普 `>= 0.8` **或** OOS 超额年化 `> 0`，**且** OOS 最大回撤 `<= 0.15`，**且** `robustness.passed == true`，**且** OOS 有效成交笔数 `>= 6`。全通过则策略与报告置 `VERIFIED`，否则置 `GATE_FAILED` 并写明 `gate.reasons`。
   - 落地迁移 `003`（含 `paper_portfolio` 账户表：`id`, `strategy_id`, `active_strategy_version_id` `UNIQUE`, `initial_cash`, `cash`, `status`, `created_at`, `updated_at`），暴露 `POST /api/v1/strategies/{strategy_id}/promote`（强制 `Idempotency-Key` + `operation_receipt` 幂等占位与冲突 `409 IDEMPOTENCY_KEY_CONFLICT`），未过门禁返回 `409 GATE_NOT_PASSED`，已上架返回 `409 ALREADY_ACTIVE`。

## 负边界与严禁事项（Forbidden Scope）

- **严禁触碰**：`frontend/`、`backend/agent/`、`backend/market/*`（只读）、`pyproject.toml`、`docs/*`、`.planning/backlog/*`、`.archive/*`。
- **严禁越界实现**：本票不实现日终批处理 `run-eod`、模拟盘撮合订单（留给 Wave 4 `04`）或 LangGraph Agent。
- **定向验证命令**：开发完成后仅运行定向单测并重定向日志：
  `pytest backend/tests/test_walkforward_promote.py backend/tests/test_quant_backtest.py -v > logs/wave3-03-test.log 2>&1`
- **交付动作**：将实际执行的命令、退出码、通过数、日志路径与 `Deviations & Promotion` 写入 `.planning/phases/01-quant-agent-mvp/03-SUMMARY.md` 后 `git commit`（严禁 push `main` 或 `--no-verify`）。

## Acceptance criteria

- [ ] **场景 1（Walk-Forward 与稳健性通过）**：提交稳健策略触发回测，生成含 3+ 段 OOS 拼接曲线、参数 `±10%` 扰动对比、分市况归因、水下回撤与 `trials_count` 的 `backtest_report`，策略状态流转为 `VERIFIED`；调用 `/promote` 返回 `PAPER_ACTIVE` 与新模拟盘 ID。
- [ ] **场景 2（未过门禁硬拦截）**：对 OOS 最大回撤超限、成交笔数不足或参数微调后夏普断崖下跌的策略调用 `/promote`，返回 `409 GATE_NOT_PASSED` 并列出未通过的具体门禁项。
- [ ] **场景 3（状态机与幂等保护）**：对已处于 `PAPER_ACTIVE` 的同一策略版本重复晋升（不同幂等键）返回 `409 ALREADY_ACTIVE`；相同 `Idempotency-Key` 幂等返回原结果。
