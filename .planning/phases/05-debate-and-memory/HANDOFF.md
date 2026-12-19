# Phase 5 新对话交接单（HANDOFF · R2 Personal Agent 路线）

> 2026-12-18 战略升级定稿：产品定位调整为 **「Personal Agent 为主体 × 专业投研能力为可调用子任务」**（参考 Meta Muse + Hermes + OpenClaw + Letta），采用 **R2 路线**——先完整建成 6 票 Personal Agent 主干，再集中做 Phase 5.5 自用加固与资讯 RAG 纠偏。

## 1. 当前基线与已锁定架构决策

- **当前分支**：`feat/05-03-personal-memory-mvp`（基于已合入 `01R` PR #23、`02` PR #24 的 `main`），已完成 **Ticket 03** 全部 P0（1–4）+ P1（5–9）交付并获 `antigravity / gemini-helium (medium)` 独立只读审查通过（`PASS WITH MERGE CHECKLIST`）、全量后端回归及真实 DeepSeek 跨时间语义冒烟全绿，已提 PR 面向 `main`。
- **下一步**：完成 Ticket 03 共研确认并合入 `main` 后，切新分支启动 **Ticket `04-goals-and-background-tasks`**（建议新开主对话以防长会话漂移）。
- **核心架构铁律**：
  1. **P3 单表真相源**：`chat_entry`（`UUIDv7` + `seq` 事务锁 + `request_id` 幂等）+ 无状态 `LangGraph 1.x` 主图；不给日常聊天挂 `PostgresSaver`（跨天审批类长任务独立编译顶层持久化工作流按需启用）。
  2. **五层记忆与任务分离**：`User Profile`（可编辑自然语言）+ `Core Memory`（精选长期认知）+ `Daily Memory`（先记经历，不急于定长期价值）+ `Goals`（长期委托目标）+ `Chat History`（`chat_entry` 按需检索）；新 Epoch 冻结注入 Profile / Core / 活跃 Goals 索引 / 通用 Handoff v2（普通背景数据，不发第二条 `system`）。
  3. **确定性盯盘与子 Agent 隔离**：行情监控由 Python 确定性调度程序触发，研究/辩论交由隔离上下文 Sub-Agent，仅回传结构化结论与 `report_id`，禁止子 Agent 直接改写核心用户画像。

## 2. Phase 5 · Personal Agent 6 票主干（R2 严格串行：`01R → 02 → 03 → 04 → 05 → 06`）

全部票据位于 `.planning/phases/05-debate-and-memory/tickets/`：

1. `01-chat-entry-and-epoch-runtime.md`（**Ticket 01R**，`done`）：主 Agent 上下文基础设施（`chat_entry` `UUIDv7` + 无状态 LangGraph 1.x + 单主窗无限流 + 预算翻页 + 通用 Handoff v2 + DeepSeek 协议保真与 5 指标埋点）。
2. `02-artifact-and-history-retrieval.md`（**Ticket 02**，`done`，PR #24 已合入 `main`）：分级外置 `ArtifactStore`、`read_cached_output` / `search_chat_history` / `read_chat_history`、原文与预算投影分离、完整终态白名单/坏 JSON/孤儿双修、75% 紧急掩码与真实 `usage` Token 校准。
3. `03-personal-memory-mvp.md`（**Ticket 03**，`done`）：`006_personal_memory.sql` 四张 `UUIDv7` 表（`memory_document`/`memory_revision`/`memory_consolidation_cursor`/`epoch_memory_snapshot`）、主 Agent 4 记忆工具（含写批次串行执行+幂等+版本校验）+ 用户 HTTP 直管与 Profile 合并预览、低风险白名单与敏感 `candidate` 隔离、遗忘全通道防再污染与缓存优先净化、Epoch 冻结快照+HTTP 变更主动送达、Redis 单飞 + PG CAS 累积 `Handoff Draft` Dreaming 及 `"memory"` Artifact 永久引用保护。
4. `04-goals-and-background-tasks.md`（`Blocked by: 03`）：`Goals` 长期委托、一次性/定时/事件触发后台任务（幂等/重试/超时熔断/取消查询）、主聊天基础运行控制（`RunRegistry` 停止取消 + `redis-lock` `409` 会话互斥）。
5. `05-research-subagents-and-debate.md`（`Blocked by: 04`）：单标的深度研究、行业/宏观研究、财报与公告分析、2 轮无状态多空辩论、独立上下文隔离与报告归档。
6. `06-proactive-service-and-workbench-ui.md`（`Blocked by: 05`）：Python 确定性监控触发、历史观点与新事件关联、L1–L4 主动通知过滤（免打扰/频控/去重）、单主窗 + 记忆/目标/产物前端工作台与真数据全链路冒烟。

## 3. 明确延后至 Phase 5.5 的自用加固项（与上方 6 票零重叠）

- **交互双队列增强**：运行中插话纠偏（`steer`）与排队续问（`follow-up`）。
- **¥0 资讯供给与 RAG 纠偏**：公告目录 SQL 与正文 RAG 解耦、东财短新闻剥离、L1→L3 渐进加载、SimHash 18h 去重、`T1–T4` 权威分级、IBM Docling 真长文解析、`halfvec(1024)`、K 线/ETF 持仓/EOD 快照落 PG。
