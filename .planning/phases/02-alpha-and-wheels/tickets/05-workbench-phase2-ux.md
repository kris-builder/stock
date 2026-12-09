# 05-workbench-phase2-ux — 前端工作台 Phase 2 体验升级

- **所属阶段**：`.planning/phases/02-alpha-and-wheels/`
- **关联 Spec**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`01-factor-library-and-stepper, 02-market-anomaly-radar, 03-research-knowledge-memory`

## 必读文档指针

- **Spec 章节**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`（`L27–L30`、`L42–L50`、`L72–L81`）
- **UI 与体验规范**：`reference/03-trading-charts-and-ui-standards.md`、`reference/04-caidazi-product-and-agent-ux.md`
- **锁定契约**：`.planning/phases/02-alpha-and-wheels/API_CONTRACT.md`（全文作为唯一 DTO 真相源）

## 并行隔离边界

- **工作树 / 分支**：从 Wave 1 合入后的 `phase/02-alpha-and-wheels` 检出分支 `feat/p2-05-workbench-phase2-ux`（与 `04` 后端切片并行，零目录重叠）
- **独占 / 共享文件**：独占 `frontend/`（`src/` 内契约、演示模式、组件与 Vitest 单测；严禁改动 `backend/`、`docs/`、`reference/`、`pyproject.toml`；禁止引入新重型图表包；禁止在前端执行资金计算）
- **端口 / 测试库隔离**：独立前端开发端口 `15173`

## What to build

1. 严格按 `API_CONTRACT.md` 扩充前端契约类型、HTTP 客户端与本地 Contract Demo Transport：
   - 新增 `factorsCatalog`、`marketAnomalies`、`researchMemory`、`startRiskDebate` / `streamRiskDebate` / `latestRiskOverlay`、`paperReviews` 及扩展 `runEod(..., apply_risk_overlay)`。
2. 升级前端工作台各页面（沿用 `format.ts` 金融展示精度与 `DecimalValue` 原值 `title` 保留，零前端账本计算）：
   - **行情数仓**：增加「盘后异动雷达」卡片，高亮 `PRICE_SPIKE`/`PRICE_DROP`/`VOLUME_SURGE`/`DRAWDOWN_ALERT`，支持一键带入异动建议提示词跳转「策略研发」；
   - **策略研发**：接入预置安全因子库速查（`kbar` / `rolling` 可折叠浏览）与跨轮历史经验/SOTA 记忆卡片（展示上轮 `concise_knowledge` 并支持作为上下文参考）；
   - **量化风控（多专家顾问团）**：新增多专家风控辩论触发器与实时 SSE 轨迹流，清晰展示量化因子官/宏观情绪官/公告排雷官/首席风控官观点、`exposure_scale`、标的上限制约定与可展开核对的 `EvidenceRecord` 真实引用出处；
   - **模拟盘**：新增“本次日终结算是否应用最新有效风控叠加层（`apply_risk_overlay`）”开关，以及「每日人话归因复盘」卡片与历史复盘列表（展示贡献/拖累标的、风控生效标识、佣金滑点与下一步建议提示词）。
3. 补全 Contract Demo 数据与 Vitest 契约及静态渲染单测，通过 `typecheck`、`test --run` 与 `build`。

## Acceptance criteria

- [ ] **场景 1（完整契约客户端与 Demo 闭环）**：HTTP 客户端与 Demo Transport 覆盖全部 6 个新增/扩展接口及风控 SSE 流，幂等键、`Decimal` 原值透传与错误信封处理正确无误。
- [ ] **场景 2（无财务计算与 UI 单测全绿）**：所有金额/百分比展示继续复用金融格式化器并保留 `title={raw}`；新增 Vitest 用例覆盖异动雷达、跨轮记忆、专家辩论引证列表与模拟盘复盘卡片渲染，`typecheck`、`test --run` 与 `build` 全部退出码 0。
