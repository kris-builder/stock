# Phase 03 对外接口锁定契约（API_CONTRACT）

> 本文件作为 `01`–`03` 切片前后端并发联调与独立交叉审查的唯一 DTO 真相源。全部时间字段使用 UTC ISO-8601，交易日使用 `YYYY-MM-DD`，绩效与比率统一使用十进制数字字符串（`DecimalStr`），样本不足无法计算的统计量真实返回 `null`。

## 1. 训练并回放滚动 ML 模型：`POST /api/v1/ml/models`

- **Headers**：`Idempotency-Key`（必填，缺失返回 `400 MISSING_IDEMPOTENCY_KEY`；同键不同请求体返回 `409 IDEMPOTENCY_KEY_CONFLICT`）
- **Request Body**：
```json
{
  "name": "ETF动量树模型",
  "model_type": "lightgbm",
  "universe": ["510300.SH", "510500.SH", "518880.SH", "513100.SH", "159915.SZ"],
  "benchmark_symbol": "510300.SH",
  "start_date": "2024-01-02",
  "end_date": "2025-12-31",
  "horizon_days": 5,
  "retrain_every_days": 20,
  "window_mode": "expanding",
  "train_window_days": 120,
  "top_k": 2,
  "max_weight": "0.40",
  "min_score": "0.0",
  "initial_cash": "100000.00",
  "commission_rate": "0.0003",
  "min_commission": "5.00",
  "slippage_bps": 5,
  "hyperparams": {}
}
```
- **字段校验约束**：
  - `name`：去首尾空白后长度 >= 1。
  - `model_type`：`"ridge" | "lightgbm"`。
  - `universe`：唯一标的代码列表，长度 `>= 3`（否则 `422 VALIDATION_ERROR`）。
  - `benchmark_symbol`：默认 `"510300.SH"`。
  - `horizon_days`：`1..20`（默认 `5`）；`retrain_every_days`：`5..60`（默认 `20`）。
  - `window_mode`：`"expanding" | "rolling"`（默认 `"expanding"`）；`train_window_days`：`40..500`（默认 `120`）。
  - `top_k`：`1 <= top_k <= len(universe)`（默认 `2`）；`max_weight`：`0 < Decimal(max_weight) <= 1`（默认 `"0.40"`）；`min_score`：有限小数/十进制字符串（默认 `"0.0"`）。
  - `initial_cash` > 0，默认 `"100000.00"`；`commission_rate` <= 1，默认 `"0.0003"`；`min_commission` >= 0，默认 `"5.00"`；`slippage_bps`：`0..9999`，默认 `5`。
  - `hyperparams`：可选字典；`"ridge"` 允许 `alpha` (`> 0`)；`"lightgbm"` 允许 `n_estimators` (`10..300`), `learning_rate` (`0 < lr <= 0.5`), `max_depth` (`2..8`), `num_leaves` (`3..63`), `min_child_samples` (`5..100`)；未知或越界参数返回 `422 VALIDATION_ERROR`。
  - **数据不足拦截**：若对齐交易日不足 `train_window_days + horizon_days + 2`，返回 `422 INSUFFICIENT_MARKET_DATA`。
