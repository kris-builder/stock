# Phase 02 对外接口锁定契约（API_CONTRACT）

> 本文件作为 `01`–`06` 切片前后端并发联调与独立交叉审查的唯一 DTO 真相源。全部时间字段使用 UTC ISO-8601，交易日使用 `YYYY-MM-DD`，资金与比率使用十进制数字字符串（DecimalStr）表达精度。

## 1. 因子目录：`GET /api/v1/factors/catalog`

- **Query**：`family?: "kbar" | "rolling"`
- **Response `200 OK`**：
```json
{
  "items": [
    {
      "name": "ROC_20",
      "family": "rolling",
      "default_window": 20,
      "min_warmup_days": 21,
      "formula": "close / shift(close, 20) - 1",
      "description": "20日区间动量收益率（严格截至信号日）"
    }
  ]
}
```

## 2. 异动雷达：`GET /api/v1/market/anomalies`

- **Query**：`symbols?: str`（逗号分隔）、`as_of_date?: YYYY-MM-DD`、`portfolio_id?: str`
- **Response `200 OK`**：
```json
{
  "as_of_date": "2025-12-31",
  "thresholds": {
    "pct_chg_abs": "0.02",
    "volume_ratio": "1.8",
    "drawdown_alert": "0.10"
  },
  "items": [
    {
      "symbol": "510500.SH",
      "portfolio_id": null,
      "trade_date": "2025-12-31",
      "anomaly_type": "VOLUME_SURGE",
      "severity": "MEDIUM",
      "metric_value": "2.15",
      "threshold": "1.8",
      "summary": "510500.SH 成交量较近20日均量放大至 2.15x",
      "suggested_prompt": "检查 510500.SH 近期放量突破是否伴随有效趋势，对比低波过滤表现"
    }
  ]
}
```
- **枚举值**：`anomaly_type ∈ {"PRICE_SPIKE", "PRICE_DROP", "VOLUME_SURGE", "DRAWDOWN_ALERT"}`；`severity ∈ {"MEDIUM", "HIGH"}`。

## 3. 跨运行研发记忆：`GET /api/v1/research/memory`

- **Query**：`sota_only?: bool = false`、`limit?: int = 20`（`1..100`）
- **Response `200 OK`**：
```json
{
  "items": [
    {
      "memory_id": "019...",
      "run_id": "019...",
      "strategy_id": "019...",
      "version_id": "019...",
      "hypothesis": "双均线趋势过滤叠加低波动倒数加权可控制回撤",
      "reason": "避免震荡市频繁换手追高",
      "concise_observation": "OOS 夏普 1.32，最大回撤 5.17%，±10% 稳健性全通过",
      "concise_knowledge": "40日慢均线配合10日均线在A股跨资产ETF池有效过滤急跌回撤",
      "metrics_vector": {
        "oos_sharpe": "1.32",
        "oos_annualized_return": "0.1792",
        "oos_excess_return": "0.0950",
        "max_drawdown": "0.0517",
        "win_rate": "0.54",
        "turnover": "0.62",
        "robustness_passed": true,
        "gate_passed": true
      },
      "is_sota": true,
      "created_at": "2026-12-09T02:00:00Z"
    }
  ]
}
```

## 4. 多专家风控辩论与叠加

### 4.1 发起辩论：`POST /api/v1/risk/debates`
- **Headers**：`Idempotency-Key`（必填，缺失返回 `400 MISSING_IDEMPOTENCY_KEY`；同键不同体返回 `409 IDEMPOTENCY_KEY_CONFLICT`）
- **Body**：`{ "symbols": string[], "as_of_date": "YYYY-MM-DD", "portfolio_id"?: string, "horizon_days"?: int }`
- **Response `202 Accepted`**：`{ "debate_id": str, "status": "PENDING" | "RUNNING" | "COMPLETED" | "FAILED", "overlay": RiskOverlay | null }`

