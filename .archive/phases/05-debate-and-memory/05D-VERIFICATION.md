# Ticket 05D 独立只读审查报告（05D-VERIFICATION）

- **审查对象**：`E:\stockagent\stock-p5-05D`，分支 `feat/p5-05d-main-agent-research-tools`，首审基线 `main` (`5706487`)..`ba816a4`，二审增量 `ba816a4..c46cfcc`（当前 HEAD `c46cfcc`）
- **审查基准**：`AGENTS.md`、`.planning/STATE.md`、`docs/specs/0006-agent-runtime-resilience.md`（L46–64）、`tickets/05D-main-agent-research-tools.md`、`05D-BRIEF.md`、`05D-SUMMARY.md`
- **审查性质**：独立异构、严格只读代码/并发/安全/契约核查（未改动源码、测试、配置、迁移、文档，未读 `docs/ORCHESTRATOR.md`）
- **首审结论**：`BLOCKING`（阻塞 4 条、非阻塞 5 条）
- **最终结论（Round 2 复审）**：**`PASS WITH MERGE CHECKLIST`**（剩余阻塞项 **0** 条，剩余非阻塞项 **0** 条）

---

## 一、阻塞项清单（必须修复后再复审）

| Severity | file:line | rationale & exact fix |
| --- | --- | --- |
| **High** | `frontend/src/copilot-research-card.tsx:33,53-88`<br>`frontend/src/copilot-research.tsx:224-225` | **前后端 DTO 错配导致所有已完成研究卡在主聊退化为损坏的“方案待确认”草稿卡**：后端 `GET /api/copilot/research/tasks`（`backend/copilot/research.py:566-570`）与 `GET /tasks/{id}`（`research.py:623-633`）在每条 `Task` 对象上都会返回 `plan_id` 与 `plan_version`。当 `useTaskMonitor` 轮询到终态并将该 `Task` 写入 `monitor.notices` 后，`copilot-research.tsx:225` 直接用 `mergeResearchCards([...linked, ...notices...])` 展开覆盖，将 `plan_id` 混入主聊 `ResearchCard`。而 `ResearchPanel` 仅按 `plan`（`Boolean(card.plan_id)`）判定待确认草稿，导致真实运行时任务一结束标题立刻变成 `方案待确认`，渲染空的 `版本 · / 来源 / 预算` 以及无效的 `确认并启动`（`expected_version: undefined` → 400）与 `前往编辑` 按钮。`copilot.test.tsx:382-383` 因 mock 省略了 `plan_id` 而漏检。<br>**精确修复**：① `copilot-research-card.tsx` 中改为 `const draft = Boolean(plan && !task)`（或 `card.status === 'needs_confirmation' && Boolean(plan)`），所有待确认标题/正文/按钮分支统一判断 `draft`；② `copilot-research.tsx:225` 合并 `notices` 时仅白名单投影 `ResearchCard` 任务字段（`task_id, symbol, as_of, report_id, status, stage, stop_reason, source_count, cancel_requested_at`），禁止把 `plan_id`/`progress` 合并到主聊卡片；③ `copilot.test.tsx` 的 `/research/tasks` mock 补全真实字段 `plan_id`、`plan_version`、`progress`（且 `/tasks` 不伪造 `summary`，仅在 `research_callback` 带 `summary`），断言终态卡渲染为“已完成”且不出现“方案待确认”或“确认并启动”。 |
| **Medium** | `backend/copilot/agent.py:652-661`<br>`backend/copilot/research_tools.py:129-143` | **硬编码正则过早裁剪工具集与提前截断 ReAct 循环，破坏有效的研究状态/取消/续研/混合请求**：① `agent.py:652-661` 在消息命中 `调研\|竞争优势\|跨来源核验\|深度研究` 且未命中 `报告\|重查\|另[外请]\|同时\|停止` 时，强行将 `active_tools` 裁剪为仅剩 `{start_stock_research, search_symbol}`——导致诸如“宁德时代海外竞争优势的调研进度到哪了？”“把刚才宁德时代海外竞争优势的调研取消掉”“基于上次结论续研宁德时代海外竞争优势”“顺便查财报再调研海外竞争优势”丢失 `get_research_status` / `cancel_research` / `continue_research` / 普通金融工具；② `research_tools.py:129-143` 中 `batch_receipt` 未把 `别跑` 纳入取消词（`research.py:313` 已支持 `别跑`），且在未命中窄正则 `反证\|哪一?页\|章节\|续研\|重查\|竞争优势\|调研` 时，第 1 步调用 `list_research_reports` / `get_research_status` 即返回非空 `receipt`，被 `agent.py:1068` 直接短路到 `synthesize` 结束对话，导致模型无法在第 2 步继续调用 `read_research_report` 或 `cancel_research`（例如“看看宁德时代最近的报告里写了什么风险？”直接回“本页找到 1 条研究记录。”）。此外工具参数被 guardrail 拦截（`status == "blocked"`）也直接短路返回“研究记录不可用”，剥夺模型自纠能力。<br>**精确修复**：① 移除 `agent.py:652-661` 窄白名单裁剪（由系统提示与后端 `Research.change` 兜底），或至少将其限定在无任何状态/取消/续研/报告/混合/记忆意图时，且绝不剔除研究读/取消/续研工具；② `research_tools.py:131` 补齐 `别跑` 并与 `research.py:313` 共用常量；对于 `get_research_status`/`list_research_reports`，仅在用户明确纯查状态/列表或命中多候选取消歧义时返回最终 `receipt`，其余交回主图继续下一步工具调用；`status == "blocked"` 时不短路（仅 `AMBIGUOUS_SYMBOL`、`DAILY_BUDGET_EXHAUSTED`、`BUDGET_EXHAUSTED` 或执行成功回执短路）。 |
| **Medium** | `frontend/src/copilot-research.tsx:168-221,237-263` | **后台通知触发全量历史重拉导致活跃 SSE 轮次重复插入，且同任务报告章节追问卡被吞并到旧轮次**：① `copilot-research.tsx:168-221` 的 `useEffect` 依赖 `[api, revision, notices, active]` 并在 `notices.length` 变化时执行 `restore(true)`；若主聊刚发起新提问（`send()` 已将 `sessionTurn: undefined` 的新 `Turn` 写入状态，后端 `begin_turn_with_lease` 已落库 `user_message`，但 `agent_start` 尚未到达）期间后台任务完成触发 `notices` 更新，`restore(true)` 会把该进行中轮次重复前置到对话顶部；② `copilot-research.tsx:224-225,237-247` 中，`read_research_report` 返回的卡片带同一 `task_id` 与具体 `section`（如 `key_findings`），`mergeResearchCards` 按 `task_id` 将其与早期发起任务轮合并为单卡，`panels(index)` 仅按 `cardsByTurn.findIndex(...)` 挂载到首次出现该 `task_id` 的旧轮次，导致追问轮本身不渲染“打开核心发现与已核实事实”入口且反向篡改旧轮卡片；同时 L242 `c.task_id ? x.task_id === c.task_id : x.plan_id === c.plan_id` 在仅有 `report_id` 的卡片上会出现 `undefined === undefined` 恒真。<br>**精确修复**：① 将首次/切页全量恢复（依赖 `api, revision, active` 且在 `current.current` 活跃流式期间不前置未匹配新轮）与 `notices` 驱动的迟到回调补拉（仅合并 `callbacks` 及已确认的 `plan_id -> task_id` 替换）拆离；② `read_research_report` 带 `section`（或仅报告卡）单独以 `section` 维度渲染在当前追问轮（不与任务生命周期卡按同一 `task_id` 合并），并在 `panels(index)` 显式区分 `task_id` / `plan_id` / `report_id`。 |
| **Medium** | `backend/tests/test_copilot_p5_ticket05d.py`<br>`frontend/src/copilot.test.tsx` | **缺少定稿执行单与验收标准明文要求的 4 项关键边界测试**：对照 `05D-main-agent-research-tools.md` AC（“测试跨日额度、重复回调、取消与成功竞态、**失效报告**及跨用户操作”）与 `05D-BRIEF.md` §四.1：① 缺少**失效报告测试**（在默认 `as_of` 报告完成后写入新 `announcement_directory` / `financial_metric_revision` / `market_bar_cache`，验证 `candidate()` 拒绝复用并新建任务）；② 缺少**并发预扣日额度测试**（两线程/两任务并发调用 `reserve()`，验证 `research_owner_lock` 串行校验不超上海日上限）；③ 缺少 **`read_research_report` → `_collect_evidence()` → `publish_text()` 自动化单测**（验证带 `cell` 原表页码放行、无 `cell`/跨期/越界事实拒答、部分/冲突状态保留，目前仅在付费冒烟脚本覆盖）；④ 缺少**手动重试在同日剩余额度内成功并继承 `budget_id` 与 `total_deadline_at`** 的用例（当前仅测 `tasks=1` 时 409 拒绝），且前端缺少 `停止研究` 竞态与 `确认并启动` 成功转入监控的测试。<br>**精确修复**：在 `test_copilot_p5_ticket05d.py` 补齐上述 4 组真实 PG/Redis 测试；在 `copilot.test.tsx` 补齐带完整后端 `Task` 字段（含 `plan_id`）的终态渲染、`停止研究` 与 `确认并启动` 成功路径测试。 |

