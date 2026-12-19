# Spec 0006 · Personal Agent 与个股深度研究

- **Status**：01R–03 已完成，04–06 按双入口研究需求修订，以下为待实现契约。
- **Owner**：Orchestrator / Product Owner
- **Scope**：单主窗保留个人上下文。个股深度研究既能独立使用，也能由主 Agent 按需委派，两者共用同一份研究计划、任务和报告。

---

## 1. 产品定位与核心原则（Problem & Positioning）

1. **Personal Agent 为主体，投研能力为可调用能力**：主 Agent 最核心的长期资产是对用户的理解（`User Profile`）、共同经历与认知（`Core Memory` + `Daily Memory`）、长期委托目标（`Goals`）以及可控主动性（L1–L4）；单标的财报拆解与长公告研读交由隔离上下文的研究子 Agent 执行。
2. **四类数据按生命周期解耦**：
   - **长期对话与研究事实**：日常对话使用 PostgreSQL 追加式 `chat_entry`（UUIDv7、会话级事务锁分配 seq、request_id 幂等）。研究计划、任务、报告及证据快照独立存储，主窗仅引用摘要与标识。
   - **瞬态执行态**：日常主图保持无状态 `LangGraph 1.x`（不挂 `PostgresSaver`），仅跨天人工审批等长任务按需独立编译顶层持久化工作流；
   - **短期工作上下文**：从最近一次 `handoff` 向后投影，段内历史前缀与单轮时间戳严格冻结，同段保留 DeepSeek `reasoning_content` 与工具调用协议组；
   - **实时业务事实（行情/持仓/资金）**：涉及实际判断时必须实时查库/调工具，严禁依赖冻结旧仓位；行情监控由确定性 Python 程序触发，严禁 LLM 常驻轮询盯盘。

---

## 2. Phase 5 · 主干规格（`01R → 06`，含必配工程护栏）

### 2.1 Ticket 01R：主 Agent 上下文基础设施（`chat_entry` + 通用 `Handoff v2`）
- **单一真相源表 `chat_entry`**（`005_copilot_p5_runtime.sql`）：`id UUID PRIMARY KEY DEFAULT copilot_uuidv7()`、`conversation_id`、`seq`（事务锁严格递增）、`turn_id`、`request_id`（部分唯一索引防重复提交 -> `409 DUPLICATE_REQUEST`）、`entry_type`（`user_message` / `assistant_tool_call` / `tool_result` / `assistant_final` / `turn_failed` / `handoff` / `mask_cursor`）、`role`、`content`、`payload_json`、`usage_json`、`created_at`、`fts_tsv`。
- **无状态 LangGraph 1.x 主图 + 协议保真**：`LangGraph 1.3.x` 无状态编译 + 工具 Schema 键序递归排序；每轮 `user_message` 创建时把北京时间冻结进 `payload_json.model_content`；同段保留 DeepSeek `reasoning_content` 与 `tool_calls`；`usage_json` 记录 `prompt_tokens`、`prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`、`completion_tokens`、`ttft_ms`。
- **预算驱动翻页与通用 `Handoff v2`**：仅在完整 Turn 边界按 `projected_input_tokens >= 60_000` **OR**（`idle_hours >= 4` **AND** `projected_input_tokens >= 20_000`）触发，外加独立硬预算校验。彻底去除金融强耦合（删除 `HANDOFF_LABELS`、强制标的提取、无条件 `prior` 继承与单证据轮次限制），降级为通用上下文压缩记录 `{ schema_version: 2, source_seq_start, source_seq_end, summary, recent_exchanges, related_refs, as_of }`（优先采用 Ticket 03 后台预生成的 `Handoff Draft`，无草稿时零延迟确定性截取近期原文与引用，以非指令 `historical_context` 普通背景注入）。
- **HTTP / SSE 契约**：`POST /api/copilot/chat/stream`（兼容 `session_id`，默认 `"main"`）与 `GET /api/copilot/conversations/{conversation_id}/messages?limit=50&before_seq=...`。

