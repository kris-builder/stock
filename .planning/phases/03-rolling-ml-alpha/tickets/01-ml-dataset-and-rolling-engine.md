# 01-ml-dataset-and-rolling-engine — 零泄漏滚动 ML 数据集与双模型引擎

- **所属阶段**：`.planning/phases/03-rolling-ml-alpha/`
- **关联 Spec**：`docs/specs/0004-rolling-ml-alpha-engine.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`None`

## 必读文档指针

- **Spec 章节**：`docs/specs/0004-rolling-ml-alpha-engine.md`（`L1–L81`）
- **工程与架构**：`docs/ARCHITECTURE.md`（`L13–L36`）、`docs/DATABASE.md`（`L13–L53`）
- **锁定契约**：`.planning/phases/03-rolling-ml-alpha/CONTEXT.md`（`DEC-01`–`DEC-05`）、`.planning/phases/03-rolling-ml-alpha/API_CONTRACT.md`（`L1–L145`）

## 并行隔离边界

- **工作树 / 分支**：从 `phase/03-rolling-ml-alpha` 检出独立工作树与分支 `feat/p3-01-ml-dataset-and-rolling-engine`
- **独占 / 共享文件**：允许修改 `pyproject.toml`（新增 `scikit-learn` 与 `lightgbm`）、新增 `backend/migrations/009_ml_model.sqlite.sql`、新增 `backend/quant/ml_*.py` 与 `backend/tests/test_ml_alpha.py`；允许在 `backend/app.py` 注册 ML 路由并在 lifespan 初始化对应 Store。**严禁**修改 `frontend/`、`backend/paper/`、`backend/agent/` 或既有迁移 `001`–`008`。
- **端口 / 测试库隔离**：独立 `18011` 与隔离临时 DuckDB/SQLite 测试目录

## What to build

1. 在 `pyproject.toml` 新增 `scikit-learn>=1.5,<2` 与 `lightgbm>=4.5,<5` 并在当前环境完成安装验证。
2. 新增 Migration `009_ml_model.sqlite.sql` 创建 `ml_model_run` 表，持久化 ML 模型配置、诊断、绩效摘要、样本外曲线、重训审计与门禁状态，接入 `operation_receipt` 幂等保障。
3. 构建零泄漏滚动多因子训练与确定性撮合引擎：
   - 复用既有 27 个因果无量纲因子构建日频截面特征，前瞻 `horizon_days` 交易日前复权收益率作标签；
   - **严格标签隔离**：信号日 `t` 重训仅纳入 `label_date <= t` 的完整标签样本，中位数缺失填补与 `StandardScaler` 仅在折内训练集 `fit`；
   - 支持确定性 `Ridge` 与 `LGBMRegressor`（固定随机种子与 `n_jobs=1`、`verbosity=-1`），配合确定性配置器（`score > min_score`、`top_k`、`max_weight`、`sum <= 1.0`、无正期望全现金）输入 `step_session` 与 `Decimal` 账本生成真实样本外净值与绩效摘要；
   - 真实计算 OOS `IC` / `RankIC` / `ICIR` / `RankICIR`、`IS IC` 与 `ic_decay`、Top 中文可读驱动特征榜（仅用目录中文描述，绝不外泄公式或缩放器内部参数）。
4. 暴露 `POST /api/v1/ml/models`、`GET /api/v1/ml/models`、`GET /api/v1/ml/models/{model_id}`（符合 `API_CONTRACT.md` 状态码、错误码与校验）。

## Acceptance criteria

- [ ] **场景 1（未来数据因果与标签隔离）**：修改 `signal_date` 之后的未来行情价，模型在 `signal_date` 及之前的重训样本区间、权重输出与折内审计结果保持逐字节一致；`refit_audit` 中每条记录均满足 `max_label_date <= signal_date`。
- [ ] **场景 2（真实 Ridge & LightGBM 端到端链路）**：通过 HTTP `POST /api/v1/ml/models` 分别训练 `ridge` 与 `lightgbm`，`GET` 列表与详情均完整返回真实 OOS 摘要、净值曲线、中文特征排行且绝不泄露 `formula` 或缩放器数组。
- [ ] **场景 3（退化统计与幂等边界）**：有效标的 `< 3` 被 422 拒绝；常数预测或不足 2 个有效截面日时 IC/ICIR 返回 `null`；缺 `Idempotency-Key` 返回 `400`，同键重放返回一致快照，同键异体返回 `409`。
