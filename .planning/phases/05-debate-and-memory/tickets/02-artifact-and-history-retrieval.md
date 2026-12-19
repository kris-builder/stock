# 02-artifact-and-history-retrieval — 分级 Artifact 外置、历史检索与工具健壮性防线

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`done`（R2 Personal Agent 定位 + 外部交叉审查 P0/P1 边界已实现并通过独立审查与全量回归）
- **Blocked by**：`01-chat-entry-and-epoch-runtime`（`01R`，已合入 `main`）

## 必读文档指针

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L28–L32`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，重点切片 `L17–L29`、`L79–L85`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L13–L49`）、`docs/DATABASE.md`（`L12–L44`）
- **一手参考源码**：
  - `reference/repos/deer-flow/backend/packages/harness/deerflow/agents/middlewares/tool_output_budget_middleware.py`（`L203–L266`）
  - `reference/repos/deer-flow/backend/packages/harness/deerflow/agents/middlewares/dangling_tool_call_middleware.py`（`L37`、`L194–L201`、`L473–L548`）
  - `reference/repos/deer-flow/backend/packages/harness/deerflow/agents/middlewares/model_length_finish_reason_middleware.py`（`L142–L218`）
  - `reference/repos/pi/apps/p2/docs/history-tool.md`（`L18–L56`）

## 并行隔离边界与负边界

- **工作分支**：基于 `main` 的 `feat/05-02-artifact-history-resilience`
- **修改范围**：`backend/copilot/artifacts.py`（新增）、`backend/copilot/chat_store.py`、`backend/copilot/mcp_server.py`、`backend/copilot/guardrails.py`、`backend/copilot/agent.py`、`backend/copilot/service.py`、`.gitignore`、`backend/tests/test_copilot_p5_ticket02.py`（新增），以及仅因严格终态白名单需补齐 `"finish_reason": "tool_calls"` 的既有单测 Mock（`backend/tests/test_copilot_p4_wave3.py`、`backend/tests/test_copilot_p5_ticket01r.py`）
- **严格负边界**：
  - 严禁修改 `001–005` 历史迁移脚本；严禁新增 `006+` 业务表；
  - 严禁提前开发 Ticket 03（Personal Memory）、Ticket 04（Goals/后台任务）或 Ticket 05（Sub-Agent）；
  - 严禁 `UPDATE` / `DELETE` `chat_entry` 既有行（Append-Only 铁律）；
  - 严禁在任何 LLM 工具 Schema 中暴露 `conversation_id`；
  - 严禁将 Artifact 写入 `/tmp`（默认持久化目录 `.data/tool_artifacts`，纳入 `.gitignore`）。

## 已锁定技术选型（5 组均采方案 A）与 P0/P1 修订边界

### 1. 分级外置 `ArtifactStore`、轻量预览器映射与安全 GC（P0-2 / P1-5 / P1-8）

- **三档策略**：
  - `<= COPILOT_TOOL_INLINE_MAX_BYTES`（默认 `1024`）：内联存 `chat_entry.content` 并完整展示，紧急掩码优先豁免；
  - `1KB–20KB`（`<= COPILOT_TOOL_OUTPUT_MAX_BYTES=20480`）：原文存 `chat_entry.content`（不重复写盘），当轮按预算即时展示，折叠、预算受限或跨段回读时通过 `entry_id`（`chat_entry.id`）稳定定位；
  - `> 20KB`（`> COPILOT_TOOL_OUTPUT_MAX_BYTES`）：按 UTF-8 原文 SHA-256 原子落盘至 `${COPILOT_ARTIFACT_DIR:-.data/tool_artifacts}/<sha256[:2]>/<sha256>.blob`（`artifact_id = f"art_{sha256}"`，正则 `^art_[0-9a-f]{64}$`；写同目录独占临时文件 `.tmp-<uuid4>.part` 以二进制 UTF-8 写入避免 Windows `\r\n` 转换，再 `os.replace` 原子发布；同内容幂等命中时刷新 `mtime`）。**必须先落文件成功再提交 `chat_entry` 引用**；磁盘异常降级 `truncate_middle_utf8` 并告警，绝不产生悬空 `artifact_id`。
