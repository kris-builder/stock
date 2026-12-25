# 05A-stock-research-engine — 个股研究计划、执行与报告

- **Status**：`in-progress`（四项选型已定稿，已完整吸收 GPT 开工前 P0-1 至 P0-5 修订与 8 组验收补充）
- **Blocked by**：`04-goals-and-background-tasks`、`03b-memory-amendment-separation`（均已合入 `main`）
- **交付物**：阶段目录 `05A-SUMMARY.md`（含精确命令、通过数、真实 300750.SZ 冒烟指标与「DeerFlow/Pi 原版 vs 本地实现差异自查表」）与独立异构复核 `05A-VERIFICATION.md`（由独立审查线程出具，开发线程严禁自写）。

## 必读文档指针

- `AGENTS.md`（全文）
- `.planning/STATE.md`（全文）
- `docs/specs/0006-agent-runtime-resilience.md` L41–57
- `docs/ARCHITECTURE.md` L13–18、L34–49
- `docs/DATABASE.md` L12–22、L36–49
- `docs/ENGINEERING.md` L17–29、L79–85

## 并行隔离边界与严格禁区

- **隔离工作树**：`E:\stockagent\stock-p5-05A`，分支 `feat/p5-05a-stock-research-engine`（基于 `main`）。测试 API / Web 默认端口 `8105` / `5205`，使用独立测试 PG schema 和隔离 Redis DB（默认 DB 14）。
- **迁移脚本**：`backend/copilot/migrations/008_research_reports.sql`，全部新表主键统一使用 `UUID PRIMARY KEY DEFAULT copilot_uuidv7()`。
- **严禁触碰清单**：
  1. 严禁修改 `001`–`007b` 历史迁移脚本；
  2. 严禁读取或修改 `docs/ORCHESTRATOR.md`；
  3. 严禁在本票实现 `05B` 的全量 PDF 解析、公开网页搜索或主聊流式金融核验（`009_research_sources.sql` 归属 05B）；
  4. 严禁改动 `frontend/` 页面（归属 05C）；
  5. 严禁向主聊天 `FastMCP` / `CopilotToolbox` 注册 `start_stock_research` 等研究工具（归属 05D）；
  6. 严禁另建第二套任务调度器或给研究子图/主图挂 `PostgresSaver`。

## 定稿技术契约（已吸收 GPT P0-1 至 P0-5 全部修订）

### P0-1 · 打通研究专用入队、原子发布与结果分离

1. **复用 04 `Tasks` 拆解载荷校验与专用入队**：
   - 保持通用 `POST /api/copilot/tasks` 仅接受 `eod_brief`（禁止用任意 payload 绕过研究计划确认）；在 `Tasks` 内按 `task_type` 拆出载荷校验与注册机制，供 Research Service 调用服务端专用入队方法（`task_type = "stock_research"`，05A 支持无会话、无 Goal 的 HTTP 研究，payload 仅存服务端冻结版本引用 `{plan_id, plan_version, run_id}`）。
   - `Tasks.claim` 领取关联 Goal 任务时兼容非 `eod_brief` 载荷，不无条件索引 `trade_date`。
2. **计划冻结与入队同事务 + 初次启动部分唯一约束**：
   - `POST /api/copilot/research/plans/{id}/start` 在**同一短事务**内：锁 `research_plan FOR UPDATE` → 校验 `owner_id`、`expected_version`（冲突 `409 VERSION_CONFLICT`）、预算与幂等 → 冻结写入 `research_plan_version` → 写 `background_task`、`research_run`（`is_initial_start=TRUE`）与 `task_event`。
   - 建立部分唯一约束 `CREATE UNIQUE INDEX research_run_initial_start_uidx ON research_run (plan_id, plan_version) WHERE is_initial_start = TRUE;`：对同一计划版本重复发起初次启动，**即使换了不同 `Idempotency-Key` 也复用并返回原 `task_id`**；手动 `POST /tasks/{id}/retry` 创建 `is_initial_start = FALSE`、`retry_of_task_id = failed_task_id` 的关联新任务，不被初次唯一索引阻断，且原失败终态保持不变。
3. **同事务原子报告发布（严禁先发布再调 `advance`）**：
   - 在事务外完成报告正文与章节对象准备；在 `Tasks` 新增事务内发布钩子（如 `advance_with_publish(token, publish_fn)`）：在**同一 PG 短事务**内按固定锁序先锁 `background_task FOR UPDATE` → 再锁 `research_run FOR UPDATE` → 复核 `status='running'`、`worker_id`、`lease_epoch`、租约未过期、未超单次与研究总截止、`cancel_requested_at IS NULL` 与 `handled_supplement_version == run.supplement_version` → 原子写入 `research_report`（`UNIQUE(task_id)`）、`research_report_section`、更新 `research_run.published_report_id`、更新 `background_task` 为 `succeeded`、写 `task_event` 与 `task_callback_outbox`。
