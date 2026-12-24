# Ticket 05D 定稿执行单（主 Agent 自主委派与报告复用）

> 本执行单为人类与外部交叉审查定稿后的唯一实施基准，配合 `AGENTS.md`、`.planning/STATE.md`、`docs/specs/0006-agent-runtime-resilience.md`（L46–64）与 `.planning/phases/05-debate-and-memory/tickets/05D-main-agent-research-tools.md` 一并执行。
> **严禁读取或修改 `docs/ORCHESTRATOR.md`**。

## 一、交付边界与架构拍板

- **独立工作树与分支**：`E:\stockagent\stock-p5-05D`，分支 `feat/p5-05d-main-agent-research-tools`（基线 `main` `5706487`）。隔离测试 API / Web 端口默认 `8108 / 5208`（支持覆写），使用独立 PG schema 与隔离 Redis DB。
- **硬边界**：**PG 迁移 无**；严禁新建调度器、严禁新建报告表或策略表、严禁修改 `001`–`009` 迁移文件、严禁新增 npm 依赖或改 `vite.config.ts` 全局默认端口 `15173`、严禁在子 Agent 研究中改写 `memory_document`/`User Profile` 或自动创建 `copilot_goal`。
- **三项架构拍板（修订版 A）**：
  1. **完成回调（零迁移）**：复用 `task_callback_outbox`（`local_history`）与 `task_callback_receipt` 在**同一 PG 连接与同一事务**内（持既有会话锁，严禁调用自开连接的 `append_batch()`）写入 1 条 `chat_entry`（`entry_type='assistant_final'`、`turn_id='research_callback:<task_id>'`、`payload_json.kind='research_callback'`、`payload_json.card.research`）；统一从 `_project()`、`_handoff()` / `_summarize_epoch()`、`memory_store` 整理、闲置时长与轮次统计中排除该类回调条目，保持历史 `seq` 游标与顺序不变。
  2. **双入口复用与上海日预算（零迁移）**：HTTP 与 Agent 双入口共用 `Research` 服务层与 `owner` 事务咨询锁（严格固定锁序：`research_owner_lock(owner)` → `background_task` → `research_run` → `research_plan`，长网络请求在锁外执行）。
  3. **服务端零信任自主授权**：安装默认关闭（`COPILOT_RESEARCH_AUTO_ENABLED=false`），仅用户/服务端显式开启且在约定档位与预算内才直派；模型参数、外部文本与记忆正文绝不可自我授权。

## 二、核心实施要求（已定稿，逐条落实）

### 1. 打通无 Goal 单次研究入队，保留通用任务权限
- **专用内部入队通道**：当前 `Tasks.enqueue()` 对非 `http` 且无 Goal 直接 `403 Goal required`，通用 `Tasks._enqueue()` 对非 `eod_brief` 返回 `400`。请从 `Tasks` 抽取私有插入逻辑（仅限 `Research` 在校验完身份、当前轮租约 `check_context`、研究计划与版本、自主授权范围和单次/日预算后调用），写入真实 `source_channel='agent'` 与服务端 `conversation_id`、`turn_id`，**禁止伪装成 `http` 或创建占位 Goal**；保留通用 `Tasks.dispatch()` / `Tasks._enqueue()` / 定时与事件任务的既有 Goal 权限门禁不变。
- **双入口会话绑定**：
  - 聊天创建待确认草案、用户后续从 05C 编辑并启动：在 `research_plan.spec` 内部保留 `_origin_conversation_id`（`view()` 对外剥离，严禁前端或模型伪造），启动时由服务端继承写入 `background_task.conversation_id`。
  - 网页先启动（`conversation_id IS NULL`）、聊天随后复用：在 `owner` 锁内确认同归属且未终结时原子补绑 `conversation_id`（不覆写已有会话）；若原任务已终结，直接返回报告或终态，不改已终结行。

### 2. 六个主 Agent 研究工具（FastMCP 单源注册，严禁手抄 Schema）
- **写工具（纳入 `WRITE_TOOLS` 与 `PERSONAL_TOOLS`，按调用顺序严格串行）**：
  - `start_stock_research(symbol, objective, questions?, focus_areas?, depth?, scope?, as_of?, force_refresh?)`
  - `continue_research(parent_report_id, questions, objective?, focus_areas?, scope?, as_of?, depth?)`
  - `cancel_research(task_id)`（必须传唯一 `task_id`，支持停止页面发起或聊天发起的本人任务）
