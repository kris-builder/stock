# Spec 0006: Agent Runtime 三件套与单主窗事件日志上下文管理（P3 定稿）

- **Status**：`Approved`（已按 2026-12-18 双模型交叉验证定稿：`P3 改进版` 单表 `chat_entry` 事件日志 + 无状态 LangGraph 1.x 主图 + 预算驱动无感翻页 + Artifact 外置 + 紧急掩码）
- **Owner**：Orchestrator / Product Owner
- **Scope**：将个人投研搭子从“无状态单轮工作台”升级为生产级有状态 Agent Runtime（Phase 5 Wave 1）：`LangGraph 1.x` 无状态执行主图 + PostgreSQL 单一权威 Append-Only 事件日志 `chat_entry`、单主 Agent 无限滚动连续时间线、预算驱动无感 Epoch 翻页（冻结结构化 Handoff + DeepSeek `reasoning_content` 协议完整保留 + 冻结单轮时间戳）、本地持久化 Artifact 外置与 `entry_id` 分级回读、工具调用截断/坏 JSON 一票拦截、紧急预算掩码、双队列（插话纠偏与排队续问）以及运行取消与同会话并发互斥。

---

## 1. 问题陈述（Problem Statement）

Phase 4 已跑通任意 A 股/ETF 的行情、财报、混合 RAG 与真流式 SSE 单轮闭环，但作为面向个人投资者的长期投研搭子，当前运行时存在五类核心短板：

1. **无状态失忆与“双写分裂”陷阱**：单轮无状态图无法连续追问；而如果把日常只读问答强塞进 `LangGraph PostgresSaver` 同时再建明文历史表，会在进程崩溃时制造两套持久化状态源的一致性分裂（执行态有记录但前端历史缺失，或反之）。日常投研的永久资产是**研究历史与结论卡片**，而非每一步可重试的图节点执行态。
2. **上下文膨胀与缓存经济学误区**：不封顶地把历史全量塞给模型会导致成本暴涨与注意力退化；但固定频率改写历史前缀（如每 10 轮强制掩码）或动态改写旧消息时间戳会击穿 Prefix KV-Cache，在 DeepSeek 30–50 倍缓存命中/未命中价差下反而让账单变贵；同时盲目按固定闲置时长翻页也会误伤短会话或跨午间连续研究。
3. **DeepSeek 协议兼容与工具边界脆弱**：DeepSeek 思考模式携带 `tools` 时要求同段历史完整回传 `reasoning_content`，粗暴剥离协议字段并伪造原生 `assistant` 消息会触发 HTTP 400；同时 `finish_reason="length"`、坏 JSON 静默降级 `{}` 及断流悬空 `tool_calls` 均会导致误调用或 400 死锁。
4. **超长观测不可回读**：>20KB 的财报明细与公告正文被截断后无法按需回读，1KB–20KB 中等观测在紧急折叠时也缺乏稳定回读句柄。
5. **缺少运行中交互控制与并发保护**：用户无法在推理中插话纠偏、排队续问或随时优雅停止，同会话并发提交缺乏互斥与请求幂等门禁。

---

## 2. 解决方案（Solution）

按**数据生命周期解耦**（长期研究历史、短期工作上下文、瞬态执行态、长期业务记忆各归其位），建设单一权威数据源的四层解耦 Runtime：

1. **单一真相源事件日志 + 无状态 LangGraph 主图（Ticket 01R）**：
   - 日常主对话废除 `PostgresSaver` 强耦合，保留 `LangGraph 1.x` 无状态执行图；PostgreSQL 单表 **`chat_entry`**（`id, conversation_id, seq, turn_id, request_id, entry_type, role, content, payload_json, usage_json, created_at, fts_tsv`）成为前端展示、全文检索与模型上下文构建的**唯一权威数据源**（通过事务内会话级 `pg_advisory_xact_lock` 分配严格递增 `seq` 与 `request_id` 唯一幂等约束）。
   - 未来 Wave 3 若需跨天人工审批等长时中断恢复任务，单独编译独立顶层持久化工作流并按需启用 `PostgresSaver`，完成后把结论写回 `chat_entry`，不让日常聊天背负双写复杂度。
