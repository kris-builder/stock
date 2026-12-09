# Phase 01 API & SSE Contract — 跨切片统一接口契约

> 本文件锁定 Phase 1 所有前后端与跨模块并行切片共享的 DTO 字段名、枚举值、错误码与 SSE 事件结构。所有并行开发与独立审查均以此文件与 `docs/specs/0002-quant-agent-mvp.md` 为唯一准绳。

## 1. 通用约定

- **错误响应体（全接口统一）**：`{ "code": string, "message": string, "details": array }`，所有响应必带响应头 `X-Request-Id`。
- **数值精度**：所有金额、价格、收益率、夏普、回撤、费用、滑点在 JSON 中统一序列化为**十进制字符串**（如 `"100000.00"`、`"0.0890"`），防止跨语言浮点漂移；份额/股数与交易笔数使用整数 `int`。
- **日期与时间**：交易日统一 `YYYY-MM-DD`，时间戳统一 UTC ISO-8601（如 `"2026-12-08T15:00:00Z"`）。
- **状态枚举**：
  - 策略状态：`DRAFT` | `BACKTESTING` | `GATE_FAILED` | `VERIFIED` | `PAPER_ACTIVE` | `PAUSED` | `ARCHIVED`
  - 报告状态：`BACKTEST_ONLY`（仅 Wave 2 基础回测）| `GATE_FAILED` | `VERIFIED`
  - 订单方向：`BUY` | `SELL`
  - 订单状态：`FILLED` | `REJECTED`
  - 拒单原因枚举：`LIMIT_UP_BUY_REJECTED` | `LIMIT_DOWN_SELL_REJECTED` | `SUSPENDED` | `T_PLUS_1_FROZEN` | `INSUFFICIENT_CASH` | `INSUFFICIENT_AVAILABLE_QTY` | `LOT_SIZE_BELOW_100`

## 2. Market 接口（Wave 1 已落地）

- `POST /api/v1/market/sync`（Header: `Idempotency-Key`）
  - Req: `{ "market"?: "CN_ETF", "symbols"?: string[], "start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD" }`
  - Resp `200`: `{ "market": string, "synced_symbols": string[], "inserted_rows": int, "updated_rows": int, "latest_trade_date": string | null, "source_used": string }`
  - Errors: `400 MISSING_IDEMPOTENCY_KEY`, `400 INVALID_DATE_RANGE`, `409 IDEMPOTENCY_KEY_CONFLICT`, `422 DATA_QUALITY_VIOLATION`, `501 MARKET_NOT_IMPLEMENTED`, `502 UPSTREAM_DATA_ERROR`
- `GET /api/v1/market/bars?symbol=&start_date=&end_date=&adjust=qfq`
  - Resp `200`: `{ "symbol": string, "market": "CN_ETF", "adjust": "qfq" | "raw", "bars": [{ "trade_date": string, "open": string, "high": string, "low": string, "close": string, "volume": int | null, "amount": string | null, "pct_chg": string | null, "upper_limit": string | null, "lower_limit": string | null, "is_suspended": bool | null }] }`
  - Errors: `400 INVALID_DATE_RANGE`, `404 SYMBOL_NOT_FOUND`

## 3. Strategy & Backtest 接口（Wave 2 落地基础回测，Wave 3 扩展 Walk-Forward/门禁）

- `POST /api/v1/strategies`
  - Req: `{ "name": string, "description"?: string, "universe": string[], "code": string, "params"?: Record<string, number | string | boolean>, "benchmark_symbol"?: string }`（`benchmark_symbol` 默认 `"510300.SH"`）
  - Resp `201`: `{ "strategy_id": string, "version_id": string, "version_no": int, "name": string, "status": "DRAFT", "universe": string[], "benchmark_symbol": string, "created_at": string }`
- `GET /api/v1/strategies`
  - Resp `200`: `{ "items": [{ "strategy_id": string, "name": string, "status": string, "latest_version_id": string, "latest_version_no": int, "universe": string[], "benchmark_symbol": string, "trials_count": int, "updated_at": string }] }`
- `GET /api/v1/strategies/{strategy_id}`
  - Resp `200`: `{ "strategy_id": string, "name": string, "description": string, "status": string, "universe": string[], "benchmark_symbol": string, "trials_count": int, "versions": [{ "version_id": string, "version_no": int, "code": string, "params": object, "created_at": string }], "latest_report": BacktestReport | null }`
  - Errors: `404 STRATEGY_NOT_FOUND`
- `POST /api/v1/strategies/{strategy_id}/versions`
  - Req: `{ "code": string, "params"?: Record<string, number | string | boolean> }`
  - Resp `201`: `{ "strategy_id": string, "version_id": string, "version_no": int, "status": "DRAFT", "created_at": string }`
