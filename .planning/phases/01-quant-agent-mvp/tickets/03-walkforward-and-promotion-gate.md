# 03-walkforward-and-promotion-gate — 滚动 Walk-Forward、参数稳健性检验与晋升门禁

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`02-sandbox-and-cn-backtest`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L44–L96`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L20–L35`）、`docs/DATABASE.md`（`L30–L48`）

## 并行隔离边界

- **工作树 / 分支**：基于 Wave 2 合入后的基线；分支 `feat/03-walkforward-and-promotion-gate`
- **独占 / 共享文件**：扩展 `quant` 评估与门禁子模块、SQLite 迁移 `003`（`backtest_report`、策略状态流转与 `trials_count` 字段）及 `/promote` 路由
- **端口 / 测试库隔离**：测试端口 `18003`；使用独立临时 DuckDB/SQLite 目录

## What to build

将回测评估升级为高标准防过拟合体系，并打通策略生命周期状态机与晋升门禁：

1. **滚动向前验证（Walk-Forward）**：将历史区间按时间顺序切分为至少 3 段连续滚动样本外（OOS）窗口（每段不少于 90 个交易日），拼接全样本外净值曲线，计算汇总年化、夏普、最大回撤、水下回撤时长、分市况（上涨/下跌/震荡）表现与相对基准（`510300.SH`）超额收益。
2. **参数稳健性检验与多重检验计数**：对策略声明的关键数值参数执行 `±10%` 扰动复测，识别“针尖参数”断崖崩塌；持久化同一策略族累计试错次数（`trials_count`）至 `backtest_report`。
3. **强制晋升门禁与状态机**：严格执行 `DRAFT -> BACKTESTING -> GATE_FAILED / VERIFIED -> PAPER_ACTIVE` 状态流转；暴露 `POST /api/v1/strategies/{strategy_id}/promote`（强制 `Idempotency-Key`），未满足全部 OOS 与稳健性硬门槛的策略严禁晋升。

## Acceptance criteria

- [ ] **场景 1（Walk-Forward 与稳健性通过）**：提交稳健策略触发回测，生成含 3+ 段 OOS 拼接曲线、参数 `±10%` 扰动对比、分市况归因、水下回撤与 `trials_count` 的 `backtest_report`，策略状态流转为 `VERIFIED`；调用 `/promote` 返回 `PAPER_ACTIVE` 与新模拟盘 ID。
- [ ] **场景 2（未过门禁硬拦截）**：对 OOS 最大回撤超限、成交笔数不足或参数微调后夏普断崖下跌的策略调用 `/promote`，返回 `409 GATE_NOT_PASSED` 并列出未通过的具体门禁项。
- [ ] **场景 3（状态机与幂等保护）**：对已处于 `PAPER_ACTIVE` 的同一策略版本重复晋升（不同幂等键）返回 `409 ALREADY_ACTIVE`；相同 `Idempotency-Key` 幂等返回原结果。
