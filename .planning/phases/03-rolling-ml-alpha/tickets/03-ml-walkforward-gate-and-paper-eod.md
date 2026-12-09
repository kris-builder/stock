# 03-ml-walkforward-gate-and-paper-eod — ML Walk-Forward 稳健性门禁与模拟盘因果重训

- **所属阶段**：`.planning/phases/03-rolling-ml-alpha/`
- **关联 Spec**：`docs/specs/0004-rolling-ml-alpha-engine.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`01-ml-dataset-and-rolling-engine`

## 必读文档指针

- **Spec 章节**：`docs/specs/0004-rolling-ml-alpha-engine.md`（`L1–L81`）
- **工程与架构**：`docs/ARCHITECTURE.md`（`L20–L35`）、`docs/DATABASE.md`（`L25–L53`）
- **锁定契约**：`.planning/phases/03-rolling-ml-alpha/API_CONTRACT.md`（`L146–L184`）

## 并行隔离边界

- **工作树 / 分支**：Wave 1 并合后从 `phase/03-rolling-ml-alpha` 检出独立工作树与分支 `feat/p3-03-ml-walkforward-gate-and-paper-eod`
- **独占 / 共享文件**：在 Wave 1 成果之上独占修改 ML 评估门禁、`strategy_store` 绑定与 `backend/paper/` 日终因果重训接入及相关后端测试；严禁修改 `frontend/` 或既有 `001`–`008` 迁移。
- **端口 / 隔离**：独立 `18012` 与隔离测试数据目录

## What to build

1. 实现 `POST /api/v1/ml/models/{model_id}/evaluate`：
   - 对接 Walk-Forward 样本外分段与 **±10% 关键超参稳健性扰动检验**（如 `retrain_every_days`、`horizon_days` 与核心模型超参），复用最大回撤 <= 15% 与扰动后不出现严重负收益（<= -15%）门禁判定，更新模型状态为 `VERIFIED` 或 `GATE_FAILED`。
2. 实现 `POST /api/v1/ml/models/{model_id}/promote`：
   - 仅允许 `VERIFIED` 状态模型晋升（否则 `422 GATE_NOT_PASSED`），在 SQLite 写事务内幂等绑定生成兼容策略与不可变策略版本及纯自动模拟盘账户（`PAPER_ACTIVE`），防止重复晋升（`409 ALREADY_ACTIVE`）。
3. 将机器学习组合接入模拟盘 `run-eod`：
   - 日终结算时仅基于严格早于结算日的历史行情按重训节奏因果更新或复用模型预测权重，再经既有 `step_session`（支持 `RiskOverlay` 缩放）与 `Decimal` 账本撮合估值并产出 `AttributionReview`，确保同日幂等重放精确一致。

## Acceptance criteria

- [ ] **场景 1（Walk-Forward 与超参稳健性门禁）**：样本不足时被 `422` 拒绝；完整样本评估后正确产出 `VERIFIED` / `GATE_FAILED` 与逐项参数扰动报告。
- [ ] **场景 2（受控晋升与防越界）**：未过门禁晋升返回 `422 GATE_NOT_PASSED`；过门禁晋升返回 `200 PAPER_ACTIVE` 并支持幂等重放与冲突拦截。
- [ ] **场景 3（模拟盘因果重训与同日重放）**：连续多日推进 `run-eod` 时模型重训只见结算日前历史行情，与 `RiskOverlay`、归因复盘及同日幂等重放完全兼容。