2. **上下文构建器 + 协议保真 + 预算驱动无感翻页（Ticket 01R）**：
   - 每次调用从最新有效 `handoff` 事件起向后投影构建模型输入；同一段内**历史消息严格不可变**：每条 `user_message` 在创建时把请求时间戳冻结进 `payload_json.model_content`（`content` 留干净原文给前端与 FTS），绝不重算历史消息；同段内完整保留供应商协议字段（`tool_calls`、`reasoning_content`）。
   - 翻页仅在完整 Turn 边界按**预算驱动**触发：`projected_input_tokens >= 60_000` **OR**（`idle_hours >= 4` **AND** `projected_input_tokens >= 20_000`），写入 `entry_type='handoff'` 事件；新版确定性 Structured Handoff 保存聚焦标的、带日期/证据引用的已确认事实、当前假设与反证条件、未决问题以及带 Token 预算的 `recent_exchanges`，并在新段以**非指令权限的普通背景摘录**注入（绝不伪装成剥离协议字段的原生 `assistant` 消息，绝不注入为第二条 `system` 消息）。
   - `usage_json` 全量记录 `prompt_tokens`、`prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`、`completion_tokens`、`ttft_ms`，支撑后续 5 项核心成本与体验指标观测。
3. **源头控体（Artifact + `entry_id` 分级回读）、工具硬门禁与紧急掩码（Ticket 02）**：
   - 区分持久化阈值与展示阈值：`<=1KB` 内联展示；`1KB–20KB` 落 `chat_entry` 且支持按 `entry_id` 稳定回读；`>20KB` 外置本地持久化文件卷 `ArtifactStore`（SHA-256 寻址、原子写、严禁 `/tmp`），财报类优先输出结构化字段/章节预览并通过 `read_cached_output` 分页/按节回读。
   - **取消固定 20 轮/10 轮强制阶梯掩码**（避免 30–50 倍缓存未命中惩罚），默认严格 Append-Only，仅在单轮工具循环或单段投影触及硬窗口安全预算（`input + reserved_output + safety_margin > model_context_limit`）时触发**紧急掩码**（写 `mask_cursor` 事件，保持 AI/Tool 完整协议组不被拆开）。
   - 同步补齐 `finish_reason="length"` 一票拦截、坏 JSON 禁止降级 `{}` 以及只读投影层断流孤儿双修。
4. **Pi 双队列 + 优雅取消 + 同会话互斥（Ticket 03） & 单主窗无限滚动 UI + 真测（Ticket 04）**：
   - 保留 `redis-lock` 409 会话互斥、`RunRegistry` 取消与 `steer`/`follow-up` 双队列（区分浏览器断开与后台任务状态）；前端按 `seq` 游标无限上翻历史，最后用真实标的与真实 DeepSeek 验证 5 大成本/延迟指标。

---

## 3. 用户故事列表（User Stories）

1. **单主窗无限滚动与刷新恢复**：As a 个人投资者, I want 在单一主搭子聊天窗里持续追问、刷新页面自动恢复并通过向上滚动分页翻阅历史卡片, so that 无需开新对话或切换多个聊天窗。
2. **静默不乱翻页、长聊不失忆**：As a 个人投资者, I want 平时碎片化问两句不莫名其妙摘要失真，深度聊长后系统自动以包含标的、投资假设、反证条件与近期问答的结构化交接无感翻页, so that 回答始终连贯且费用可控。
3. **超长结果按需翻阅与财报结构化预览**：As a 个人投资者, I want 财报/公告过长时先看核心指标与章节目录，需要时搭子能精准分页或按章节回读原文, so that 关键财务条款不会丢失。
4. **坏参数、思考模式与断流自愈**：As a 个人投资者, I want 无论模型截断、坏 JSON、思考模式多轮还是中途断流，下一轮继续提问都稳定不报 HTTP 400, so that 投研对话永不死锁。
5. **运行中插话、排队续问与优雅停止**：As a 个人投资者, I want 生成中随时停止、插话纠偏或排队下一问，且连点发送时系统幂等/互斥防乱写, so that 交互丝滑且记录始终准确。

---

## 4. 实现决策（Implementation Decisions）

### 4.1 单一权威事件日志（`chat_entry`）与无状态主图（Ticket 01R）

1. **依赖与连接池**：
   - `pyproject.toml` 升级 `langgraph>=1.0,<2`、`langgraph-checkpoint-sqlite>=3.0,<4`，新增 `psycopg-pool>=3.2,<4`；**本阶段不引入 `langgraph-checkpoint-postgres`**（日常主图保持无状态编译 `builder.compile()`，Wave 3 按需为独立顶层持久化工作流引入）。
   - `CopilotDatabase` 维护单例 `psycopg_pool.ConnectionPool`（保留测试 `search_path` 连接参数，启用 `dict_row`），在 `CopilotService.close()` 统一关闭。