---

## 二、非阻塞建议清单（Low）

| Severity | file:line | rationale & exact fix |
| --- | --- | --- |
| **Low** | `backend/copilot/research.py:406-412` | 新鲜度查询仅检查 `announcement_directory`、`financial_metric_revision` 与 `market_bar_cache`，未检查通过 `POST /api/copilot/announcements/ingest` 直接入库 `announcement_parent`（不含巨潮占位词时不会触发写入 `announcement_directory`）的新公告。建议补充 `or exists(select from announcement_parent where symbol=%s and published_at>%s)`。 |
| **Low** | `backend/copilot/research.py:720-723` | `read_research_report` 多报告指代消歧仅检查 `data["symbol"][:6] not in source["content"]`，若用户说“宁德时代刚才那份报告的反证呢？”（按简称而非 6 位代码）且会话存在宁德时代与茅台两份报告，仍会误返 `clarify`。建议同时检查 `symbol_catalog.name`。 |
| **Low** | `backend/copilot/research.py:810-814` | `report_page` 构造 `verified_findings` 时按 `fact["evidence_id"] in selected` 扫描整份 `body["key_findings"]`，若同一 `evidence_id` 对应多条发现且分处不同页，会把别页发现带入本页 `verified_findings`。当 `section == "key_findings"` 时建议仅按本页 `bounded` 的 `fact_id` 过滤。 |
| **Low** | `frontend/src/copilot-research-card.tsx:45-48` | `cancel()` 忽略后端 `POST /tasks/{id}/cancel` 返回值，统一硬写 `cancel_requested_at: 'requested'`。对 `pending` 任务（服务端已直接置 `cancelled`）会短暂显示“正在停止中”直到下一次轮询；建议优先采用后端返回的 `status` 与 `cancel_requested_at`。 |
| **Low** | `backend/copilot/research.py:232-239` | `listing["name"]` 未做空值保护，虽然前序 `catalog.search` 刚命中该标的，但加 `listing and listing["name"] in message` 更稳妥。 |