4. **区分 `artifact_id` 与 `report_id` 回读**：
   - 修复 `Tasks.read(action="artifact")` 直接索引 `result_ref_json["artifact_id"]` 导致的 `KeyError`：当任务结果仅含 `report_id` 时返回约定错误（`404`/`409 ARTIFACT_NOT_AVAILABLE`），严禁抛 500。
   - 研究报告通过 `/api/copilot/research/reports/{id}` 按 `owner_id` 独立永久回读，不继承 `eod_brief` 的 30 天产物过期策略。

### P0-2 · 统一时间、步数、预扣账本与费用口径

1. **研究总截止 `total_deadline_at` 与每尝试单次截止分离**：
   - `research_run` 在**首次领取**时持久化 `total_deadline_at = clock_timestamp() + effective_budget.max_duration_seconds`（自动重领绝不重置总时限！）。
   - `Tasks.claim` 支持按任务类型读取有效单次时限（`stock_research` 显式支持深度档 420s 或按服务端配置裁剪后的有效时长），令 `execution_deadline_at = LEAST(clock_timestamp() + per_attempt_timeout, total_deadline_at)`；计划确认前返回裁剪后的最终有效预算与计价口径（`pricing_version`）；所有外部工具/模型调用超时按剩余总时长动态收紧。
2. **明确 `step` 定义与核验/报告预留额度**：
   - `max_steps` 定义为**可扩展取证轮次**（`quick=4`、`deep=8`、`custom<=8`），不等同于 6 个流水线阶段；反证轮、并行检索、模型调用（含 `search_announcements` 内部 embedding/rerank 付费调用）均明确扣减对应预算项。
   - 开始新一轮扩展前必须先为「核验 + 报告生成」预留最低额度；若剩余额度不足以跑模型总结，允许基于已核验事实确定性组装 `partial` 报告。
3. **并发安全预算预扣账本（`research_budget_ledger`）**：
   - 字段包含：`id (UUIDv7)`、`owner_id`、`scope_type ('plan'|'task')`、`scope_id`、`reservation_id (UNIQUE)`、`attempt_no`、`lease_epoch`、`pricing_version`、`usage_source ('actual'|'estimated')`、`status ('reserved'|'settled'|'released'|'unknown_held')`、`steps`、`searches`、`model_calls`、`tokens`、`duration_ms`、`cost_usd (NUMERIC(20,6))`、`created_at`、`settled_at`。
   - **规划防双扣**：`POST /plans` 在调用收费模型前先持久化草案身份与 `Idempotency-Key` 映射，重复提交不二次付费；规划与执行分开记账。
   - **预扣-结算状态机**：每次外部调用前在预算主体事务锁内检查 `已结算 + 未结预留 + 本次上界 <= 有效上限` 后落 `reserved` 再释放连接；每笔预留**最多只能 `settled` 或 `released` 一次**（`WHERE reservation_id=%s AND status='reserved'`）；仅在确认请求未发出时允许 `released`；若已发出但本地超时/崩溃，保守转 `unknown_held`（标记 `estimated`）并计入已用额度，**严禁把未知费用归零**；重发按新 `reservation_id` 预扣；旧执行者仅可幂等补记原请求实耗，严禁推进任务。
   - 自动重试沿用累计消耗；手动 `POST /tasks/{id}/retry` 校验剩余额度或显式新预算授权（不可换 `task_id` 绕过用户上限）。
   - 并发控制：`COPILOT_RESEARCH_PARALLEL_WORKERS`（默认 4）与 Ticket 04 `COPILOT_TASK_MAX_WORKERS` 联动受总并发槽约束。

### P0-3 · 严格 `as_of` 时点过滤（防止历史研究混入未来信息）