2. **PostgreSQL 迁移 `005_copilot_p5_runtime.sql`**：
   - 建单表 `chat_entry`：
     - `id UUID PRIMARY KEY DEFAULT gen_random_uuid()`
     - `conversation_id TEXT NOT NULL`（长度 `1..255`，未传默认 `"main"`，兼容 `session_id`）
     - `seq BIGINT NOT NULL`（单会话内严格递增，写入事务内先取 `pg_advisory_xact_lock(hashtextextended('copilot:conv:' || conversation_id, 0))` 再分配 `COALESCE(MAX(seq), 0) + 1`）
     - `turn_id TEXT NOT NULL`（归属同一次用户提问及其完整工具/回答周期）
     - `request_id TEXT`（可选客户端幂等键）
     - `entry_type TEXT NOT NULL CHECK (entry_type IN ('user_message', 'assistant_tool_call', 'tool_result', 'assistant_final', 'turn_failed', 'handoff', 'mask_cursor'))`
     - `role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool', 'system_event'))`
     - `content TEXT NOT NULL DEFAULT ''`（供前端展示与全文检索的干净正文）
     - `payload_json JSONB NOT NULL DEFAULT '{}'::jsonb`（冻结 `model_content`、`reasoning_content`、`tool_calls`、`tool_call_id`、`tool_name`、`card`、`symbol`、`headline`、`handoff`、`error` 等结构化载荷）
     - `usage_json JSONB NOT NULL DEFAULT '{}'::jsonb`（记录 `prompt_tokens`、`prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`、`completion_tokens`、`ttft_ms`、`model`）
     - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
     - `fts_tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple'::regconfig, coalesce(payload_json->>'symbol', '') || ' ' || content || ' ' || coalesce(payload_json->>'headline', ''))) STORED`
   - 约束与索引：`UNIQUE (conversation_id, seq)`；部分唯一索引 `UNIQUE (conversation_id, request_id) WHERE request_id IS NOT NULL`；`(conversation_id, entry_type, seq DESC)`；`(conversation_id, turn_id, seq)`；`GIN (fts_tsv)`。
3. **持久化粒度（严禁逐 Token 写库）**：
   - 请求接收校验通过（且 `request_id` 未重复）时持久化 `user_message`（`content` 存原始输入，`payload_json["model_content"]` 存创建时冻结的含上海时间戳模型文本）；
   - 工具调用解析完成后持久化 `assistant_tool_call`（保留 `tool_calls` 与 `reasoning_content`）；
   - 工具批次执行完成后持久化对应 `tool_result`；
   - 回答收尾时**单事务原子持久化** `assistant_final`（含完整正文、`card`、`symbol`、`headline`、`reasoning_content` 与 `usage_json`）；
   - 未恢复异常时持久化 `turn_failed`（记录错误原因与已消耗用量），便于识别未完整轮次。

### 4.2 上下文构建器、协议保真与预算驱动翻页（Ticket 01R）

1. **静态前缀与冻结动态上下文**：
   - 唯一 `SYSTEM_PROMPT` 与键序递归排序后的工具 Schema 100% 静态固定；
   - 每次用户提问在写入 `user_message` 时将 `[请求时间: YYYY-MM-DD HH:MM Asia/Shanghai]` 冻结在 `payload_json["model_content"]` 中，后续轮次原样回放历史 `model_content`，绝不移除或重算旧消息时间戳。
2. **DeepSeek 协议字段保真**：
   - `_DeepSeekChatClient`（同步与流式）完整捕获并透传 `reasoning_content`（若有）、`usage.prompt_tokens`、`usage.prompt_cache_hit_tokens`、`usage.prompt_cache_miss_tokens`、`usage.completion_tokens` 及 `ttft_ms`（流式启用 `stream_options={"include_usage": True}`，未返回 `usage` 时按字符确定性估算 `prompt_tokens` 兜底）。
   - 同 Epoch 回放 `assistant_tool_call` 与 `assistant_final` 时，若 `payload_json` 存在非空 `reasoning_content`，必须原样回传给模型；若测试或普通模型无该字段则不强行伪造。
