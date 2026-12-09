# 06-paper-stepper-overlay-and-reviews — 模拟盘统一单步引擎、风控叠加与归因复盘

- **所属阶段**：`.planning/phases/02-alpha-and-wheels/`
- **关联 Spec**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`01-factor-library-and-stepper, 04-multi-expert-risk-debate`

## 必读文档指针

- **Spec 章节**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`（`L20–L30`、`L57–L61`、`L68–L94`、`L102–L110`）
- **工程与架构**：`docs/ARCHITECTURE.md`（`L20–L35`）、`docs/DATABASE.md`（`L13–L47`）
- **锁定契约**：`.planning/phases/02-alpha-and-wheels/CONTEXT.md`（`DEC-01`, `DEC-03`, `DEC-05`）、`.planning/phases/02-alpha-and-wheels/API_CONTRACT.md`（`L136–L165`）

## 并行隔离边界

- **工作树 / 分支**：从 Wave 2 合入后的 `phase/02-alpha-and-wheels` 检出分支 `feat/p2-06-paper-stepper-reviews`
- **独占 / 共享文件**：独占 `backend/migrations/008_attribution_review.sqlite.sql`、`backend/paper/`（及扩展复盘查询路由）与全栈同源联调测试文件；严禁修改 `frontend/` 或 `backend/migrations/001`–`007`
- **端口 / 测试库隔离**：独立 `18010` 与隔离临时 SQLite/DuckDB 测试目录

## What to build

1. 新增 SQLite 迁移 `008_attribution_review.sqlite.sql` 创建 `attribution_review` 表，并支持从 `007` 增量升级与空库全量初始化。
2. 将模拟盘日终结算核心流程重构接入 `01` 抽取的共享单步推进器 `step_session`：
   - 保持 `POST /api/v1/paper/portfolios/{portfolio_id}/run-eod` 严格防未来函数（仅用 `trade_date < as_of_date` 行情生成信号、当日开盘价撮合、收盘价估值）；
   - 当请求显式传入 `apply_risk_overlay: true` 时，查询 `as_of_date` 有效未过期 `RiskOverlay` 并交给 `step_session` 缩减目标仓位，在响应返回 `applied_overlay`；默认 `apply_risk_overlay: false` 以保持 Phase 1 行为 100% 兼容。
3. 在同一日终结算事务内（连同净值、持仓、成交与 `operation_receipt` 幂等回执原子提交）生成并落库中文结构化自然语言归因复盘（`attribution_review`）：
   - 精确提取主要正收益贡献标的、主要拖累标的、当日佣金与滑点合计（均严格取自真实账本 `Decimal` 计算）、风控叠加生效情况与可执行建议提示词；
   - 同一交易日重复调用 `/run-eod` 时从幂等回执原子重放原始 `applied_overlay` 与 `attribution_summary`，不生成重复复盘记录。
4. 暴露 `GET /api/v1/paper/portfolios/{portfolio_id}/reviews` 接口按交易日倒序返回历史复盘记录，不存在账户返回 `404 PORTFOLIO_NOT_FOUND`。

## Acceptance criteria

- [ ] **场景 1（回测与模拟盘字节级同源等价）**：构造相同多日 ETF 行情、相同策略代码与初始资金，分别通过回测接口与连续多日调用 `/run-eod` 执行推进，验证两者生成的订单、成交股数、现金余额与每日净值 `Decimal` 字符串严格完全相等。
- [ ] **场景 2（风控叠加、归因复盘与同日幂等重放）**：存在有效 `RiskOverlay`（如 `exposure_scale=0.5`）时，调用 `apply_risk_overlay=true` 使买入目标显著减半且响应带回 `applied_overlay` 与 `attribution_summary`；随后重复发送同 `Idempotency-Key` 或同日重跑，返回完全一致响应且 `reviews` 无重复项；已有 65 条 Phase 1 测试与新全栈测试全部通过。
