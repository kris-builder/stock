# Ticket 04: 5 工具标准 MCP + LangGraph SSE 事件流 + 确定性护栏与盘后异动日报

- **Status**: `ready-for-agent`
- **Blocked by**: `01-pg-redis-infra-and-a-share-watchlist`, `02-financial-metrics-and-hybrid-rag`
- **Dependency Wave**: `Wave 3`（合入 Wave 2 成果后执行大脑收口与全栈联调）

## 必读文档指针

- `AGENTS.md`（全文）
- `.planning/STATE.md`（全文）
- `docs/specs/0005-personal-investment-copilot.md`（L1–L47）
- `docs/ARCHITECTURE.md`（L12–L39）
- `.planning/phases/04-copilot-slim-and-p0/CONTEXT.md`（全文）
- `.planning/phases/04-copilot-slim-and-p0/API_CONTRACT.md`（全文）

## 并行隔离边界

- **分支与工作树**：独立 Worktree `E:/stockagent/stock-p4-04`，分支 `feat/p4-04-mcp-sse-eod-brief`（基于已合并 Wave 2 的 `feat/phase4-copilot-p0`）。
- **允许改动范围**：
  - `backend/copilot/` 新增标准 5 工具 MCP Server、工具输出限重截断（`<= 20KB`）、工具前确定性护栏（`fail_closed=True` + 带 `tool_call_id` 拒绝回执）、金融输出合规护栏（含流式重叠留尾 + `replace` 覆写事件）、`LangGraph` 投研搭子单 Agent 事件流、盘后自选异动归因日报接口与路由注册
  - 新增对应后端单测与真实 PG/Redis 端到端集成测试
  - 更新 `.planning/STATE.md` 同步 Phase 4 进展与有效约束
- **严禁触碰**：`frontend/`（除非联调发现契约缺口并经协调者批准）、`docs/ORCHESTRATOR.md`、`.env.local`、`reference/`。

## What to build

1. **标准 5 工具只读 MCP Server + `Pi` 式 `output-limit` 截断**：
   - 使用官方 `mcp` SDK（`FastMCP`）封装 5 个只读工具：`search_symbol`、`get_market_snapshot`、`get_financial_metrics`、`search_announcements`、`get_watchlist_brief`；
   - 参考 `Pi` `output-limit` 思路：所有工具文本输出执行字节上限截断（默认 `20KB`，留头留尾截中间并标注原字节数），防止超长公告撑爆上下文；
   - 所有工具严格只读缓存层（`Redis + PostgreSQL` + 单飞锁），并统一携带 `source` 与 `as_of`。
2. **双层确定性护栏（`DeerFlow` 工具拦截 + 金融合规输出防线）**：
   - 工具调用前拦截器：校验股票代码与参数范围、最大单轮调用上限（防死循环），默认 `fail_closed=True`（策略异常即拦截），拒绝时构造配对 `tool_call_id` 的错误回执消息回传模型自愈；
   - 金融输出合规护栏：SSE 流式输出采用微缓冲 + 留尾重叠窗口拦截硬红线词（如“明天必涨 / 建议满仓 / 目标价 XXX / 稳赚不赔”），命中时推送 `replace` 事件原地替换为合规客观表述；卡片底部强制附加不可删除的免责提示。
3. **盘后自选异动归因日报（`GET /api/copilot/brief/eod`）**：
   - 扫描 `watchlist_item` 对应最近交易日行情，使用确定性规则识别 `|pct_chg| >= 3.0%` 或 `volume >= 20日均量 * 1.8` 的异动标的；
   - 结合 `search_announcements` 匹配当日/近 3 日公告生成客观归因（无公告命中时显式标注 `"暂未查到直接公开公告催化"`），并通过 Redis `brief:eod:{trade_date}` 缓存，动态生成 3–5 个 `prompt_chips`。
4. **`LangGraph` 事件驱动主循环 + SSE 接口（`POST /api/copilot/chat/stream`）**：
   - 使用 `LangGraph` 构建单 Agent 工具调用状态图，驱动标准事件流严格对齐 `API_CONTRACT.md` §4.2（`agent_start` → `tool_start` → `tool_end` → `token` / `replace` → `card` → `done`）；
   - 对接 `.env.local` / 环境变量里的 DeepSeek LLM（`max_tokens >= 4096`），同时提供无外部 LLM Key 时的确定性工具编排降级路径，保证离线 CI 稳定可测。

## Acceptance criteria

1. **MCP 协议与限重验证**：验证 5 个工具通过 MCP 清单可发现、只读返回结构与 `API_CONTRACT.md` 一致，超 `20KB` 文本触发留头留尾截断。
2. **护栏红线验证**：验证 `fail_closed=True` 在护栏抛异常时阻断执行并返回配对 `tool_call_id` 拒绝消息；验证跨分片边界的“明天必涨/目标价 200”违规文本被流式留尾拦截并触发 `replace` 事件，绝不泄漏到前端。
3. **异动日报与无证据拒答验证**：在真实 PG + Redis 上验证异动标的正确识别、有公告附出处、无公告显式标注无催化。
4. **全栈联调与定向测试全绿**：后端与前端联调契约零偏差，全量 pytest 与 Vitest 全绿，结果写入 `SUMMARY.md` 后提交分支。
