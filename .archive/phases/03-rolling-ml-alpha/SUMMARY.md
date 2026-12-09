# Phase 03 Summary — Python 滚动机器学习多因子引擎

## Wave 1 交付摘要（`verified`）

- **`01-ml-dataset-and-rolling-engine`**：引入 `scikit-learn` 与 `lightgbm`、新增 Migration `009`（`ml_model_run`），构建严格标签隔离（`max_label_date <= signal_date`）与折内中位数填补/标准化的滚动与扩展训练引擎（`Ridge` 线性基准 + `LGBMRegressor`），接入统一 `step_session` 与 `Decimal` 账本，暴露 `POST/GET /api/v1/ml/models`、`GET /api/v1/ml/models/{model_id}`，并在缺失或零方差截面下真实返回 `null` IC/ICIR。
- **`02-ml-alpha-workbench-ui`**：在前端工作台新增“量化模型”页签，支持 `Ridge`/`LightGBM` 训练配置、样本外绩效与净值曲线、真实 `null -> —` 的 RankIC/ICIR 与 IC 衰减诊断、Top 中文驱动特征贡献榜，以及 Wave 2 门禁/晋升入口，严格隐藏底层算子公式与缩放器参数。

## 集中集成验证结果

- **后端全量回归**：`156 passed`（包含新增 19 项 ML 因果隔离、退化统计与幂等 HTTP 测试）。
- **前端检查与构建**：`tsc --noEmit`、Vitest `46 passed`、`vite build` 全部通过。
- **真实 5 只 ETF 485 根日线 Smoke Gate**（`2024-01-02`..`2025-12-31`，360 个样本外交易日，18 次重训）：
  - **`Ridge` 线性基准**：OOS 总收益 `+5.84%`，年化 `+4.05%`，Sharpe `0.34`，最大回撤 `15.21%`，OOS RankIC `0.0750`（ICIR `0.13`），IS→OOS 衰减 `0.0145`；Top 3：`BETA_20`（12.58%）、`ROC_5`（11.82%）、`RSV_20`（8.60%）。
  - **`LightGBM` 树模型**：OOS 总收益 `+14.47%`，年化 `+9.92%`，Sharpe `0.60`，最大回撤 `23.23%`，OOS RankIC `0.0317`（ICIR `0.06`），IS→OOS 衰减 `0.4137`；Top 3：`MA_RATIO_5`（7.14%）、`ROC_5`（7.14%）、`ROC_60`（6.17%）。

## Wave 2 交付摘要（`verified`）

- **`03-ml-walkforward-gate-and-paper-eod`**：
  - 实现 `POST /api/v1/ml/models/{model_id}/evaluate`，强制预热后至少 270 个样本外交易日，执行连续样本外账本与 ±10% 关键超参（`retrain_every_days`、`horizon_days`、`alpha` / `n_estimators` / `learning_rate`）稳健性扰动，更新模型为 `VERIFIED` 或 `GATE_FAILED`。
  - 实现 `POST /api/v1/ml/models/{model_id}/promote`，强制 `Idempotency-Key` 幂等与 `VERIFIED` 门禁校验（未过门禁返回 `422 GATE_NOT_PASSED`），在单 SQLite `BEGIN IMMEDIATE` 事务内原子创建兼容 `strategy`、`strategy_version`、`paper_portfolio`（`PAPER_ACTIVE`）并绑定 `ml_model_run`。
  - 打通 `PaperTradingService.settle`（`run-eod`）：识别 ML 组合后仅基于严格早于结算日的共同历史行情按重训周期因果重训并预测权重，无缝接入 `step_session`、`RiskOverlay` 缩放、`Decimal` 账本与 `AttributionReview` 归因复盘，支持同日精确重放。

## Wave 2 集成验证与简要复盘

- **全量回归**：后端 `165 passed`（含 Wave 2 新增 9 项 HTTP/因果测试），前端 `tsc --noEmit`、Vitest `46 passed`、`vite build` 全部通过。
- **真实 5 只 ETF 485 日线 Wave 2 Smoke Gate**：
  - 默认 `Ridge`（回撤 `15.21%`、Sharpe `0.34`）、`LightGBM`（回撤 `23.23%`、稳健性未通过）与保守 `Ridge`（回撤降至 `9.79%`、Sharpe `0.33`）在 2024–2025 区间均真实触发 `GATE_FAILED` 并被 `/promote` 以 `422 GATE_NOT_PASSED` 拦截，未强行放水过门禁。
- **阶段复盘**：PowerShell 中 `t3` 进度 stderr 重定向会在退出码上误报为 1，以及跨 worktree 调用 Python 时工作目录优先于 `PYTHONPATH`，后续统一显式 `Set-Location` 后再执行验证脚本。