3. **预算驱动翻页与硬预算保护（全部环境变量可配，支持注入时钟）**：
   - **正常翻页条件**（仅在完整 Turn 边界、不存在未闭合活跃轮次时触发）：
     - `projected_input_tokens >= COPILOT_EPOCH_MAX_TOKENS`（默认 `60000`），**OR**
     - `idle_hours >= COPILOT_EPOCH_IDLE_HOURS`（默认 `4`）**AND** `projected_input_tokens >= COPILOT_EPOCH_IDLE_MIN_TOKENS`（默认 `20000`）。
   - **独立硬预算检查**：每次调用 LLM 前校验 `projected_input_tokens + COPILOT_RESERVED_OUTPUT_TOKENS(4096) + COPILOT_CONTEXT_SAFETY_MARGIN(2048) <= COPILOT_MODEL_CONTEXT_LIMIT(128000)`（供 Ticket 02 紧急掩码挂接）。
   - **确定性 Structured Handoff 模板**（落盘为 `entry_type='handoff'`，作为新段首条 `type="historical_context"` 非指令背景用户消息注入，绝不作为第二条 `system` 消息，绝不伪造剥离协议字段的 `assistant` 消息）：
     - 字段：`schema_version` (`1`)、`source_seq_end`、`focus_symbols`、`confirmed_facts`（每项带 `fact`、`as_of`、`evidence_ref`）、`active_hypotheses`、`invalidation_conditions`、`open_questions`、`evidence_refs`、`recent_exchanges`（受 `COPILOT_EPOCH_KEEP_RECENT_TURNS=2` 与 `COPILOT_HANDOFF_RECENT_MAX_CHARS=2400` 预算双重限制）、`as_of`。

### 4.3 工具健壮性门禁、分级外置与紧急掩码（Ticket 02）

1. **工具调用执行前硬门禁**：
   - 捕获 `finish_reason`：若 `finish_reason == "length"` 且含 `tool_calls`，整批零执行并逐条返回可恢复错误 `tool` 消息；
   - 坏 JSON / 非 `dict` 参数严禁静默降级为 `{}`，保留 `parse_error` 由护栏拦截并返回截断后的错误提示（上限 `COPILOT_RECOVERY_ERROR_MAX_CHARS=500`）。
2. **只读投影层断流孤儿双修与紧急掩码（取消固定 10 轮强制掩码）**：
   - 正向为悬空 `tool_calls` 原位补合成错误 `tool` 消息，反向清孤儿 `tool` 消息，保持完整 AI/Tool 协议组不被拆开，且不篡改 `chat_entry` 原始记录；
   - **取消固定 20/10 轮强制阶梯掩码**，仅当接近或触及单次调用硬上下文预算时，对较早完整工具组执行一次性紧急折叠（可落 `mask_cursor` 事件并指向 `artifact_id` 或 `entry_id`）。
3. **分级外置 `ArtifactStore` 与 `read_cached_output`**：
   - `<=1KB` 内联展示；`1KB–20KB` 存 `chat_entry` 支持按 `entry_id` 回读；`>20KB`（`COPILOT_TOOL_OUTPUT_MAX_BYTES=20480`）落本地持久化卷 `COPILOT_ARTIFACT_DIR`（默认 `.data/tool_artifacts`，SHA-256 原子写，严禁 `/tmp`），财报类工具优先生成结构化字段/章节预览 + `artifact_id`。
   - 新增只读工具 `read_cached_output`（支持按 `artifact_id` 或 `entry_id` 分页/按节回读，单次读取与单轮累计受预算上限约束；缺失或过期返回 `ARTIFACT_EXPIRED`）。

### 4.4 双队列、优雅取消与同会话并发互斥（Ticket 03）

1. **同会话并发互斥**：复用 `redis-lock`（`lock:copilot:session:{conversation_id}`，TTL `180s`）+ `RunRegistry`；并发发起返回 `409 (SESSION_BUSY)` 含 `active_run_id`；`finally` 必释放。
2. **优雅取消与零孤儿**：`POST /api/copilot/chat/cancel/{run_id}`（`202` / `200` / `404`）；流式取消立即关流、保留半截文本并写 `assistant_final`（标记 `cancelled`）或 `turn_failed`；工具阶段取消为未执行 `tool_call_id` 补写中止结果；区分浏览器刷新断开与后台任务显式取消。
3. **Pi 双队列**：`steering_queue`（工具批写完后安全边界注入并推 `steer_applied`）与 `follow_up_queue`（本轮回答与 `card` 完成后推 `turn_start` 续跑直至清空再发 `done`）。

### 4.5 对外 HTTP / SSE 接口与前端最小联动契约