- **Response `201 Created`（`MLModelDetail`）**：
```json
{
  "model_id": "019...",
  "name": "ETF动量树模型",
  "model_type": "lightgbm",
  "status": "TRAINED",
  "strategy_id": null,
  "version_id": null,
  "universe": ["510300.SH", "510500.SH", "518880.SH", "513100.SH", "159915.SZ"],
  "benchmark_symbol": "510300.SH",
  "start_date": "2024-01-02",
  "end_date": "2025-12-31",
  "config": {
    "horizon_days": 5,
    "retrain_every_days": 20,
    "window_mode": "expanding",
    "train_window_days": 120,
    "top_k": 2,
    "max_weight": "0.40",
    "min_score": "0.0",
    "initial_cash": "100000.00",
    "commission_rate": "0.0003",
    "min_commission": "5.00",
    "slippage_bps": 5,
    "hyperparams": { "n_estimators": 60, "learning_rate": 0.05, "max_depth": 3, "num_leaves": 7, "min_child_samples": 10 }
  },
  "diagnostics": {
    "oos_ic_mean": "0.0842",
    "oos_rank_ic_mean": "0.1050",
    "oos_icir": "0.42",
    "oos_rank_icir": "0.51",
    "is_ic_mean": "0.1820",
    "ic_decay": "0.0978",
    "valid_ic_days": 210,
    "refit_count": 12,
    "top_features": [
      { "feature_name": "ROC_20", "label": "20日区间动量收益率（严格截至信号日）", "importance": "0.1850" }
    ]
  },
  "oos_summary": {
    "total_return": "0.1845",
    "annualized_return": "0.1290",
    "sharpe_ratio": "1.18",
    "max_drawdown": "0.0820"
  },
  "equity_curve": [
    {
      "trade_date": "2024-07-08",
      "equity": "100000.00",
      "benchmark_equity": "100000.00",
      "drawdown": "0",
      "cash": "100000.00"
    }
  ],
  "refit_audit": [
    {
      "signal_date": "2024-07-05",
      "train_start_date": "2024-01-02",
      "train_end_date": "2024-06-28",
      "max_label_date": "2024-07-05",
      "train_samples": 575
    }
  ],
  "gate": null,
  "created_at": "2026-12-09T09:30:00Z"
}
```
- **安全外露禁令**：响应中**严禁**出现因子原始 `formula` 字段、标准化缩放器均值/方差或逐日特征矩阵。

## 2. 查询模型列表：`GET /api/v1/ml/models`

- **Response `200 OK`**：
```json
{
  "items": [
    {
      "model_id": "019...",
      "name": "ETF动量树模型",
      "model_type": "lightgbm",
      "status": "TRAINED",
      "universe": ["510300.SH", "510500.SH", "518880.SH", "513100.SH", "159915.SZ"],
      "start_date": "2024-01-02",
      "end_date": "2025-12-31",
      "oos_summary": {
        "total_return": "0.1845",
        "annualized_return": "0.1290",
        "sharpe_ratio": "1.18",
        "max_drawdown": "0.0820"
      },
      "oos_rank_ic_mean": "0.1050",
      "oos_rank_icir": "0.51",
      "strategy_id": null,
      "version_id": null,
      "created_at": "2026-12-09T09:30:00Z"
    }
  ]
}
```

## 3. 查询模型详情：`GET /api/v1/ml/models/{model_id}`

- **Response `200 OK`**：同 `MLModelDetail`；不存在返回 `404 ML_MODEL_NOT_FOUND`。

## 4. Walk-Forward 与超参稳健性门禁：`POST /api/v1/ml/models/{model_id}/evaluate`（Wave 2 接入）

- **Request Body**：可选空体 `{}`。
- **Response `200 OK`**：返回更新后的 `MLModelDetail`，其中 `status` 更新为 `"VERIFIED"` 或 `"GATE_FAILED"`，`gate` 非空：
```json
{
  "passed": true,
  "reasons": [],
  "robustness": {
    "variants": [
      {
        "param": "retrain_every_days",
        "factor": "0.9",
        "value": "18",
        "sharpe_ratio": "1.12",
        "total_return": "0.1710",
        "passed": true
      }
    ]
  }
}
```
- 样本不足返回 `422 INSUFFICIENT_MARKET_DATA`；模型不存在返回 `404 ML_MODEL_NOT_FOUND`。

## 5. 一键晋升纯自动模拟盘：`POST /api/v1/ml/models/{model_id}/promote`（Wave 2 接入）

- **Headers**：`Idempotency-Key`（必填，缺失返回 `400 MISSING_IDEMPOTENCY_KEY`；冲突返回 `409 IDEMPOTENCY_KEY_CONFLICT`）
- **Request Body**：`{ "initial_cash": "100000.00" }`
- **Response `200 OK`**：
```json
{
  "portfolio_id": "019...",
  "strategy_id": "019...",
  "version_id": "019...",
  "model_id": "019...",
  "status": "PAPER_ACTIVE"
}
```
- **阻断边界**：未通过门禁（`status != "VERIFIED"`）返回 `422 GATE_NOT_PASSED`；已激活返回 `409 ALREADY_ACTIVE`；不存在返回 `404 ML_MODEL_NOT_FOUND`。