- **轻量预览器注册映射与版本控制（P1-5 / P1-8）**：
  - 采用轻量字典注册映射（`PREVIEWERS: dict[str, PreviewerSpec]`，不建重型插件体系），内置：
    - `financial_metrics`（`version=1`）：财报/ETF 工具优先产出含 `symbol`、`report_period`、`sections`、`key_metrics`、`artifact_id` 的结构化预览；
    - `json_default`（`version=1`）：通用 JSON 顶层键/`items` 摘要 + UTF-8 安全预览；
    - `markdown_default`（`version=1`）：Markdown `#/##/###` 章节目录 + UTF-8 安全头尾预览；
    - `text_default`（`version=1`）：纯文本 UTF-8 安全头尾预览。
  - 外置预览体受 `COPILOT_ARTIFACT_PREVIEW_MAX_BYTES`（默认 `4096`）约束；`chat_entry.payload_json` 持久化 `preview_type` 与 `preview_version`。
  - **版本失效保护（P1-5）**：`read_cached_output(..., section=...)` 核对 `preview_type` 与 `preview_version`。若版本不匹配或对应预览器不存在，**禁止静默降级为其他章节解析器**，必须显式返回 `PREVIEW_VERSION_MISMATCH` 并提示调用方省略 `section` 使用 `offset_bytes`/`limit_bytes` 原文分页；不传 `section` 时原文分页始终可用。
- **GC 统一工厂装配与并发竞态防线（P0-2）**：
  - 通过统一工厂 `build_artifact_store(...)` 装配 `ArtifactStore` 与引用保护提供者（`ArtifactRefProvider`），默认声明 `required_providers=("chat_entry",)`（后续 Ticket 03/05 可在工厂中追加 `memory` / `research_report` 永久引用保护）。
  - `cleanup_expired(...)` 前置门禁：**缺失任一 `required_providers` 或任一 provider 抛异常时 fail-closed 直接中止清理、删除 0 个文件**。
  - 并发竞态防线：强制执行宽限窗口 `COPILOT_ARTIFACT_GC_GRACE_SECONDS`（默认 `3600`），写入已存在内容寻址文件时 `os.utime` 刷新 `mtime`；GC 扫描先记 `scan_started_at`，再拉取 `protected_ids`，且仅清理 `mtime < scan_started_at - grace_seconds` 的目标。
  - 首版清理优先级：① 超过宽限期的孤立 `.tmp-*.part` 临时文件；② 超过 `COPILOT_ARTIFACT_TTL_DAYS`（默认 `30`）且不在保护集内的过期 `.blob` 文件（受活跃 Epoch、最新 `handoff.related_refs` 与 TTL 内引用保护）。文件缺失或跨会话无引用同构返回 `ARTIFACT_EXPIRED`。

### 2. 工具结果原文与模型投影分离 & 有序预算结算（P0-1 / P1-6）

- **原文与模型投影严格分离（P0-1）**：
  - `execute_tools` Phase 3 严格按原 `tool_call_id` 顺序结算线程安全的单轮工具输出预算 `TurnToolBudget`（上限 `COPILOT_TURN_TOOL_OUTPUT_MAX_TOKENS=16000`）。
  - 在写入 `chat_entry` 前预分配 `UUIDv7` 作为 `entry_id`（单次 `INSERT`，严禁 `UPDATE`），使单轮预算拒绝/截断的 `1KB–20KB` 结果可直接带 `entry_id` 指针。
  - `chat_entry.content` 保留原文（`<=20KB`）或外置预览（`>20KB`）；`payload_json["model_content"]` 持久化**预算结算后的最终模型投影**（当投影与原文不同或被预算截断/拒绝时必写）。
  - `chat_store._project()` 回放 `tool_result` 时优先读取 `payload_json.get("model_content", row["content"])`，确保下一轮回放**绝不会恢复上一轮被预算拒绝的工具全文**，同时 `read_cached_output(entry_id=...)` 仍可读出 `chat_entry.content` 原文。