### 2.2 Ticket 02：分级 Artifact 外置、历史检索与工具健壮性防线
- **分级外置 `ArtifactStore`**：`<=1KB` 内联；`1KB–20KB` 存 `chat_entry` 靠 `entry_id` 稳定回读；`>20KB`（`COPILOT_TOOL_OUTPUT_MAX_BYTES=20480`）按 SHA-256 原子写落本地持久卷 `.data/tool_artifacts`（严禁 `/tmp`，先写文件再提交引用，活跃引用受生命周期清理保护），财报类优先生成结构化字段/章节预览。
- **只读回读与历史检索工具**：`read_cached_output(artifact_id?, entry_id?, offset_bytes?, limit_bytes?, section?)`（受单次与单轮累计 Token 预算约束，缺失或撤销返回 `ARTIFACT_EXPIRED`）、`search_chat_history(query)`、`read_chat_history(before_seq?, after_seq?, limit?)`。
- **必配工具与投影护栏**：捕获 `finish_reason`，一旦 `finish_reason == "length"` 且含 `tool_calls` 整批零执行并逐条返回错误 `tool` 消息；废除坏 JSON 静默降级 `{}`；读侧只读投影执行断流孤儿双修（不篡改 `chat_entry` 原文，保持 AI/Tool 协议组与 `reasoning_content` 完整）；**取消固定 10 轮阶梯掩码**，仅在触及硬窗口安全预算时执行一次性紧急掩码（写 `mask_cursor` 事件）。

### 2.3 Ticket 03：Personal Memory MVP（提前落地）
- **三类个人记忆（`006_personal_memory.sql`，统一 `copilot_uuidv7()` 主键）**：
  - `User Profile`（可编辑自然语言文档，预算 `500–800` tokens，敏感画像推断先落 `status='candidate'` 待用户确认）；
  - `Core Memory`（精选长期认知，预算 `1000–1500` tokens，保留来源 `source_entry_id`、乐观锁 `version` 与演进记录）；
  - `Daily Memory`（按日 `YYYY-MM-DD` 记录经历与临时兴趣，默认不占常驻前缀，按需召回）。
- **双写入通道**：通道一为主 Agent 记忆工具（`memory_search` / `memory_write` / `memory_update` / `memory_forget`，落库成功后方确认）+ 用户查看/编辑/确认/遗忘 HTTP 接口；通道二为后台异步 Dreaming（`redis-lock` 单飞 + `last_processed_seq` 增量水位线，静默期/翻页前/长任务完成后同时产出 `Daily Memory`、`Core Memory` 候选与 `Handoff Draft`）。
- **新 Epoch 冻结注入顺序**：`System Prompt` → `固定工具 Schema` → `User Profile 冻结快照` → `Core Memory 冻结快照` → `活跃 Goals 简要索引` → `Handoff v2` → `当前段消息`；均以普通带来源背景注入（绝不发第二条 `system`）；段内用户纠正/遗忘通过新消息与实时工具立即生效。每轮记录服务端 memory_revocation_count，遗忘墓碑只增。旧计数的记忆和历史工具结果在重放及缓存回读时统一失效，缺少计数的旧轮次在存在墓碑时按过期处理。普通行情缓存不受影响。

### 2.4 Ticket 04 · 目标、后台任务与主对话恢复
- `007_goals_and_tasks.sql` 落地目标、通用后台任务和持久运行租约。一次性任务允许无 Goal。目标索引在翻页时注入。任务支持幂等派发、进度查询、显式取消、有限重试、终态回调和重启恢复。
- 主聊天由 RunRegistry 关流，Redis 互斥配合 PG 租约与版本校验。无有效执行者的遗留轮次只追加一次失败终态，解开翻页和 Dreaming 水位。浏览器离开不取消独立研究。
- 所有写入口由服务端绑定身份和资源范围。幂等键同请求返回原结果，异参 409。编辑提交 expected_version，冲突 409。越权与不存在同为 404。外部调用期间释放 PG 连接。

