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