- 明确独立保存四类时间：`background_task.created_at`、`research_report.created_at`、`research_run.as_of`（上海时区感知 `TIMESTAMPTZ`）、以及每条证据的 `published_at`（含精度 `published_precision: 'timestamp'|'date_only'|'unknown'`）与 `report_period`。
- **所有材料在进入聚合、指标计算和模型输入前先按 `as_of` 过滤**：
  1. **财务数据**：逐期核验 `published_at` 与精度；`date_only`（上海零点）且日期等于 `as_of` 当天（`as_of` 早于当日 24:00 / 收盘判定不足以证明当时可见）则排除；同比、ROE 等派生指标的全部输入期均须满足时点条件；每期附对应当期出处（禁止把最新一期引用复用给历史各期）；当前单表 `UPSERT` 无法证明历史未修订旧值时，将对应历史对比标为缺口并在 `unavailable_sources` 说明（不伪造历史结论）。
  2. **行情数据**：先按 `trade_date <= as_of_shanghai_date` 过滤再计算区间高低与均量；历史 `as_of` 优先使用 `raw`（不复权）避免引入事后复权因子，若仅有最新前复权且无历史复权校验则显式标注缺口。
  3. **公告与快讯**：公告 `published_at <= as_of`（同日上海零点无法证明收盘前可见时排除）；快讯严格过滤 `published_at <= as_of` 且先过滤再截断 Top-K，严禁将次日/盘后消息带入历史研究。

### P0-4 · 步骤断点恢复、在途补充与确定性非重试终态

- **稳定 `step_key`**：在 `research_run_step` 内按 `(step_kind, phase='gather'|'counter_evidence', question_hash, source_scope, input_version)` 生成稳定 `step_key`，区分正向取证与反证检索（避免同一问题的反证被当成重复问题过滤），记录 `attempt_no` 与 `lease_epoch`。
- **步骤与证据增量落库 + 执行权复核**：每次落库证据、步骤结果、剩余问题队列均在同一短事务内校验 `(worker_id, lease_epoch, status='running', 租约未过期, 未超总截止, cancel_requested_at IS NULL)`；按步骤行增量落库与合并，严禁多 Worker 用旧 JSON 覆盖队列；重启恢复仅复用仍适用（未失效）的 `succeeded` 步骤。
- **在途补充与发布同锁序竞态裁决**（统一先锁 `background_task FOR UPDATE` → 再锁 `research_run FOR UPDATE`）：
  - 补充先提交（`supplement_version + 1`，禁止改 `symbol` 或放宽预算）→ 发布检测到 `handled_supplement_version < run.supplement_version` 时，必须返回执行下一安全步骤消化补充（若预算不足则把未完成补充显式写入 `gaps`，**严禁静默遗漏**）；
  - 发布先提交（任务已终态）→ `POST /tasks/{id}/supplements` 返回 `409 TASK_ALREADY_FINISHED`，提示通过 `POST /reports/{id}/continue` 发起续研。
- **确定性终态不重试**：在 `Tasks.advance` 支持 `retryable: bool = True`；对 `zero_evidence`、`unauthorized`、`budget_exhausted`、`invalid_plan` 直接终态 `failed` 并写明 `stop_reason`，**严禁进入通用重试反复扣费**；取消先提交则零报告发布。

### P0-5 · 以问题相关证据判定交付质量、不可变报告与财务背离规则

1. **逐问题证据相关性判定**：
   - 每个研究问题记录独立状态：`answered` / `partially_answered` / `conflicted` / `unanswered` 及对应 `evidence_ids`。
   - 仅有行情数据不能证明“海外业务竞争力”等基本面/业务问题 → 核心问题全部 `unanswered` 即为 `zero_evidence`，明确拒答/失败，**严禁生成伪成功报告**。
   - 区分“可用工具”“实际查到材料”“材料能支撑的判断”；明确标注 05B 未接入来源（如 `announcement_full_pdf`、`public_web_search`）不可用；公告目录仅能证明披露发生；摘要必须回溯到已核验发现。
   - 交付档位：全部核心问题有支撑才允许 `delivery_status='complete'`；部分覆盖但有有效证据则交付 `delivery_status='partial'` 并逐项列出 `gaps` 与 `open_questions`。
2. **确定性财务背离规则（删除未定义 `0.7` 阈值）**：
   - 基于现有 `compute_metric` 字段，当**同口径同期归母净利润同比上升（`> 0`）且经营现金流同比下降（`< 0`）** 时，确定性触发派生子问题追查应收账款/存货/回款变化与反证解释，通过公告检索查证，未查到则写入 `open_questions`；明确单测覆盖缺值、零利润、负利润及累计 vs 单季口径混用，绝不误触发。
3. **不可变报告、严格引证校验与续研分支**：
   - `research_report`、`research_report_section`、`research_evidence_snapshot` 仅允许新增、无更新/覆写路径（并附内容指纹 `content_sha256`）。
   - 发布前逐条校验 `evidence_id` 属于本 `owner_id`、本 `run_id`、同 `symbol` 且满足 `as_of`。
   - `POST /reports/{id}/continue` 校验 `parent_report_id` 归属与同 `symbol`（跨用户/不存在同构 `404`）；并发续研按 `parent_report_id` 显式成树（各自独立 `report_id` 与递增版本/分支标识，互不覆盖）。