### 3. 三只读工具（纳入白名单与 FastMCP，服务端绑定 `conversation_id`）（P1-4）

- **`read_cached_output(artifact_id?, entry_id?, offset_bytes=0, limit_bytes=8192, section?)`**：
  - `artifact_id` 与 `entry_id` 互斥二选一，服务端按 `context.conversation_id` 校验归属；
  - UTF-8 安全字节边界分页（起点/终点均落在字符边界，单字符超限时至少前进 1 完整字符防死循环）；单次上限 `COPILOT_READ_ARTIFACT_MAX_BYTES=20480`，并受单轮 `TurnToolBudget` 约束，触顶返回 `TOOL_OUTPUT_BUDGET_EXCEEDED`。
- **`search_chat_history(query?, limit=10, start_date?, end_date?)`（P1-4）**：
  - `query` 与 `start_date`/`end_date`（`YYYY-MM-DD`，上海时区）至少传其一，支持仅按时间范围检索；
  - 严格限定当前 `conversation_id` 且排除当前未闭合 `turn_id`；混合 `chat_entry.fts_tsv` 与 CJK `strpos`/2-gram 匹配；按 `turn_id` 去重并补全同轮上下文，返回结构显式包含 `day_date`（上海时区 `YYYY-MM-DD`）、`matched_role`、`matched_snippet`、`user_utterance`（用户原话）与 `assistant_view`（助手观点），外包非指令提示。
- **`read_chat_history(before_seq?, after_seq?, limit=20)`**：
  - 严格限定当前 `conversation_id`（`limit` `1..50`），支持 `before_seq`/`after_seq` 区间翻阅；全空且 `epoch_seq > 0` 默认返回当前 `epoch_seq` 之前的最近 `limit` 条；附 `day_date` 与非指令包装，不回吐巨型工具全文。

### 4. 工具终态白名单、坏 JSON、读侧孤儿双修、紧急掩码与 Token 校准（P0-3 / P1-6 / P1-7）

- **完整终态白名单（P0-3）**：
  - `_DeepSeekChatClient.chat` 与 `chat_stream` 必须显式输出 `finish_reason`（流式未收到终态或中断时为 `None` 并标记 `stream_complete=False`）。
  - 执行门禁仅允许 `finish_reason in {"tool_calls", "stop"}` 且 `stream_complete is not False`。以下任一异常均**整批零执行**并逐条返回可恢复错误 `tool` 消息（`reason <= COPILOT_RECOVERY_ERROR_MAX_CHARS=500`）：
    - `finish_reason == "length"`（`TOOL_CALL_TRUNCATED`）；
    - `finish_reason` 为 `aborted` / `cancelled` / `content_filter` / `insufficient_system_resource` 或其他非白名单终态（`TOOL_CALL_ABORTED_TERMINAL_STATE`）；
    - 缺失 `finish_reason` 或 SSE 断流未闭合（`TOOL_CALL_MISSING_FINISH_REASON`）；
    - 批次中存在缺失/空/哨兵 `tool_call_id` 或重复 `tool_call_id`（`INVALID_TOOL_CALL_ID` / `DUPLICATE_TOOL_CALL_ID`）。
  - 连续截断/异常终态熔断：`COPILOT_MAX_CONSECUTIVE_TRUNCATED_TOOL_BATCHES`（默认 `2`），达到后强制进入 `force_wrap_up`（连同 `max_steps` 与 `max_calls_per_turn` 共同构成多重熔断）。
- **坏 JSON 严格隔离执行路径与安全投影（P0-3）**：
  - 执行路径（`_normalize_tool_call` → `ToolCallGuardrail.check`）严禁将非法 JSON 或非 `dict` 参数降级为 `{}`（仅空/纯空白字符串视为 `{}`），必须保留 `parse_error` 并拦截返回可恢复错误（限长 `500` 字符）。
  - 坏 JSON 参数规范化为 `"{}"` **仅用于安全投影回放**（`_project()` 及回放历史 `assistant_tool_call`），同时在 `payload_json` 中保留原始审计信息。