### 4.2 辩论流：`GET /api/v1/risk/debates/{debate_id}/stream`
- **Headers**：可选 `Last-Event-ID`；不存在返回 `404 DEBATE_NOT_FOUND`。
- **SSE Events**：`expert_started`、`evidence_fetched`、`expert_opinion`、`overlay_decided`、`debate_completed`、`debate_failed`
- **Data Payload**：
```json
{
  "event_id": "019...",
  "debate_id": "019...",
  "role": "MacroSentimentAnalyst",
  "timestamp": "2026-12-09T03:00:00Z",
  "summary": "结合近期政策与量价证据给出偏谨慎评估",
  "evidence_ids": ["ev-001"],
  "payload": {},
  "token_usage": { "prompt_tokens": 320, "completion_tokens": 110, "total_tokens": 430 },
  "estimated_cost_usd": "0.0008"
}
```

### 4.3 查询最新叠加：`GET /api/v1/risk/overlays/latest`
- **Query**：`symbol?: str`、`as_of_date?: YYYY-MM-DD`
- **Response `200 OK`**：`{ "overlay": RiskOverlay | null, "evidence": EvidenceRecord[] }`
```json
{
  "overlay": {
    "overlay_id": "ov-001",
    "debate_id": "deb-001",
    "as_of_date": "2025-12-31",
    "exposure_scale": "0.60",
    "symbol_caps": { "510500.SH": "0.25" },
    "rationale": "宏观波动放大且公告提示结构分化，整体敞口收敛至60%",
    "evidence_ids": ["ev-001"],
    "created_at": "2026-12-09T03:00:05Z",
    "expires_at": "2026-12-10T03:00:05Z"
  },
  "evidence": [
    {
      "evidence_id": "ev-001",
      "source": "exchange_notice",
      "title": "宽基ETF流动性与波动提示",
      "summary": "近5日成交额显著放大伴随隐含波动抬升",
      "published_at": "2025-12-30T08:00:00Z",
      "symbols": ["510500.SH"],
      "url": "https://example.invalid/notice/001",
      "content_hash": "sha256..."
    }
  ]
}
```
- **错误码**：`422 EVIDENCE_REQUIRED`、`422 INVALID_RISK_OVERLAY`、`502 EVIDENCE_SOURCE_ERROR`、`404 DEBATE_NOT_FOUND`。

## 5. 模拟盘叠加与归因复盘

### 5.1 扩展 `POST /api/v1/paper/portfolios/{portfolio_id}/run-eod`
- **Request Body**：原有 `{ "as_of_date": "YYYY-MM-DD" }`，新增可选 `"apply_risk_overlay": bool`（默认 `false`）。
- **Response `200 OK`**：保留原有字段，新增 `"applied_overlay": RiskOverlay | null` 与 `"attribution_summary": AttributionReview | null`。

### 5.2 查询归因复盘：`GET /api/v1/paper/portfolios/{portfolio_id}/reviews`
- **Query**：`limit?: int = 20`
- **Response `200 OK`**：`{ "items": AttributionReview[] }`
```json
{
  "items": [
    {
      "review_id": "rev-001",
      "portfolio_id": "pf-001",
      "trade_date": "2025-12-31",
      "headline": "当日总权益 ¥101,250.40，主要收益来自黄金 ETF",
      "summary": "黄金 ETF 贡献主要正收益，风控叠加生效后将敞口限制在 60%，合计佣金 ¥10.00。",
      "top_contributors": [{ "symbol": "518880.SH", "pnl": "680.20" }],
      "top_detractors": [{ "symbol": "510500.SH", "pnl": "-120.50" }],
      "commission_total": "10.00",
      "slippage_total": "4.20",
      "overlay_applied": true,
      "suggested_prompts": ["评估黄金 ETF 权重上限对回撤的影响"],
      "created_at": "2025-12-31T08:05:00Z"
    }
  ]
}
```