- `POST /api/v1/strategies/{strategy_id}/backtest`
  - Req: `{ "version_id": string, "start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD", "initial_cash": string, "commission_rate"?: string, "min_commission"?: string, "slippage_bps"?: int, "walk_forward"?: bool }`
  - Resp `200`（`BacktestReport`）：
    - `report_id`, `strategy_id`, `version_id`, `status`（`BACKTEST_ONLY` | `VERIFIED` | `GATE_FAILED`）, `trials_count`
    - `metrics`: `{ "total_return", "annualized_return", "benchmark_annualized_return", "excess_annualized_return", "sharpe_ratio", "max_drawdown", "max_underwater_days": int, "win_rate", "turnover_annualized", "total_trades": int, "total_commission", "ending_equity" }`
    - `equity_curve`: `[{ "trade_date", "equity", "benchmark_equity", "drawdown", "cash" }]`
    - `trades`: `[{ "order_id", "trade_date", "symbol", "side", "requested_qty": int, "filled_qty": int, "price", "commission", "slippage", "status", "reject_reason": string | null }]`
    - `monthly_returns`: `[{ "year": int, "month": int, "return_pct": string }]`
    - `walk_forward`: `null`（Wave 2）或 `{ "folds": [{ "fold_index": int, "is_start", "is_end", "oos_start", "oos_end", "oos_sharpe", "oos_return", "oos_max_drawdown" }], "oos_metrics": Metrics, "regime_breakdown": [{ "regime": "BULL" | "BEAR" | "SIDEWAYS", "days": int, "return_pct", "max_drawdown" }] }`（Wave 3）
    - `robustness`: `null`（Wave 2）或 `{ "passed": bool, "baseline_sharpe", "perturbations": [{ "param": string, "delta_pct": int, "perturbed_value": string, "oos_sharpe", "oos_return", "sharpe_drop_pct" }] }`（Wave 3）
    - `gate`: `null`（Wave 2）或 `{ "passed": bool, "reasons": string[] }`（Wave 3）
  - Errors: `400 SANDBOX_VIOLATION`, `408 SANDBOX_TIMEOUT`, `400 INVALID_DATE_RANGE`, `404 STRATEGY_NOT_FOUND`, `404 VERSION_NOT_FOUND`, `422 INSUFFICIENT_MARKET_DATA`

## 4. Promote 接口（Wave 3 落地）

- `POST /api/v1/strategies/{strategy_id}/promote`（Header: `Idempotency-Key`）
  - Req: `{ "version_id": string, "initial_cash": string }`
  - Resp `200`: `{ "portfolio_id": string, "strategy_id": string, "version_id": string, "status": "PAPER_ACTIVE", "initial_cash": string, "created_at": string }`
  - Errors: `400 MISSING_IDEMPOTENCY_KEY`, `404 STRATEGY_NOT_FOUND`, `409 GATE_NOT_PASSED`, `409 ALREADY_ACTIVE`, `409 IDEMPOTENCY_KEY_CONFLICT`

## 5. Research Agent & SSE 接口（Wave 3 落地）

- `POST /api/v1/research/runs`
  - Req: `{ "prompt": string, "universe": string[], "model_profile"?: string, "max_iterations"?: int }`（`max_iterations` 范围 `1..3`，默认 `3`）
  - Resp `202`: `{ "run_id": string, "status": "PENDING" | "RUNNING" }`
  - Errors: `422 VALIDATION_ERROR`
- `GET /api/v1/research/runs/{run_id}/stream`（`Content-Type: text/event-stream`）
  - SSE `event`: `node_started` | `tool_called` | `sandbox_result` | `backtest_completed` | `reflection_triggered` | `run_completed` | `run_failed`
  - SSE `data`（JSON）：`{ "event_id": string, "run_id": string, "node": string, "iteration": int, "timestamp": string, "summary": string, "payload": object, "token_usage": { "prompt_tokens": int, "completion_tokens": int, "total_tokens": int }, "estimated_cost_usd": string }`

## 6. Paper Trading 接口（Wave 4 落地）

- `GET /api/v1/paper/portfolios`
  - Resp `200`: `{ "items": [{ "portfolio_id": string, "strategy_id": string, "strategy_name": string, "version_id": string, "status": string, "cash": string, "total_equity": string, "total_return": string, "max_drawdown": string, "last_trade_date": string | null }] }`
- `POST /api/v1/paper/portfolios/{portfolio_id}/run-eod`（Header: `Idempotency-Key`）
  - Req: `{ "as_of_date": "YYYY-MM-DD" }`
  - Resp `200`: `{ "portfolio_id": string, "as_of_date": string, "settled": bool, "orders": TradeRecord[], "snapshot": { "trade_date": string, "cash": string, "market_value": string, "total_equity": string, "drawdown": string, "benchmark_equity": string } }`
  - Errors: `400 MISSING_IDEMPOTENCY_KEY`, `404 PORTFOLIO_NOT_FOUND`, `409 NOT_TRADING_DAY`, `409 IDEMPOTENCY_KEY_CONFLICT`
- `GET /api/v1/paper/portfolios/{portfolio_id}/dashboard`
  - Resp `200`: `{ "portfolio_id": string, "strategy_id": string, "version_id": string, "status": string, "cash": string, "total_equity": string, "total_return": string, "max_drawdown": string, "positions": [{ "symbol": string, "total_qty": int, "available_qty": int, "frozen_qty": int, "avg_cost": string, "last_price": string, "market_value": string, "unrealized_pnl": string }], "nav_curve": [{ "trade_date": string, "equity": string, "benchmark_equity": string, "drawdown": string }], "monthly_returns": [{ "year": int, "month": int, "return_pct": string }], "orders": TradeRecord[] }`