- **读侧断流孤儿双修**：
  - `_project()` 纯内存执行正向补齐悬空 `tool_calls`（原位插合成错误 `tool` 消息 `DANGLING_TOOL_CALL`）与反向清理孤儿/重复 `tool` 消息，保持 AI/Tool 协议组与 `reasoning_content` 完整，绝不修改数据库原始行。
- **取消固定 10 轮掩码 → 预算紧急掩码 + 真实 `usage` 校准（P1-6 / P1-7）**：
  - 常规对话 100% Append-Only 零改写；仅当校准后的预算 `calibrated_input_tokens + reserved_output + safety_margin > model_context_limit` 时，一次性从最早未掩码完整工具组起折叠至 `COPILOT_EMERGENCY_MASK_TARGET_RATIO=0.75` 目标水位（优先保留最近 `COPILOT_EMERGENCY_MASK_KEEP_RECENT_GROUPS=1` 组，仍超限则全折）并持久化 `mask_cursor` 事件；无可折组或全折仍超限则保持 `400 CONTEXT_BUDGET_EXCEEDED`。
  - **真实 `usage` Token 校准（P1-7）**：保持 `usage_json` / `done.usage` 既有键集不变（兼容 01R 断言）；每次收到模型真实 `prompt_tokens > 0` 时与调用前估算值比对，计算有界校准因子（clamp `[0.5, 2.5]`，按会话记录于内存及 `assistant_final.payload_json["token_calibration"]`），驱动预算检查、翻页门槛与紧急掩码触发。

## 验收与故障回归矩阵

- [x] **场景 1（分级外置、轻量预览器版本、UTF-8 分页、GC 竞态与保护）**：`>20KB` 中文/Emoji 原子落盘并多页无乱码拼回；`1KB–20KB` 不写盘按 `entry_id` 回读；`financial_metrics` / `markdown_default` / `json_default` 预览与 `preview_version` 失配禁降级返回 `PREVIEW_VERSION_MISMATCH` 但原文分页正常；跨会话与缺失同构返回 `ARTIFACT_EXPIRED`；GC 缺必要 provider 或 provider 异常 fail-closed 零删除、宽限期内新写/刷新文件不被误删、孤立 `.tmp` 与过期无引用 `.blob` 被清理。
- [x] **场景 2（原文与投影分离 & 有序预算结算）**：同轮并行返回多条大工具输出触顶时，Phase 3 按 `tool_call_id` 有序结算；下一轮发新请求验证 `_project()` 回放的是持久化后的预算截断/拒绝投影，绝不恢复被预算拒绝的工具全文，同时 `read_cached_output(entry_id=...)` 仍可读出全文。
- [x] **场景 3（通用跨月历史检索与日期筛选）**：跨 Epoch 写入非金融自然对话与不同日期记录，验证 `search_chat_history` 支持关键词、仅按 `start_date/end_date` 检索、组合检索，返回 `day_date` 且明确区分 `user_utterance` 与 `assistant_view`；`read_chat_history` 区间翻阅不污染默认前缀、不串会话。
- [x] **场景 4（终态白名单、坏 JSON、孤儿双修与连续截断熔断）**：覆盖 `length`、`aborted`、`insufficient_system_resource`、缺失 `finish_reason`、SSE 无终态断流、缺失 `tool_call_id`、重复 `tool_call_id` 全部零执行并逐条回可恢复错误；连续 2 次截断触发 `force_wrap_up`；坏 JSON 对无必填参工具绝不降级 `{}`（错误 `<=500` 字）且投影回放安全消毒；注入悬空 `tool_calls`（含 `reasoning_content`）与孤儿 `tool` 后新请求视图严格闭合且库内原文零改动。
- [x] **场景 5（25 轮零改写、75% 紧急掩码与 `usage` 校准）**：常规 25 轮前缀 100% Append-Only 相等；低窗口触发 75% 紧急掩码并落盘 `mask_cursor`（AI/Tool 配对与 `reasoning_content` 完好）；模拟真实 `prompt_tokens` 高于静态 `bytes/4` 估算值，验证校准因子生效并按校准后 Token 触发预算/掩码保护。
