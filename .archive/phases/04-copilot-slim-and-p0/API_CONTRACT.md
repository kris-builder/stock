# Phase 4 冻结接口契约（API_CONTRACT）

> 本契约为 Wave 1–3 前后端与 MCP 工具的唯一跨切片字段真相源。任何字段名、枚举值、SSE 事件类型与错误码调整必须同步更新本文件并经独立审查逐字段核对。

## 1. 通用错误与幂等契约

- 错误响应体统一格式：
  ```json
  {
    "error": {
      "code": "INVALID_SYMBOL",
      "message": "人类可读中文或英文说明",
      "details": []
    }
  }
  ```
- 常见错误码枚举：
  - `400 INVALID_SYMBOL` / `400 INVALID_REQUEST`
  - `404 NOT_FOUND`
  - `409 DUPLICATE_WATCHLIST_ITEM` / `409 IDEMPOTENCY_CONFLICT`
  - `429 UPSTREAM_RATE_LIMITED`
  - `503 DATA_SOURCE_UNAVAILABLE`
- 写接口支持可选请求头 `Idempotency-Key`（写入 `operation_receipt` 表按 `(actor_scope, idempotency_key)` 幂等去重）。

## 2. Wave 1：任意 A 股/ETF 搜索、自选池与行情缓存

### 2.1 `GET /api/copilot/symbols/search?q=<query>&limit=10`
- 查询任意 A 股个股或 ETF（支持 6 位代码前缀、中文名称或拼音简称）。
- 响应 `200`:
  ```json
  {
    "items": [
      {
        "symbol": "600519.SH",
        "code": "600519",
        "name": "贵州茅台",
        "asset_type": "stock",
        "exchange": "SH",
        "industry": "白酒"
      }
    ],
    "source": "catalog_cache",
    "as_of": "2026-12-13T08:00:00Z"
  }
  ```
- `asset_type` 枚举：`"stock" | "etf"`；`exchange` 枚举：`"SH" | "SZ" | "BJ"`。

### 2.2 `GET /api/copilot/watchlist`
- 响应 `200`:
  ```json
  {
    "items": [
      {
        "id": "0194...",
        "symbol": "600519.SH",
        "name": "贵州茅台",
        "asset_type": "stock",
        "group_name": "核心观察",
        "latest_close": "1520.00",
        "pct_chg": "1.82",
        "volume": 2450100,
        "amount": "3724152000.00",
        "trade_date": "2026-12-12",
        "is_anomaly": false,
        "cache_status": "fresh",
        "created_at": "2026-12-13T08:00:00Z"
      }
    ],
    "as_of": "2026-12-13T08:00:00Z"
  }
  ```
- `cache_status` 枚举：`"fresh" | "stale" | "syncing" | "empty"`。

### 2.3 `POST /api/copilot/watchlist`
- 请求体：`{ "symbol": "600519" | "600519.SH", "name": "可选", "asset_type": "stock"|"etf"|"auto", "group_name": "默认自选" }`
- 行为：规范化代码并入库 `watchlist_item`，触发异步/按需单飞行情缓存补齐（不阻塞页面报错，外网失败时允许入池并标记 `cache_status: "empty"`）。
- 响应 `201`: 返回单条自选对象（字段同 2.2 `items[]`）。

### 2.4 `DELETE /api/copilot/watchlist/{symbol}`
- 响应 `200`: `{ "deleted": true, "symbol": "600519.SH" }`。

### 2.5 `GET /api/copilot/market/bars/{symbol}?days=120&adjust=qfq`
- 行为：先查 `Redis` (`quote:snap:{symbol}`) + `PostgreSQL` (`market_bar_cache`)；若无缓存则走 `lock:sync:{symbol}` 单飞锁同步后落库返回。
- 响应 `200`:
  ```json
  {
    "symbol": "600519.SH",
    "name": "贵州茅台",
    "asset_type": "stock",
    "adjust": "qfq",
    "source": "redis_cache",
    "as_of": "2026-12-12",
    "bars": [
      {
        "trade_date": "2026-12-12",
        "open": "1498.00",
        "high": "1525.00",
        "low": "1492.00",
        "close": "1520.00",
        "volume": 2450100,
        "amount": "3724152000.00",
        "pct_chg": "1.82"
      }
    ]
  }
  ```

## 3. Wave 2：财报确定性计算与混合 RAG 公告拆解

### 3.1 `GET /api/copilot/financials/{symbol}?periods=4`
- 行为：读取 `financial_metric_snapshot`（缺失时单飞锁同步），所有同比/环比/ROE/净利率由 `Pandas/Decimal` 确定性算出。
- 响应 `200`:
  ```json
  {
    "status": "OK",
    "symbol": "600519.SH",
    "name": "贵州茅台",
    "as_of": "2026-09-30",
    "source": "akshare_financial_abstract",
    "metrics": [
      {
        "report_period": "2026-09-30",
        "report_type": "Q3",
        "revenue": "123123000000.00",
        "revenue_yoy_pct": "16.91",
        "net_profit": "60828000000.00",
        "net_profit_yoy_pct": "15.04",
        "roe_pct": "26.15",
        "gross_margin_pct": "91.53",
        "operating_cashflow": "44421000000.00",
        "pe_ttm": "21.30",
        "pb": "7.85"
      }
    ],
    "computed_by": "deterministic_python"
  }
  ```