---

## 三、七大核查域逐项审计结论

1. **无 Goal 单次研究入队接缝与通用任务权限保护（PASS）**
   - `tasks.py:185-220` 仅抽取 `Tasks._insert()` 供 `Research.enqueue()` 调用，保留 `Tasks.dispatch()` / `Tasks._enqueue()` 对非 `eod_brief` 的 `400` 拒绝与 `Tasks.enqueue()` 对非 HTTP 无 Goal 的 `403 Goal required` 门禁。
   - 聊天发起写入真实 `source_channel='agent'`、`goal_id=None` 与服务端 `conversation_id`/`turn_id`，无 HTTP 伪装、无占位 Goal。
   - `Research.write()` 在幂等回放、加锁前后均调用 `check_context(c, context)` 校验活跃轮租约。
   - 聊天待确认草案将 `_origin_conversation_id` 存于 `research_plan.spec`，`view()` 对外剥离所有 `_` 前缀字段，HTTP `create`/`continue`/`edit` 拒绝未知/内部键，`edit` 保留 `_origin_conversation_id` 并在 `start` 继承至 `background_task.conversation_id`；页先聊后复用在 `owner` 锁内仅对活跃且 `conversation_id IS NULL` 的任务补绑，不覆写已有会话、不修改已终结任务。

