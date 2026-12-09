# 01-factor-library-and-stepper — Qlib 无量纲安全因子库与统一单步引擎

- **所属阶段**：`.planning/phases/02-alpha-and-wheels/`
- **关联 Spec**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`None`

## 必读文档指针

- **Spec 章节**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`（`L14–L22`、`L40–L62`、`L72–L75`、`L96–L106`）
- **工程与架构**：`docs/ARCHITECTURE.md`（`L20–L35`）、`docs/ENGINEERING.md`（先看前 30 行目录按需切片）
- **锁定契约**：`.planning/phases/02-alpha-and-wheels/CONTEXT.md`（`DEC-02`, `DEC-03`）、`.planning/phases/02-alpha-and-wheels/API_CONTRACT.md`（`L5–L20`）

## 并行隔离边界

- **工作树 / 分支**：从 `phase/02-alpha-and-wheels` 检出独立工作树与分支 `feat/p2-01-factor-library-stepper`
- **独占 / 共享文件**：独占 `backend/quant/` 与新增测试文件；允许在 `backend/app.py` 仅追加 `/api/v1/factors/catalog` 只读路由（严禁修改其它路由、严禁新增或修改 `backend/migrations/`）
- **端口 / 测试库隔离**：独立 `18006` 与隔离临时 DuckDB/SQLite 测试目录

## What to build

1. 构建 Qlib Alpha158 风格无量纲安全因子算子库与元数据目录：
   - `kbar` 几何族（如 `KMID`, `KLEN`, `KMID2`, `KUP`, `KLOW`, `KSFT`）及 `rolling` 多窗口族（如 `ROC_5/10/20/60`, `MA_RATIO_5/10/20/60`, `STD_10/20/60`, `BETA_20`, `RSQR_20`, `RSV_20`, `RANK_20/60`, `CORR_10/20`, `SUMD_14`, `VMA_RATIO_5/20`）；
   - 严格实行 `ProcessInf -> 窗口内或当日横截面标准化 -> Fillna` 三步防泄漏流程，任意历史交易日 `t` 的特征值严格只由 `<= t` 日行计算；
   - 在受控沙箱内作为只读模块 `quant_factors` 暴露给策略函数调用，同时保持 Phase 1 既有纯策略代码 100% 兼容。
2. 暴露 `GET /api/v1/factors/catalog` 接口（按 `API_CONTRACT.md` 支持可选 `family` 过滤）。
3. 在 `backend/quant/` 中抽取统一单步推进器 `step_session` 与风险叠加缩放辅助函数：
   - 输入当日截断历史切片、当前持仓状态、可选 `RiskOverlay`（校验 `0 <= exposure_scale <= 1` 与 `symbol_caps` ∈ `[0, 1]`）、当日行情与费用参数，输出目标权重、订单与更新后确定性 `Decimal` 组合结果；
   - 将既有回测日频循环接入 `step_session` 并确保所有 Phase 1 回测、Walk-Forward 与稳健性回归完全等价通过（Wave 3 将由 `06` 切片复用同一 `step_session` 接入模拟盘）。

## Acceptance criteria

- [ ] **场景 1（因子防未来函数校验）**：截取全量行情的前缀子集与全量行情分别计算因子，在重合历史日期上所有预置因子输出严格逐一相等；极端零成交量或涨停无波动不产生 `NaN`/`Inf`。
- [ ] **场景 2（沙箱调用与目录查询）**：策略代码在沙箱内通过 `quant_factors` 生成目标权重并完成回测；`GET /api/v1/factors/catalog` 正确返回所有因子元数据且支持按 `family=kbar|rolling` 筛选。
- [ ] **场景 3（统一单步推进与风险叠加）**：对同一信号输入叠加 `exposure_scale=0.5` 与单标的上限 `symbol_caps` 后，目标买单精确按比例收敛，负权重或越界缩放被显式拒绝；已有 65 条 Phase 1 测试全部保持通过。