- 无数据时返回 `status: "NO_EVIDENCE"` 与 `metrics: []`，禁止编造数字。

### 3.2 `POST /api/copilot/announcements/ingest` & `GET /api/copilot/announcements/search?symbol=600519.SH&q=...&top_k=5`
- 切片保留 Markdown 表格结构并带 `chunk_overlap`；入库 `announcement_chunk` 时，若配置 `EMBEDDING_API_KEY` 则调用 OpenAI 兼容 API 生成 `1024` 维向量，否则仅建 FTS 索引。
- 搜索响应 `200`:
  ```json
  {
    "status": "OK",
    "symbol": "600519.SH",
    "retrieval_mode": "hybrid",
    "reranked": true,
    "items": [
      {
        "chunk_id": "0194...",
        "chunk_index": 1,
        "title": "贵州茅台2026年第三季度报告",
        "published_at": "2026-10-26T00:00:00Z",
        "source_name": "巨潮资讯/公开公告",
        "source_url": "https://...",
        "has_table": true,
        "excerpt": "| 指标 | 本期 | 同比 | ...",
        "context_excerpt": "拼接同文档相邻块(N-1,N,N+1)并去重重叠尾巴后的完整上下文",
        "score": 0.9027
      }
    ]
  }
  ```
- `status` 枚举：`"OK" | "NO_EVIDENCE"`；`retrieval_mode` 枚举：`"hybrid" | "fts_only"`。

### 3.3 `GET /api/copilot/financials/{symbol}/breakdown`
- 整合结构化指标 + 混合检索公告，输出财报人话拆解结构：
  ```json
  {
    "status": "OK",
    "symbol": "600519.SH",
    "name": "贵州茅台",
    "summary": "一句话客观结论",
    "beats": ["超预期/亮点事实（含确定性数字）"],
    "risks": ["风险雷区/背离提示（含确定性数字）"],
    "metrics": [],
    "citations": [
      { "title": "...", "published_at": "2026-10-26", "source_name": "...", "source_url": "..." }
    ],
    "disclaimer": "仅供个人投研辅助，不构成任何买卖建议或收益承诺。"
  }
  ```

## 4. Wave 3：5 工具 MCP、盘后异动简报与 SSE 投研搭子对话

### 4.1 盘后自选异动简报 `GET /api/copilot/brief/eod?trade_date=YYYY-MM-DD`
- 默认拉取自选池最近交易日涨跌幅 `|pct_chg| >= 3.0%` 或放量（`volume >= 20日均量 * 1.8`）标的，结合公告检索产出客观归因（无公告匹配则显式标注 `"暂未查到直接公开公告催化"`）。
- 响应 `200`:
  ```json
  {
    "trade_date": "2026-12-12",
    "generated_at": "2026-12-13T08:00:00Z",
    "watchlist_count": 3,
    "anomaly_count": 1,
    "prompt_chips": [
      "为什么 300750.SZ 今天放量异动？",
      "用大白话拆解 600519.SH 最新财报的亮点和风险"
    ],
    "items": [
      {
        "symbol": "300750.SZ",
        "name": "宁德时代",
        "close": "265.40",
        "pct_chg": "4.25",
        "volume_ratio": "2.15",
        "anomaly_tags": ["涨幅超3%", "放量异动"],
        "attribution": "客观归因摘要或暂未查到直接公开公告催化",
        "citations": [
          { "title": "...", "published_at": "2026-12-12", "source_name": "...", "source_url": "..." }
        ]
      }
    ],
    "disclaimer": "仅供个人投研辅助，不构成任何买卖建议或收益承诺。"
  }
  ```

### 4.2 SSE 投研搭子对话 `POST /api/copilot/chat/stream`
- 请求体：`{ "message": "帮我看看茅台三季报有没有雷", "symbol": "600519.SH" | null, "session_id": "可选" }`
- 响应：`Content-Type: text/event-stream; charset=utf-8`，事件帧格式 `event: <type>\ndata: <json>\n\n`：
  - `agent_start`: `{ "run_id": "...", "session_id": "..." }`
  - `tool_start`: `{ "tool_call_id": "...", "tool_name": "get_financial_metrics", "label": "正在查询贵州茅台财报指标...", "args": { "symbol": "600519.SH" } }`
  - `tool_end`: `{ "tool_call_id": "...", "tool_name": "get_financial_metrics", "status": "ok"|"error"|"blocked", "duration_ms": 85, "source": "postgresql_cache", "as_of": "2026-09-30" }`
  - `token`: `{ "delta": "贵州茅台..." }`
  - `replace`: `{ "reason": "compliance_guardrail", "content": "合规替换后的完整客观内容" }`
  - `card`: `{ "headline": "一句话结论", "facts": [], "citations": [], "follow_ups": [], "disclaimer": "..." }`
  - `done`: `{ "run_id": "...", "evidence_count": 2, "compliance_triggered": false, "duration_ms": 1820 }`

### 4.3 标准 5 工具 MCP 清单（只读，输出限重 <= 20KB）
1. `search_symbol(query: str, limit: int = 10)`
2. `get_market_snapshot(symbol: str, days: int = 30)`
3. `get_financial_metrics(symbol: str, periods: int = 4)`
4. `search_announcements(symbol: str, query: str, top_k: int = 5)`
5. `get_watchlist_brief(trade_date: str | None = None)`