2. **6 个 FastMCP 工具单源注册、参数校验、并发分级与跨用户隔离（PASS，除路由/短路缺陷见阻塞项 2）**
   - `research_tools.py` 为 6 个工具的唯一定义源，经 `validate_call(config={"strict": True})` 严格校验并经 `register(mcp, toolbox, context)` 注册到 FastMCP，无 `owner_id`/`conversation_id`/`turn_id`/`idempotency_key`/`auto_enabled` 等服务端参数暴露，未知伪造字段全部拒绝。
   - 3 个写工具（`start_stock_research`/`continue_research`/`cancel_research`）归入 `WRITE_TOOLS` + `PERSONAL_TOOLS` 严格串行；3 个读工具（`get_research_status`/`list_research_reports`/`read_research_report`）归入 `READ_ONLY_TOOLS` + `PERSONAL_TOOLS` 支持并行。
   - `get_research_status` 兼容 `task_id` 详情（`task_card` 不暴露 `progress`）与 `(symbol, status, page, limit)` 分页发现；`cancel_research` 强制精确 `task_id`；跨用户读/写/取消/续研均经 `owned()` + `uid()` 返回同构 404。
   - `COPILOT_RESEARCH_AUTO_ENABLED` 默认 `false`；聊天工具省略 `scope` 时显式填充 `list(TOOLS[:-1])`（4 个非公网来源），含 `public_web_search`、超 `max_depth`、否定指令或无依据 `force_refresh` 均退回 `needs_confirmation`。

3. **跨入口等价复用、`~plan_start~` 命名空间与上海自然日共享预算（PASS，锁序零死锁）**
   - 锁序核查：`Research.write()`（`owner → [chat_run_lease] → background_task → research_run → research_plan`）、`Research.start()`（`for_update=False` 读 plan → `candidate()` 锁 task/run → 再锁 plan）、`Budget.reserve()`（`owner → background_task → research_run`）、`Tasks.claim()` / `Tasks.advance()`（`background_task → research_run`，不取 `owner` 锁）、`Tasks.consume()`（`chat_store._lock`，不取研究锁）——全局单调无环，无死锁风险。
   - 客户端 `Idempotency-Key` 经 `strip()` 后以 `~` 开头直接 400 拒绝，保护 `~plan_start~:{plan_id}:{version}` 与 `~call~:` 内部回执命名空间。
   - `as_of_mode` 区分 `explicit`（精确比对）与 `default`（同资料版本检查），严格比对有序 `questions`、有序 `focus_areas`、排序 `scope`、`depth`、`budget`、`parent_report_id` 与 `supplements`。
   - 上海自然日预算在 `owner` 锁内按数据库 `now(c)` 核算：当日账本（`reserved/settled/unknown_held`，排除 `released`）+ 活跃唯一 `budget_id` 链的 `balance()["remaining"]`；执行期 `reserve()` 传 `additional=None` 从活跃链余额转入账本，无双算；手动重试计入当日新任务数并继承原 `budget_id` 与 `total_deadline_at`；预算耗尽后复用与查询仍放行，新建直接拒答且研究侧 0 次付费调用、主图短路 0 次收尾模型调用。

4. **Outbox 回调原子性与上下文/记忆隔离（PASS）**
   - `Tasks.consume()` 在同一 PG 连接与事务中写入 `task_callback_receipt` 并调用 `Research.callback(c, t)`，持有 `chat_store._lock(c, conv)` 直接 `_insert()`（未调自开连接的 `append_batch()`），写入 `entry_type='assistant_final'`、`turn_id='research_callback:<task_id>'`、`payload_json.kind='research_callback'`，摘要按 `callback_max_chars` 截断。
   - `chat_store._project()`、`_handoff()`、`_summarize_epoch()`、`begin_turn()`（闲置时长与开/闭轮统计）、`search_history()`、`read_history()` 与 `memory_store.dreaming()` 全部排除 `research_callback`，同时 `latest_seq` 计算保留真实全量序号，不破坏 `seq` 游标。

5. **流程回执直出、报告章节分页与事实核验（PASS，含低优先级改进项）**
   - `report_page()` 默认仅返限长摘要与章节目录；按 `section` 对内部条目分页返回 `total_items / page / page_size / has_more / next_page / items` 与本页 `evidence_refs`，超 16KB 先降为 `page_size=1`，单条仍超限返回 `truncated=True` 防止全文进模型/存储。
   - `report_facts()` + `publish_text()` 对 `read_research_report` 逐条校验 `visible()` 时点、原表 `cell` 字段完整性、禁词、年份/报告期与指标关键词，未豁免整工具。
   - `chat_store.recent_research()` 仅注入本会话最近 3 条 `{task_id, report_id, symbol, status, as_of}`，无摘要或外部长文泄露。

