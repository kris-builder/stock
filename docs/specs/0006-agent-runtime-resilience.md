# Spec 0006: Personal Agent 主干架构规格说明书（R2 定稿）

- **Status**：`Approved`（2026-12-18 人类审核通过并锁定 R2 路线：Personal Agent 为主体 × 专业投研能力为子任务；已补齐生产工程护栏并清除旧路线残留）
- **Owner**：Orchestrator / Product Owner
- **Scope**：建立以 **Personal Agent 为主体** 的完整 6 票端到端主干（产品设计参考 Meta Muse、上下文工程参考 Hermes Agent、记忆分层参考 OpenClaw、后台整理参考 Letta Dreaming）：`01R` 单主窗上下文底座 → `02` 分级 Artifact、历史检索与工具健壮性 → `03` Personal Memory MVP → `04` Goals、后台任务与主聊天运行控制 → `05` 专业投研 Sub-Agent 与多空辩论 → `06` 确定性触发主动服务与工作台 UI。

---

## 1. 产品定位与核心原则（Problem & Positioning）

1. **Personal Agent 为主体，投研能力为可调用能力**：主 Agent 最核心的长期资产是对用户的理解（`User Profile`）、共同经历与认知（`Core Memory` + `Daily Memory`）、长期委托目标（`Goals`）以及可控主动性（L1–L4）；单标的财报拆解、长公告研读与多空辩论交由隔离上下文的研究子 Agent 执行。
2. **四类数据按生命周期解耦**：
   - **长期对话与研究事实**：PostgreSQL 单表 Append-Only `chat_entry`（RFC 9562 `UUIDv7` 主键 + 会话级 `pg_advisory_xact_lock` 分配递增 `seq` + `request_id` 幂等）；
   - **瞬态执行态**：日常主图保持无状态 `LangGraph 1.x`（不挂 `PostgresSaver`），仅跨天人工审批等长任务按需独立编译顶层持久化工作流；
   - **短期工作上下文**：从最近一次 `handoff` 向后投影，段内历史前缀与单轮时间戳严格冻结，同段保留 DeepSeek `reasoning_content` 与工具调用协议组；
   - **实时业务事实（行情/持仓/资金）**：涉及实际判断时必须实时查库/调工具，严禁依赖冻结旧仓位；行情监控由确定性 Python 程序触发，严禁 LLM 常驻轮询盯盘。

---

## 2. Phase 5 · 6 票主干规格（`01R → 06`，含必配工程护栏）

### 2.1 Ticket 01R：主 Agent 上下文基础设施（`chat_entry` + 通用 `Handoff v2`）
- **单一真相源表 `chat_entry`**（`005_copilot_p5_runtime.sql`）：`id UUID PRIMARY KEY DEFAULT copilot_uuidv7()`、`conversation_id`、`seq`（事务锁严格递增）、`turn_id`、`request_id`（部分唯一索引防重复提交 -> `409 DUPLICATE_REQUEST`）、`entry_type`（`user_message` / `assistant_tool_call` / `tool_result` / `assistant_final` / `turn_failed` / `handoff` / `mask_cursor`）、`role`、`content`、`payload_json`、`usage_json`、`created_at`、`fts_tsv`。
- **无状态 LangGraph 1.x 主图 + 协议保真**：`LangGraph 1.3.x` 无状态编译 + 工具 Schema 键序递归排序；每轮 `user_message` 创建时把北京时间冻结进 `payload_json.model_content`；同段保留 DeepSeek `reasoning_content` 与 `tool_calls`；`usage_json` 记录 `prompt_tokens`、`prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`、`completion_tokens`、`ttft_ms`。
- **预算驱动翻页与通用 `Handoff v2`**：仅在完整 Turn 边界按 `projected_input_tokens >= 60_000` **OR**（`idle_hours >= 4` **AND** `projected_input_tokens >= 20_000`）触发，外加独立硬预算校验。彻底去除金融强耦合（删除 `HANDOFF_LABELS`、强制标的提取、无条件 `prior` 继承与单证据轮次限制），降级为通用上下文压缩记录 `{ schema_version: 2, source_seq_start, source_seq_end, summary, recent_exchanges, related_refs, as_of }`（优先采用 Ticket 03 后台预生成的 `Handoff Draft`，无草稿时零延迟确定性截取近期原文与引用，以非指令 `historical_context` 普通背景注入）。
- **HTTP / SSE 契约**：`POST /api/copilot/chat/stream`（兼容 `session_id`，默认 `"main"`）与 `GET /api/copilot/conversations/{conversation_id}/messages?limit=50&before_seq=...`。

### 2.2 Ticket 02：分级 Artifact 外置、历史检索与工具健壮性防线
- **分级外置 `ArtifactStore`**：`<=1KB` 内联；`1KB–20KB` 存 `chat_entry` 靠 `entry_id` 稳定回读；`>20KB`（`COPILOT_TOOL_OUTPUT_MAX_BYTES=20480`）按 SHA-256 原子写落本地持久卷 `.data/tool_artifacts`（严禁 `/tmp`，先写文件再提交引用，活跃引用受生命周期清理保护），财报类优先生成结构化字段/章节预览。
- **只读回读与历史检索工具**：`read_cached_output(artifact_id?, entry_id?, offset_bytes?, limit_bytes?, section?)`（受单次与单轮累计 Token 预算约束，缺失返回 `ARTIFACT_EXPIRED`）、`search_chat_history(query)`、`read_chat_history(before_seq?, after_seq?, limit?)`。
- **必配工具与投影护栏**：捕获 `finish_reason`，一旦 `finish_reason == "length"` 且含 `tool_calls` 整批零执行并逐条返回错误 `tool` 消息；废除坏 JSON 静默降级 `{}`；读侧只读投影执行断流孤儿双修（不篡改 `chat_entry` 原文，保持 AI/Tool 协议组与 `reasoning_content` 完整）；**取消固定 10 轮阶梯掩码**，仅在触及硬窗口安全预算时执行一次性紧急掩码（写 `mask_cursor` 事件）。

