# Phase 4 Wave 3 交付总结（Ticket 04）

- **工作树与分支**：`E:/stockagent/stock-p4-04`（`feat/p4-04-mcp-sse-eod-brief`）
- **状态**：已完成实现与真实 PG16 + 双 Redis 全量回归验证，待独立审查与合入。

## 交付清单

1. **双层确定性护栏与输出限重（`backend/copilot/guardrails.py`）**：
   - `truncate_middle_utf8(text, max_bytes=20_480)`：按 UTF-8 字节预算留头（约 45%）留尾（约 45%）截断中间并标注原字节数与省略字节数。
   - `ToolCallGuardrail`：白名单校验 5 个只读工具参数与股票代码、`max_calls_per_turn=8`、支持 `fail_closed=True`（策略异常即阻断），拦截时构造配对 `tool_call_id` 的 `role="tool"` 回执供模型自愈。
   - `StreamingComplianceGuardrail`：24 字符滑窗留尾防跨分片泄漏，拦截确定性涨跌/目标价/买卖指令红线词，触发后通过 `safe_replacement` 生成合规客观摘要。
2. **盘后自选异动归因日报（`backend/copilot/brief.py`）**：
   - `EodBriefService` 扫描 `watchlist_item` 最近交易日行情，按 `pct_chg >= 3.0%`、`pct_chg <= -3.0%`、`volume_ratio >= 1.8`（相对前 20 日非空正成交量均值）打标。
   - 对异动标的检索近 3 日公告（含混合检索与时间窗兜底），生成客观归因与去重 `citations`；无公告命中显式标注 `"暂未查到直接公开公告催化"`。
   - 使用 Redis `brief:eod:{trade_date}`（TTL 300s）缓存，并在自选增删与公告入库时主动失效。
3. **标准 5 工具只读 MCP Server（`backend/copilot/mcp_server.py`）**：
   - 基于官方 `FastMCP("personal-investment-copilot")` 注册 `search_symbol`、`get_market_snapshot`、`get_financial_metrics`、`search_announcements`、`get_watchlist_brief`。
   - 统一通过 `CopilotToolbox` 读取缓存层、携带 `source` 与 `as_of`，并执行 `<= 20KB` 截断。
4. **`LangGraph` 事件驱动主循环与 API 接入（`backend/copilot/agent.py`、`service.py`、`api.py`）**：
   - `CopilotAgent` 使用 `StateGraph` 编排模型规划/确定性降级、工具护栏执行与结果综合；`stream_chat` 严格按 `API_CONTRACT.md` §4.2 输出 `agent_start` → `tool_start`/`tool_end` → `token`/`replace` → `card` → `done`。
   - 在 `api.py` 注册 `GET /api/copilot/brief/eod` 与 `POST /api/copilot/chat/stream`，并在 `watchlist` 与 `announcements/ingest` 路由挂载 `service.brief.invalidate()`。
5. **集成与契约测试（`backend/tests/test_copilot_p4_wave3.py`）**：
   - 覆盖 5 工具 MCP 发现与 20KB 截断、`fail_closed=True` 配对 `tool_call_id` 自愈、跨分片合规拦截与 `replace` 事件、盘后异动日报归因与缓存失效、SSE 事件流顺序与 `NO_EVIDENCE` 拒答。

## 验证结果

- `python -m pytest backend/tests/test_copilot_p4_wave1.py backend/tests/test_copilot_p4_wave2.py backend/tests/test_copilot_p4_wave3.py -q`：**31 passed**（`logs/p4-w3-test.log`）
- `python -m pytest backend/tests -q`：**196 passed**（`logs/p4-w3-full-backend.log`）
- `.planning/STATE.md` 行数保持 `<= 100` 行，未触碰 `frontend/`、`.env.local`、`reference/` 与 SQL 迁移文件。