6. **前端主聊集成与 05C 复用（FAIL — 见阻塞项 1、3）**
   - 阻塞项 1（`Task.plan_id` 污染主聊终态卡）与阻塞项 3（活跃流期重复插入轮次、章节追问卡被吞并）需修复。
   - 顶部通知与主聊去重逻辑（`!chatTasks.includes(t.task_id)`）、409 `VERSION_CONFLICT` 禁用按钮并提示重确认、保持 `ResearchPage` 挂载不中断活跃 SSE 及零新增迁移/npm 依赖/端口改动均已核实合规。

7. **测试真实性与文档同步（PARTIAL — 测试缺口见阻塞项 4；文档 PASS）**
   - 现有后端测试真实使用 PG 独立 schema + 双 Redis DB 11，覆盖真并发双入口复用、跨用户 404、回滚重试、Dreaming 排除、0 次收尾模型调用与串行写/并行读，但缺少阻塞项 4 列出的 4 项必填边界测试；前端测试因 mock 漏 `plan_id` 未检出阻塞项 1。
   - `.planning/STATE.md` 共 35 行（`<= 100`），已同步 05C PR #31 合入状态与 05D 长期约束；`.planning/phases/05-debate-and-memory/HANDOFF.md` 已同步 05C PR #31 与 05D；`05D-SUMMARY.md` 含修改文件表、命令与日志、DeerFlow/Pi 差异自查、真实 DeepSeek 冒烟实测与诚实剩余边界。
   - 无任何 SQL 迁移改动、无新增 npm 依赖、`frontend/vite.config.ts` 未改动、`docs/` 未改动。

---

## 四、返修后复审准出清单

1. 修复阻塞项 1（`ResearchPanel` 区分 `draft = Boolean(plan && !task)` + 投影 `monitor.notices` 字段）并更新 `copilot.test.tsx` 使用含 `plan_id` 的真实 `Task` DTO。
2. 修复阻塞项 2（`agent.py` 取消对状态/取消/续研/混合请求的过早工具裁剪；`research_tools.py` 修复 `batch_receipt` 过早截断与 `别跑` 一致性）。
3. 修复阻塞项 3（拆分历史恢复与迟到回调补拉，避免流式期重复插入；保留当前轮的报告章节追问卡独立渲染）。
4. 补齐阻塞项 4（后端：失效报告、并发日额度预扣、`read_research_report` 证据核验与拒答、手动重试同日余额与截止继承；前端：真实 `Task` DTO 终态卡、停止研究与确认启动路径）。
5. 复跑后端回归、前端 Vitest + TypeScript + Build 与 Ruff Lint，日志重定向至 `logs/` 并提交后发起复审。

---

## 五、Round 2 独立复审（`ba816a4..c46cfcc`）

### 1. 阻塞项逐条闭环核验