- **读工具（纳入 `READ_ONLY_TOOLS` 与 `PERSONAL_TOOLS`，支持并行）**：
  - `get_research_status(task_id?, symbol?, status?, page?, limit?)`：**兼容按 `task_id` 查详情，或省略 `task_id` 按标的和状态分页发现本人任务**（复用 `Research.list(..., "tasks", ...)`，无需第 7 个工具），让主窗可发现网页在途任务；详情不暴露 `progress` 百分比。
  - `list_research_reports(symbol?, from_date?, to_date?, page?, limit?)`：分页返回个人报告索引与限长摘要，绝不返回全文。
  - `read_research_report(report_id, section?, page?, page_size?)`：默认只返摘要与章节目录；传 `section`（`summary/key_findings/questions/gaps/evidence_refs`）时按**章节内部条目分页**（返回 `total_items / page / page_size / has_more / next_page / items` 与本页涉及的 `evidence_refs`），在入模型与 `tool_result` 前先限制条数与字节数（防全文经 `payload_json.evidence`、卡片、历史重放或 Handoff 泄露），`ArtifactStore` 仅作兜底保护。
- **严禁泄漏与伪造**：
  - `owner_id`、`conversation_id`、`turn_id`、幂等键（由 `tool_call_id` 派生）、自主授权状态全部来自服务端 `ToolExecutionContext` 与服务端策略，**严禁出现在 FastMCP / OpenAI 参数 Schema 中**，并在 `_validate_tool_args` 拒绝未知/伪造字段。
  - 补齐 `mcp_server.py`（`CopilotToolbox.execute`、`create_mcp_server`）、`guardrails.py`（`WRITE_TOOLS`、`READ_ONLY_TOOLS`、`PERSONAL_TOOLS`、`_validate_tool_args`）与 `agent.py`（`TOOL_LABELS`）完整接入，避免未匹配分支误入记忆写入映射。
  - 所有跨用户读取、取消、续研、状态查询严格同构 `404`。

### 3. 路由、澄清与自主授权边界
- **路由分层（System Prompt + 确定性防呆）**：
  - 临时讨论行业/方向（如“AI 陪伴会不会是个长期方向？”）：正常讨论，不猜股票、不建任务或订阅；仅在用户明确要研究单只个股但未说明标的或名称有歧义时追问澄清。
  - 简单行情、单期财报指标、公告目录、实时快讯（如“宁德时代昨天收盘多少？”）：使用原普通查询工具直接回答，不发研究任务。
  - 复杂投研、跨期/跨来源/冲突核验（如“宁德时代海外竞争优势能持续吗？”）：先查相关在途任务与已有报告；追问（如“它的反证呢？”）优先读关联报告已有问题、证据与缺口（无独立反证时明确说明，多份报告无法消歧时反问）；明确要求按新公告重查一版时，带新 `as_of` 创建基于父报告的分支。
  - 停止网页任务（如“网页上那个宁德时代任务做完了吗？帮我停掉”）：先用 `get_research_status(symbol=...)` 定位本人活跃任务，仅当目标唯一且仍在运行时调用 `cancel_research(task_id)`；多候选让用户选，已完成则直接回报告。
- **服务端零信任授权策略（`ResearchAutonomyPolicy`）**：
  - 环境变量可配：`COPILOT_RESEARCH_AUTO_ENABLED`（**默认 `false`**）、`COPILOT_RESEARCH_AUTO_MAX_DEPTH`（默认 `quick`）、`COPILOT_RESEARCH_DAILY_MAX_TASKS`（默认 `10`）、`COPILOT_RESEARCH_DAILY_MAX_STEPS`（默认 `32`）、`COPILOT_RESEARCH_DAILY_MAX_SEARCHES`（默认 `128`）、`COPILOT_RESEARCH_DAILY_MAX_COST_USD`（默认 `5`）、`COPILOT_RESEARCH_FRESHNESS_SECONDS`（默认 `21600`，仅筛候选）、`COPILOT_RESEARCH_CALLBACK_MAX_CHARS`（默认 `400`）；并支持按服务/owner 级配置覆盖与本轮用户否定指令（如“先别跑/只给方案”）优先阻断。
  - **显式非网页默认 `scope`**：`start_stock_research` 与 `continue_research` 省略 `scope` 时默认构造不含 `public_web_search` 的四类内部/法定来源并显式写入（严禁省略回落成含公网检索）；若请求含 `public_web_search`、超自动档位（如 `deep`/`custom`）、禁用自动委派或模型单方面提出 `force_refresh` 超出自动边界，则仅建草案返回 `needs_confirmation`（含 `plan_id/version/questions/scope/as_of/effective_budget`）供用户确认后才启动。