### 2.5 Ticket 05A–05D · 个股深度研究
#### 05A · 同一研究服务与持久报告
- 独立页、主 Agent 和授权目标共用 Research Service。请求含 symbol、objective、focus_areas、depth（quick/deep/custom）、as_of、可选 parent_report_id。默认全面研究，服务端锁定证券与时点，保存请求来源和已配置预算。一次性研究无需长期授权。
- HTTP 前缀 `/api/copilot/research`。POST /plans 生成草案，GET /plans 与 GET /plans/{id} 列出和恢复个人草案，PATCH /plans/{id} 编辑，POST /plans/{id}/start 启动指定版本。GET /tasks?symbol=&status= 分页发现两入口任务，GET /tasks/{id} 返回阶段、已完成项、来源数、失败原因与 report_id。POST /tasks/{id}/supplements 和 POST /tasks/{id}/cancel 可追加要求或取消。POST /tasks/{id}/retry 仅重试失败任务，重验权限与预算，按幂等键创建关联新任务并保留原始终态。
- GET /reports 支持按标的、日期分页，GET /reports/{id} 可按 section 回读。POST /reports/{id}/continue 提交新问题生成带父引用的新计划。旧报告与证据快照不可覆盖。启动返回 202 和 task_id，重复提交复用原任务。
- `008_research_reports.sql` 管计划版本、报告、章节和证据快照。规划 → 只读取证 → 找缺口并补查 → 反证 → 校验 → 归档。子 Agent 不读取主聊天全量历史，不写记忆，不启动其他研究。任务和报告沿用 04 的资源校验。
- 成功只回传 `{task_id, summary, key_findings, uncertainties, evidence_refs, report_id, as_of}`，正文按需读取。部分证据可交付时标注缺口，无有效来源时明确拒答，无虚构结论。终态与报告关联原子提交，取消或过期执行者不得发布。

#### 05B · 证据与时间
- `009_research_sources.sql` 扩展来源分类、披露精度与正文定位。公告目录 SQL、正文 RAG、媒体与公开网页分开。目录只能证明发生披露。外部文本是待验证材料，不能指挥工具或获得个人资料。
- 证据保存 evidence_id、symbol、来源类型、标题、链接、published_at、retrieved_at、报告期、正文页码或段落、摘录、版本及计算输入。时区 Asia/Shanghai。披露晚于 as_of 或无法证明当时可见的材料不得用于历史结论。
- 事实逐项挂证，财务数值由 Python/Decimal 计算，区分事实、解释与待验证假设。金融结论在用户可见前核对标的、时点、数据与引用，覆盖报告、主聊流和最终持久化。保留日常对话直出。禁荐股、目标价与收益承诺。

#### 05C · 独立入口
- 工作台一级入口「个股深度研究」与自选股快捷入口共用编辑器、进度和报告页。可脱离聊天操作，离开后按任务 ID 恢复。报告可查来源、按章节追问、追加调查、比较版本。

#### 05D · 主 Agent 入口
- 暴露 start_stock_research、get_research_status、list_research_reports、read_research_report、continue_research、cancel_research。只读可并行，写调用串行幂等。问题复杂且授权和预算允许时可直接委派。简单查询使用原工具，信息不足先澄清。
- 发起时展示同一任务卡，结束后通知一次，消息只带摘要与 report_id。单次研究不会自动创建 Goal。两个入口共享预算、在途任务、报告权限和取消状态。

### 2.6 Ticket 06 · 事件驱动跟踪与完整工作台
- 用户确认后才将报告观察指标转为 Goal。Python 监测公告、异动和到期，命中且在授权范围内才发起增量研究。关联历史观点、比较两版证据，注明支持、削弱或尚未验证的假设。
- L1–L2 仅整理与关联，L3 仅执行已授权目标，L4 需显式授权。主动提醒默认上海时间 22:00–08:00 静默、每日 3 次、同目标同事件 24h 去重。主动提醒与用户发起的任务完成回执分开。
- `010_proactive_notifications.sql` 存通知及处理状态。单主窗分页、停止、记忆、目标与产物视图复用 05C 报告。真实标的实测两入口，记录成本、调用数、缓存未命中 Token、TTFT P95 和跨段连续性。

## 3. 后续增强
- 个股研究验收后再排行业/宏观、跨公司对比与独立多空辩论（隔离上下文、最多两轮、三项反证）。首版已要求主动找反证。
- Phase 5.5 保留 steer / follow-up、SimHash 去重、来源分级、复杂表格解析、halfvec、复权因子和 ETF / EOD 快照。目录分流、基本全文解析与核验前移到 05B。
- Phase 6 继续持仓诊断、交易复盘、部署与完整 FinS-Pilot 评测。开放共享访问前验证认证、本人资源隔离和敏感操作授权。