### HTTP 契约清单（前缀 `/api/copilot/research`，全部经 `get_owner_id` 零信任校验）

- `POST /plans`（201，证券核对：非单只 A 股 400、歧义返 409 + `candidates` 绝不擅选；支持 `Idempotency-Key`）
- `GET /plans`、`GET /plans/{id}`（分页与恢复草案）
- `PATCH /plans/{id}`（增删排序编辑问题/范围/预算，`expected_version` 冲突 409，预算只降不升）
- `POST /plans/{id}/start`（202 + `task_id`，冻结版本，同版本重复启动即使换键也复用原 `task_id`）
- `GET /tasks?symbol=&status=&limit=`、`GET /tasks/{id}`（阶段、已完成步骤、剩余问题、来源数、已用/剩余预算、失败原因与 `report_id`）
- `POST /tasks/{id}/supplements`（在途补充）、`POST /tasks/{id}/cancel`（取消）、`POST /tasks/{id}/retry`（仅限失败任务，重验权限预算，按幂等键建关联新任务）
- `GET /reports?symbol=&from_date=&to_date=&limit=`、`GET /reports/{id}?section=&page=&page_size=`、`POST /reports/{id}/continue`
- 隔离白名单只读工具：`get_market_snapshot`、`get_financial_metrics`、`search_announcements`、`get_market_news`；越界调用（记忆写、聊天历史、任务委派、交易）硬拒绝并单测覆盖。

## Acceptance criteria（原 05A 验收 + GPT 8 组反例补充）

- [ ] **AC1（计划、歧义、并发启动与隔离）**：300750.SZ 仅凭代码或专题创建草案，编辑/恢复/确认；歧义名返候选不擅选，ETF 拒入个股研究；旧版本启动 `409`；同一计划版本并发启动（即使两把不同幂等键）只产生一个初次 `task_id`；无会话、无 Goal 可查进度和报告；非本人读写/补充/取消/重试/续研全部同构 `404`。
- [ ] **AC2（原子发布与崩溃恢复）**：研究入队中断、报告写完但终态前崩溃均回滚无半份报告；恢复后仅 1 个成功终态、1 份报告、每消费端 1 条有效回调；重跑跳过已完成步骤。
- [ ] **AC3（预算竞争与未知费用保护）**：规划与执行独立记账；两请求竞争最后一笔预算不超限、不重复结算；模型收费后结算前崩溃保守占额不归零；手动 `retry` 不绕过授权预算上限。
- [ ] **AC4（时限与重领不重置）**：深度任务跨过 300s 仍按有效 420s 推进（或按裁剪后展示时限执行）；重启/重领继承 `total_deadline_at` 不重新获得完整时限与预算。
- [ ] **AC5（旧执行者、补充与取消竞态）**：旧 Worker 晚到不可写步骤或发报告；补充先提交必有结果或显式 `gaps`，发布先提交则补充 `409`；取消先提交零报告发布；确定性失败不进入重试。
- [ ] **AC6（财务背离、5 类终止与时点隔离）**：固定样本利润增/现金流降触发应收/存货与反证追查（含缺值/零负利润/口径边界）；证据充分、资料冲突、重复问题、预算用尽、零证据分别终止且原因可查；仅有行情却问海外竞争力拒答不伪造成功；同日盘后公告、次日新闻、未证历史修订财报均不进入模型与报告；越界工具调用被拒绝。
- [ ] **AC7（真实 300750.SZ 冒烟）**：脚本跑一次真实 300750.SZ 海外业务竞争力研究并途中补充海外产能风险（允许诚实 `partial` 交付），在 `05A-SUMMARY.md` 留存脱敏计划、检索轮次、日期、引用、费用、耗时与报告 ID。
- [ ] **AC8（升级、回归与文档同步）**：验证空库、`007 → 007b → 008`、`007b → 008` 升级；全量回归既有 `eod_brief`、通用 `/tasks/{id}/artifact`（含报告任务不抛 `KeyError`）、取消与 `01R/02/03/03b/04/Wave1–3`；同步更新 `docs/DATABASE.md`（执行 `node scripts/sync-doc-toc.mjs`）、`.planning/STATE.md`（<= 100 行，同步更正 03b 已合入状态）与 `.planning/phases/05-debate-and-memory/HANDOFF.md`。