### 4. 双入口复用、刷新校验与上海自然日共享预算
- **严格执行顺序**：`归属与权限校验 → 同一请求幂等回放 → 等价在途任务复用 → 适用的已有新鲜报告 → 自主授权/是否需确认判定 → 新增工作单次与上海日预算检查 → 冻结计划并入队`。**日预算耗尽时仍可正常查看已购报告与在途任务状态**。
- **同一请求 vs 等价研究分开处理**：
  - 网页计划 B 复用聊天计划 A 的任务（或反向）后，在 `research_receipt` 写入服务端保留前缀键（如 `~plan_start~:{plan_id}:{version}`，并在 API 入口拒绝客户端传入 `~` 开头的 `Idempotency-Key`），固化 `(plan_id, version) -> task_id`，确保刷新、换幂等键或在任务完成后重击同一计划版本均返回原 `task_id`、绝不重跑。
  - `spec` 记录 `as_of_mode ("default"|"explicit")`（`view()` 剥离或规范输出）：显式历史截止精确比对，两次默认“现在”仅在同一资料版本下等价；比较标的、**有序 `questions`**、有序 `focus_areas`、排序 `scope`、`depth`、`budget`、`parent_report_id` 与在途 `supplements`，不同问题/口径/权限绝不误合并。
  - 新鲜报告复用：6h 窗口仅用于筛选候选，还须核验该标的在 `report.as_of` 之后无新披露公告/新财务修订/新日线且报告实际覆盖当前问题；部分覆盖仅复用有依据部分并注明缺口；无法判断新鲜度时标明原截止与未核实项；历史回看按当时可见资料判定。
- **上海自然日共享预算（防二次扣减、防重试与并发绕过）**：
  - 在 `owner` 事务咨询锁内捕获同一数据库时刻 `now(c)` 计算上海自然日边界；当日已用取 `research_budget_ledger` 中上海当日创建且 `status IN ('reserved','settled','unknown_held')` 的合计（排 `released`），再加当前在途唯一预算链（`budget_id` 去重）的**尚未消耗剩余预留额**。
  - **关键防错**：执行期 `Budget.reserve()` 同样在 `owner` 锁（严守锁序：`owner` 锁 → `background_task` → `research_run`）下校验当日上限，本次预扣从该任务剩余预留额转入账本，**绝不能既算全额剩余预留又叠加本次预扣造成双算**！
  - 单任务余额沿用跨日累计的原 `budget_id` 与原 `total_deadline_at`（跨午夜重核当日剩余额度但不重置任务总截止）；新建与手动 `retry` 按实际新任务计当日任务数，自动租约重领不另计任务数但外部消耗照计；任务数、步数、检索、费用分别校验。

### 5. 流程回执直出、报告事实核验与前端主聊复用 05C
- **流程回执与报告事实分开发布（`agent.py` & `evidence.py`）**：
  - 纯研究流程工具（启动/复用/待确认草案/取消/状态查询/报告列表/硬预算拒答）由服务端基于真实工具回包**确定性直接渲染回复正文与 `card.research`**，不依赖模型自由文本猜测；**硬预算拒答后直接结束并返回确定性回执，绝不再回炉调付费模型收尾**；混合请求分路处理研究回执与金融数据内容。
  - `read_research_report` 经 `_collect_evidence()` 仅将**本页**已核实的事实与对应 `evidence_refs`（含 `report_id`/`section`/页码/原表单元格/冲突与缺口）送入核验，让 `publish_text()` 逐条校验放行（无条件放行整工具禁止），确保有证据原表追问不被误拒、无证据/冲突/部分完成如实呈现。
  - **无回调正文下的指代解析**：`chat_store` 与服务端按 `(owner_id, conversation_id)` 查回本会话最近关联的研究索引（仅 `{task_id, report_id, symbol, status, as_of}`，最多 3 条、无摘要/外部长文），支持“刚才那份报告/它的反证”消歧，多候选无法消歧时反问用户。
- **前端主聊卡片与 05C 深度复用**：
  - `copilot-contract.ts` / `copilot-research.tsx` / `copilot-workbench.tsx`：主聊消息渲染统一研究任务卡（可核验离散状态、直接接入 `monitor.watch`、一键「查看进度」「停止研究」「打开报告 / 指定章节」）与待确认方案卡（展示问题、范围、时点、预算与版本，一键「确认并启动 / 前往编辑」，遇 409 重新确认）。
  - 主聊启动/恢复时加载 `GET /conversations/{id}/messages` 显示历史与 `research_callback` 最终卡；处理终态提交与 Outbox 消费时间差——先由 `monitor` 终态原地更新该 `task_id` 卡片，限定次数补读历史并按 `task_id` 合并迟到回调，顶部通知条与主聊最终卡去重不双弹；切页或停止主聊生成不取消后台研究；收到取消只显“正在停止中”，最终状态以服务端为准。