### 2.3 Ticket 03：Personal Memory MVP（提前落地）
- **三类个人记忆（`006_personal_memory.sql`，统一 `copilot_uuidv7()` 主键）**：
  - `User Profile`（可编辑自然语言文档，预算 `500–800` tokens，敏感画像推断先落 `status='candidate'` 待用户确认）；
  - `Core Memory`（精选长期认知，预算 `1000–1500` tokens，保留来源 `source_entry_id`、乐观锁 `version` 与演进记录）；
  - `Daily Memory`（按日 `YYYY-MM-DD` 记录经历与临时兴趣，默认不占常驻前缀，按需召回）。
- **双写入通道**：通道一为主 Agent 记忆工具（`memory_search` / `memory_write` / `memory_update` / `memory_forget`，落库成功后方确认）+ 用户查看/编辑/确认/遗忘 HTTP 接口；通道二为后台异步 Dreaming（`redis-lock` 单飞 + `last_processed_seq` 增量水位线，静默期/翻页前/长任务完成后同时产出 `Daily Memory`、`Core Memory` 候选与 `Handoff Draft`）。
- **新 Epoch 冻结注入顺序**：`System Prompt` → `固定工具 Schema` → `User Profile 冻结快照` → `Core Memory 冻结快照` → `活跃 Goals 简要索引` → `Handoff v2` → `当前段消息`；均以普通带来源背景注入（绝不发第二条 `system`）；段内用户纠正/遗忘通过新消息与实时工具立即生效。

### 2.4 Ticket 04：Goals 长期委托、后台任务与主聊天运行控制
- **Goals 与后台任务（`007_goals_and_tasks.sql`，统一 `copilot_uuidv7()` 主键）**：`agent_goal`（`goal_create` / `goal_update` / `goal_list`，跨翻页不失效）与 `background_task`（支持一次性/定时/事件触发、部分唯一 `idempotency_key` 防重、超时熔断、有限重试、完成回调与取消查询）；主聊天流绝不被后台任务阻塞；跨天人工审批长任务预留独立顶层持久化工作流入口。
- **主聊天基础运行控制**：进程内 `RunRegistry` + `redis-lock` 会话写锁（`409 SESSION_BUSY` 防同会话并发写乱）+ `POST /api/copilot/chat/cancel/{run_id}`（`202`/`200`/`404`，流式中断立即关流、保留半截文本并落盘终态，区分浏览器刷新与显式取消）。

### 2.5 Ticket 05：专业投研 Sub-Agent 与无状态多空辩论
- **独立报告归档与隔离上下文（`008_research_reports.sql`，`copilot_uuidv7()` 主键）**：支持单标的深度研究、行业/宏观研究、财报公告分析与 **2 轮无状态多空辩论（`max_rounds=2` + 3 大反证假设）**；
- **权限与回传契约**：子 Agent 仅拿任务最小上下文、只读调用既有 FastMCP 投研工具与确定性 `Decimal` 计算，**严禁直接修改 `User Profile` / `Core Memory`**；仅回传精简结构化契约 `{ task_id, summary, key_findings, uncertainties, evidence_refs, report_id, as_of }`，完整报告存 `research_report` 供按需回读；严格遵守零荐股/附出处合规红线。

### 2.6 Ticket 06：确定性触发主动服务与完整工作台 UI
- **确定性监控触发 + 历史观点关联**：行情异动阈值、自选新公告与活跃 `Goals` 到期由 Python 调度程序确定性检查（严禁 LLM 常驻轮询盯盘），仅命中实质变化才触发研究 Agent 并检索 `Core`/`Daily Memory` 历史观点。
- **L1–L4 自主性与防骚扰三门禁（`009_proactive_notifications.sql`）**：L1–L2 自动整理与关联，L3 在授权目标内执行研究与提醒，L4（新增长期外联/付费/实际交易）硬拦截需显式授权；叠加免打扰时段（默认 `22:00–08:00`）、每日主动消息上限（`COPILOT_PROACTIVE_DAILY_LIMIT=3`）与 24h 事件指纹去重冷静期。
- **单主窗完整工作台 UI + 真测验收**：单无限滚动主聊天（`before_seq` 上翻 + 停止生成）+ Memory（可编辑/确认/遗忘）/ Goals & Tasks / Artifacts & Reports 轻量视图 + Vitest 绿灯 + 真实标的与 DeepSeek 全链路 5 指标冒烟。

---

## 3. 明确延后至 Phase 5.5 / Phase 6 的项（与上方 6 票零重叠、零残留）

1. **Phase 5.5（自用体验驱动加固）**：
   - 运行中交互双队列增强：Pi 插话纠偏（`steer`）与排队续问（`follow-up`）；
   - ¥0 免费资讯供给与 RAG 纠偏：公告目录 SQL 与正文 RAG 解耦、东财短新闻剥离、L1→L3 渐进加载、SimHash 18h 去重、`T1–T4` 权威分级、IBM Docling 真长文解析、`halfvec(1024)`、K 线 `raw+adjust_factor` / ETF 持仓 / EOD 快照落 PG。
2. **Phase 6 & 6+**：持仓实时查询诊断与交易复盘闭环、2C2G 云端部署与飞书/邮件推送、L1–L4 金融模型效果升级（推理路由 → 金融 Skill → `FinS-Pilot` 多 Seed 评测 → SFT+GRPO）。