| 原阻塞项 | 修复位置 | 复审结论 |
| --- | --- | --- |
| **#1 High**（`Task.plan_id` 污染主聊终态卡） | `frontend/src/copilot-research-card.tsx:34,64,77,92`<br>`frontend/src/copilot-research.tsx:241-253`<br>`frontend/src/copilot-contract.ts:137`、`copilot-research-model.ts:112` | **CLOSED**：`ResearchPanel` 统一按 `const draft = Boolean(plan && !task)` 渲染待确认分支；`copilot-research.tsx` 合并 `monitor.notices` 时仅白名单投影 9 个任务卡片字段，彻底剥离 `plan_id`/`plan_version`/`progress`；`copilot.test.tsx:383-444` 改用含 `plan_id`/`plan_version`/`progress` 且无 `summary` 的真实 `Task` DTO 实测通过。 |
| **#2 Medium**（主图窄正则裁剪工具与 `batch_receipt` 误短路） | `backend/copilot/agent.py:649-652`<br>`backend/copilot/research_tools.py:11,126-153`<br>`backend/copilot/research.py:13,313` | **CLOSED**：完全移除 `agent.py` 的硬编码工具集裁剪，全量工具对模型可见；`CANCEL_REQUEST` 统一覆盖 `取消\|停掉\|停止\|终止\|别跑`；`batch_receipt` 对 `blocked`/`error` 与中间发现调用交回主图继续，仅对预算耗尽、歧义标的、多候选取消、写操作/读报告及纯状态/列表问答短路。返修后重跑真实 DeepSeek 冒烟（`logs/05d-rework-smoke.log`）全绿。 |
| **#3 Medium**（流式期历史重拉重复轮次 + 章节卡被吞并） | `frontend/src/copilot-research.tsx:168-298` | **CLOSED**：拆分全量恢复（`[restore, revision, active]`，受 `!current.current` 保护）与迟到回调补拉（`[restore, notices]`，`initial=false` 绝不前置新轮）；`localReport` 将带 `section` 或仅 `report_id` 的卡片与任务生命周期卡解耦，保留在各自追问轮渲染，且 `panels(index)` 显式区分 `task_id`/`plan_id`/`report_id` 消除 `undefined === undefined`。 |
| **#4 Medium**（4 项后端边界测试 + 前端缺口） | `backend/tests/test_copilot_p5_ticket05d.py:334-606`<br>`frontend/src/copilot.test.tsx:381-522` | **CLOSED**：后端补齐真实 PG/Redis 4 组测试——`test_stale_report`（4 源失效）、`test_parallel_daily_reserve`（`Barrier(2)` 真并发预扣 + `pg_locks` 咨询锁断言）、`test_retry_inherits_chain`（同日额度内重试继承 `budget_id` 与 `total_deadline_at`）、`test_cell_publication`（页级 `verified_findings` + 原表 `cell` 放行/拒答 + 部分/冲突保留 + 公司名消歧）及 `test_research_discovery_loop`；前端补齐真实 `Task` DTO、`cancelled/running/succeeded` 取消竞态、`确认并启动` 监控转入、章节卡归位与流式期不重复恢复测试。 |

### 2. 非阻塞项（Low × 5）闭环核验

1. `backend/copilot/research.py:411`：新鲜度检查补充 `announcement_parent`（9 占位符/9 参数精确对齐）——**CLOSED**。
2. `backend/copilot/research.py:735-751`：多报告指代消歧经 `symbol_catalog` 同时匹配 `name` 与 `code`，对比 `UUID` 列表——**CLOSED**。
3. `backend/copilot/research.py:834`：`section == "key_findings"` 仅遍历本页 `bounded` 构造 `verified_findings`——**CLOSED**。
4. `frontend/src/copilot-research-card.tsx:48-58`：`cancel()` 直接采用后端响应 `status`、`stage`、`report_id ?? result_ref_json?.report_id` 与 `cancel_requested_at`——**CLOSED**。
5. `backend/copilot/research.py:236-238`：`listing` 空值保护已补齐——**CLOSED**。

### 3. 边界、回归与文档核验

- **红线边界**：`main..HEAD` 全量变更零 SQL 迁移改动、零 npm 依赖新增、`frontend/vite.config.ts` 未改动、`docs/` 与 `docs/ORCHESTRATOR.md` 未改动。
- **并发与锁序**：`c46cfcc` 未引入任何新锁或逆序锁，严格维持 `research_owner_lock(owner) → background_task → research_run → research_plan`。
- **文档与实测记录**：`.planning/STATE.md` 共 35 行（`<= 100`），已同步 05D 返修态与任务状态优先/章节卡归位约束；`HANDOFF.md` 与 `05D-SUMMARY.md` 已记录红转绿验证、真实 DeepSeek 复跑冒烟（含独立 05B 现金流样本）、173 项后端回归、86 项前端测试、Ruff、TypeScript 与 Build 结果。

### 4. Merge Checklist（合并前门禁）

- [ ] 提交 `05D-VERIFICATION.md` 更新并推送 `feat/p5-05d-main-agent-research-tools`
- [ ] 创建以 `--base main` 为目标的 PR，确认远程 CI 全绿（后端 pytest / Ruff / 前端 Vitest + TypeScript + Build / `STATE.md <= 100` 校验）
- [ ] 保持已知运行边界透明（实测冒烟为进程内主图与后台 worker，前端为 Vitest/jsdom，非浏览器/代理链路）并获人类批准后合入 `main`