## 三、严禁边界与文档同步清单

- **严禁触碰**：
  - 严禁新增或修改 `backend/copilot/migrations/` 下任何 SQL 文件；
  - 严禁读取或修改 `docs/ORCHESTRATOR.md`；
  - 严禁新增 npm 依赖或修改 `frontend/vite.config.ts` 默认端口 `15173`；
  - 严禁内部拉起子 Agent 替代独立审查。
- **必须同步的文档**：
  - 更新 `.planning/STATE.md`（严格 `<= 100` 行）：将 05C 刷新为「已由 PR #31 合入 main」，精简沉淀 05D 长期约束；
  - 更新 `.planning/phases/05-debate-and-memory/HANDOFF.md`：刷新 05C 为 PR #31 已合入并记录 05D 状态；
  - 写入 `.planning/phases/05-debate-and-memory/05D-SUMMARY.md`（无 BOM UTF-8），必须包含：**修改文件表、实际运行命令/退出码/用例数/日志路径、DeerFlow/Pi 原版源码 vs 本地实现差异自查表、真实 DeepSeek 模型端到端自主委派实测记录（分项列主聊与研究调用次数/费用、task_id、report_id、可见首字耗时、任务卡耗时、实际覆盖与缺口；若原标的信息不足如实记录并用 05B 现金流样本单验带页码追问，绝不拼凑）以及诚实剩余边界**。

## 四、测试与真实模型冒烟要求（长输出重定向至 `logs/`）

1. **后端 TDD 边界与并发测试**（`backend/tests/test_copilot_p5_ticket05d.py`，真实 PG 独立 schema + 双 Redis DB 11）：
   - 授权与调用：默认关闭不直跑、显式开启 quick 直跑且零 Goal/零画像写入、用户否定/缺上下文/标的不明/公网扩大权限/超档均不擅自运行、原有通用 `Tasks.dispatch` 仍无法绕过 Goal 建研究、写串行/读并行、拒伪造身份/授权/幂等参数、跨用户同构 404；
   - 路由样本：昨日收盘价不派发、行业方向闲聊不猜股、宁德时代海外竞争优势在授权内直派、无标的先追问、预算不足研究侧 0 次收费调用且无额外收尾模型调用；
   - 双入口复用：页先聊后、聊先页后、真并发提交同研究只执行 1 次、复用后完成再点原计划版本仍回原任务；不同历史时点/不同问题顺序/不同范围/显式更新不误合并；
   - 日额度：剩余刚好够（验证预留转账本不双算）、跨上海午夜重置、手动重试受同日额度与原截止约束、超时 `unknown_held` 占额、并发预扣不超限、额度用尽后仍可查旧报告与在途任务；
   - 回调与阅读：Outbox 重复投递/事务回滚/延迟到达/取消vs成功竞态/刷新后仅 1 张最终卡；推进翻页与 Dreaming 记忆整理后均不含回调正文；报告章节内部条目分页、超长章节不入日常上下文、同名多任务澄清、带页码原表事实追问与部分/冲突保留。
   - 同时跑回归套件（`test_copilot_p5_ticket05a.py`, `test_copilot_p5_ticket05b.py`, `test_copilot_p5_ticket04.py`, `test_copilot_p5_ticket01r.py`, `test_copilot_p5_ticket03b.py`, `test_copilot_p4_wave3.py`）。
2. **前端组件、类型与构建**（先 `npm ci` 到 worktree）：
   - `npm test -- --run > ../logs/05d-fe-test.log 2>&1`
   - `npm run typecheck > ../logs/05d-fe-typecheck.log 2>&1`
   - `npm run build > ../logs/05d-fe-build.log 2>&1`
3. **真实 DeepSeek 模型端到端冒烟**（隔离 PG schema + 隔离 Redis DB 13，端口 `8108 / 5208`）：
   - 脚本 `scripts/smoke_p5_05d.py`（日志写至 `logs/05d-smoke.log`）跑通真实模型自主委派 `300750.SZ` 海外竞争优势 → 主聊立即可继续问简单行情且不阻塞、不新增研究任务 → 完成后仅 1 张最终卡 → 主聊追问引用指定章节并查库核对 `chat_entry` 长文未入日常上下文、零 Goal、零画像修改；另用 05B 现金流样本单验带页码原表追问；冒烟后关闭临时服务并清理临时未追踪文件。
4. **Lint 与提交**：
   - `ruff check backend/copilot backend/tests/test_copilot_p5_ticket05d.py scripts/smoke_p5_05d.py > logs/05d-lint.log 2>&1`
   - 全部通过后在 `feat/p5-05d-main-agent-research-tools` 分支提交干净的 git commit。