| 端点 | 方法 | 请求 / 参数 | 响应与错误码 |
| --- | --- | --- | --- |
| `/api/copilot/chat/stream` | `POST` | `{ message, symbol?, session_id?, conversation_id?, request_id? }`（`session_id` 兼容映射为 `conversation_id`，均未传默认 `"main"`） | `text/event-stream`；参数非法返回 `400`；重复 `request_id` 返回 `409 (DUPLICATE_REQUEST)`；同会话并发（Ticket 03）返回 `409 (SESSION_BUSY)` |
| `/api/copilot/conversations/{conversation_id}/messages` | `GET` | `limit`（默认 `50`，`1..200`）、`before_seq`（可选，正整数游标） | 返回 `{ conversation_id, epoch_seq, latest_seq, has_more, next_before_seq, projected_input_tokens, items }`（按 `seq` 正序返回跨 Epoch 可见问答与卡片） |
| `/api/copilot/chat/cancel/{run_id}` | `POST` | 路径参数 `run_id`（Ticket 03） | `202` / `200` / `404` |
| `/api/copilot/chat/{run_id}/steer` | `POST` | `{ message }`（Ticket 03） | `202` / `404` / `409` |
| `/api/copilot/chat/{run_id}/follow-up` | `POST` | `{ message }`（Ticket 03） | `202` / `404` / `409` |

- **SSE 事件契约**：
  - `agent_start`：`run_id`、`session_id`、`conversation_id`、`turn_id`、`epoch_seq`、`epoch_rotated`；
  - `done`：保留原有 `run_id`、`evidence_count`、`compliance_triggered`、`duration_ms`，新增 `usage`（含 `prompt_tokens`、`prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`、`completion_tokens`、`ttft_ms`）；
  - Ticket 03 增量事件：`turn_start`、`steer_applied`、`run_cancelled`。

---

## 5. 测试决策（Testing Decisions）

测试以 FastAPI HTTP+SSE 路由与真实 `PostgreSQL 16` + 双 `Redis` 为核心接缝，仅外缘 LLM/行情源用可控测试替身（交付前补真 DeepSeek + 真实标的冒烟）：

1. **Ticket 01R 必测**：
   - `chat_entry` 迁移空库初始化 + `001..004 -> 005` 增量升级 + Phase 4 全套零回归；
   - 多轮连续追问：第 2 轮收到第 1 轮冻结的 `model_content`（历史时间戳**零改写**）与完整 `reasoning_content` / `tool_calls` 协议组；单轮卡片证据不串台；`request_id` 重复提交幂等拦截（`409 DUPLICATE_REQUEST`）；
   - 并发 `seq` 分配无冲突；`/messages` 按 `before_seq` 游标分页正序返回跨 Epoch 可见历史且不泄露内部协议行；
   - 预算翻页边界：短会话（`idle >= 4h` 但 `< 20K` tokens）**不误翻页**；`idle >= 4h` 且 `>= 20K` 触发翻页；`>= 60K` 触发翻页；活跃未闭合轮次不翻页；翻页后新段仅 1 条 `system` 消息，Structured Handoff（含聚焦标的/事实/假设/反证/未决问题/受限 `recent_exchanges`）作为非指令背景摘录注入，且不伪造剥离协议字段的 `assistant` 消息；
   - `usage_json` 正确记录缓存命中/未命中 Token 与 `ttft_ms`。
2. **Ticket 02–04 必测**：分级外置与 `entry_id`/`artifact_id` 回读、财报结构化预览、截断与坏 JSON 拦截、孤儿双修、紧急掩码、取消与双队列、前端 `seq` 游标上翻、以及真实标的 + 真实 DeepSeek 的 5 项成本/延迟指标实测。

---

## 6. 范围之外（Out of Scope）

1. **Phase 5 Wave 2**：公告目录 SQL 与正文 RAG 解耦、东财短新闻剥离、`halfvec(1024)`、Docling 长 PDF 解析、SimHash 去重。
2. **Phase 5 Wave 3**：个人持仓 `user_portfolio`（仓位判断必须实时查表，禁止冻结过期持仓）、交易日志、异步冷记忆 `episodic_memory`/`research_note` + `search_memory`、个人投研 Wiki、无状态 2 轮多空辩论子图、以及需要跨天人工审批时独立编译的顶层持久化工作流（按需启用 `PostgresSaver`）。
3. **明确暂不实施**：通用事件溯源框架、分支会话树（`parent_id`）、模型主动调用 `compact` 工具、链式不可变摘要块、固定 10 轮强制掩码。

---

## 7. 补充说明（Further Notes）

1. **向后兼容**：`POST /api/copilot/chat/stream` 兼容旧 `session_id`（不传默认 `"main"`），既有 Phase 4 测试全绿。
2. **成本观测优先于单一缓存命中率**：重点监控「单次完整投研任务成本、每次任务模型调用次数、缓存未命中 Token、首 Token 延迟 P95、跨 Epoch 研究连续性」5 项核心指标。
