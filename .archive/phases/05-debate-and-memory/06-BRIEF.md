# Ticket 06 定稿执行单（从研究报告到持续跟踪与完整工作台）

> 本执行单为人类与外部交叉审查定稿后的唯一实施基准，配合 `AGENTS.md`、`.planning/STATE.md`、`docs/specs/0006-agent-runtime-resilience.md`（L59–69）与 `.planning/phases/05-debate-and-memory/tickets/06-proactive-service-and-workbench-ui.md` 一并执行。
> **严禁读取或修改 `docs/ORCHESTRATOR.md`**。

## 一、交付边界与总体架构决策

- **独立工作树与分支**：`E:\stockagent\stock-p5-06`，分支 `feat/p5-06-proactive-service-and-workbench-ui`（基线 `main` `d421d8f`）。隔离测试 API / Web 端口默认 `8109 / 5209`（支持覆写），使用独立 PG schema 与隔离 Redis DB。
- **硬边界**：
  - 仅新增一个迁移文件 `backend/copilot/migrations/010_proactive_notifications.sql`（**严禁修改 `001`–`009` 历史迁移**，全部新主键使用 `UUID PRIMARY KEY DEFAULT copilot_uuidv7()`）；
  - 复用既有 `Tasks`、`Research`、`Outbox`、05C 报告页与 05D 回执机制，**严禁新建第二套调度器、严禁 LLM 常驻轮询盯盘、严禁自动交易、严禁新增前端 npm 依赖或改 `vite.config.ts` 全局默认端口 `15173`**；
  - 同一工作树内按三段递进闭环落地与自测：① **执行与数据** → ② **证据与通知** → ③ **完整工作台与 Phase 5 总验收**。

## 二、核心实施要求（已定稿，逐条落实）

### 1. 迁移 `010_proactive_notifications.sql`（空库 `001→010` 与增量 `009→010` 双验证）
- **新增两张表 + 目标监控状态字段**（避免后台每 30 秒扫描写 `no_change` 垃圾行或递增 `copilot_goal.version` 触发用户编辑 409 冲突）：
  - 在 `copilot_goal` 上增补轻量独立监控状态列（或独立 1:1 `proactive_goal_state` 内部状态记录，不改 `copilot_goal.version`）：记录 `origin_report_id`、`latest_report_id`、`last_checked_at`、`last_sync_at`、`covered_through`、`sync_error`、`next_sync_retry_at`、`baseline_established_at`、`pending_visible_json`（跟踪当日仅日期精度的公告次日转可见）。
  - `proactive_event_log`（`UUIDv7` 主键）：`owner_id`, `goal_id REFERENCES copilot_goal`, `goal_version`, `symbol`, `event_type ('announcement'|'price_anomaly'|'schedule')`, `event_key`（非空稳定事件身份）, `event_fingerprint`, `event_time TIMESTAMPTZ`（真实可见时间）, `first_observed_at TIMESTAMPTZ`, `status ('pending'|'waiting_data'|'waiting_budget'|'dispatched'|'completed'|'suppressed'|'failed')`, `decision`, `task_id`, `report_id`, `attempts`, `detail_json`, `created_at`, `updated_at`；**硬约束 `UNIQUE(owner_id, goal_id, event_key)`**（公告取外部 ID + 有效内容版本；行情取交易日 + 规则；定时取计划到期时刻；严禁将扫描时间或随机任务 ID 拼入 `event_key`）。
  - `proactive_notification`（`UUIDv7` 主键）：`owner_id`, `goal_id REFERENCES copilot_goal`, `goal_version`, `symbol`, `event_log_id REFERENCES proactive_event_log`, `task_id`, `report_id`, `parent_report_id`, `event_fingerprint`, `autonomy_level (1..4)`, `status ('pending'|'deferred'|'delivered'|'suppressed')`, `value_reason`, `title`, `summary`, `payload_json`（含新证据引用、`hypothesis_updates`、原观点与下一步待核实项）, `deliver_after TIMESTAMPTZ`, `delivered_at TIMESTAMPTZ`, `read_at TIMESTAMPTZ`, `dismissed_at TIMESTAMPTZ`, `created_at`；**部分唯一约束 `UNIQUE(event_log_id) WHERE event_log_id IS NOT NULL`**，以及 `(owner_id, status, deliver_after)`、`(owner_id, goal_id, event_fingerprint, delivered_at DESC)`、`(owner_id, delivered_at DESC)` 索引。**独立保留 `delivered_at`、`read_at`、`dismissed_at`**，确保已读/忽略的通知仍计入当日送达额度。

### 2. Goal 扩展、修复 `Tasks.claim()` 领取研究目标任务与全局锁序
- **Goal 与授权层级（L1–L4）**：
  - 扩展 `goals.py` 的 `Goal` / `Scope` 支持 `task_type in ('eod_brief', 'stock_research')`、`source_type in ('user', 'agent', 'research_report')` 与 `source_ref_id`；`stock_research` 的 `task_payload` 严格校验结构化监控定义（`symbol`, `parent_report_id`, `origin_report_id`, `watch_items`, `hypotheses`, `counter_conditions`, `questions`, `scope` 默认显式非网页 4 来源, `depth`, `budget`, `event_types`, `anomaly_pct_threshold`, `volume_ratio_threshold`, `min_valid_bars`）。
  - 新增 `POST /api/copilot/research/reports/{id}/watch`（带 `Idempotency-Key`，校验报告本人归属，建立监控基线，**严禁因阅读报告、记忆偏好或一次性研究隐式订阅**），并允许在已有 `PATCH /api/copilot/goals/{gid}` 中暂停、恢复、取消或修改监控条件。
  - **L1–L4 强制门禁**：`L1–L2` 仅整理与关联提醒，绝不自动启动增量研究；`L3` 允许在用户确认的目标范围内执行增量研究；`L4` 必须显式授权；**严禁任何自动交易/下单**；通用 `POST /api/copilot/tasks` 仍仅开放 `eod_brief`。
- **修复 `Tasks.claim()` 与统一调度归属**：
  - 原 `Tasks.schedule()` 仅处理 `eod_brief`（或按 `task_type` 单一分支明确归属），确保每个到期点仅由一处计算与推进。
  - 目标触发的增量研究通过 `Research` 专用内部入口原子登记事件关联、冻结计划版本并入队（写入真实 `goal_id`、`source_channel in ('event','scheduler')`、`conversation_id = NULL`、授权版本 `goal_version` 与事件 ID）。
  - 修复 `Tasks.claim()`：对 `eod_brief` 保留原载荷比对；对 `stock_research` 校验 `owner_id`、目标 `status=='active'`、`authorized=True`、`level in (3,4)`、授权版本匹配、冻结计划与运行记录及事件关联；若待领任务对应的目标已暂停/取消/改权导致永久失效，直接将该待领任务置终态（`cancelled`）并释放未用预扣，绝不永久跳过空转。
- **撤权全链路管控与全局单调锁序（防死锁）**：
  - 暂停、取消、撤权或修改跟踪条件/授权范围时：递增 `copilot_goal.version`，立即联动停止该目标未完成任务并将旧授权版本下的 `pending`/`deferred` 通知置 `suppressed`（恢复后旧版本任务与延后提醒绝不复活）；仅修改静默时段或通知偏好不作废在途研究。
  - 对目标触发任务的入队、领取、收费调用前、手工补充、手工重试、报告发布与通知送达全链路复查 Goal 有效授权；**禁止借手工重试把目标任务变成无目标普通研究**。
  - **严格全局锁序（单调无环）**：`owner_goal_lock(owner)` → `research_owner_lock(owner)` → `copilot_goal` → `proactive_event_log` → `background_task` → `research_run` → `research_plan` → `proactive_notification`。凡涉及 `goal_id` 的写入（含 `advance()` / `publish()` 核验目标状态），必须在锁 `background_task` **之前**先锁 `copilot_goal`（或按固定锁序），严禁先锁任务后反向等 Goal。

### 3. 后台独立数据刷新、确定性事件判断与跨日可见
- **有界独立数据刷新**：在后台独立受限执行单元（不阻塞 `Tasks.loop()` 主循环，**绝不持 Goal/任务 DB 锁发网络 I/O**）仅对「已订阅且 `active` 的标的」按来源合并刷新公告目录/正文与日线，复用源端单飞锁与超时；记录 `last_sync_at` / `covered_through` / `sync_error` / `next_sync_retry_at`。抓取失败显示「数据未更新」，绝不误记为「没有新事件」；无自选、无人开页同样运行。
- **确定性事件判定（零 LLM 轮询）**：
  - **行情收盘异动（明确首版口径）**：基于最新有效交易日收盘数据，固定口径（默认 `abs(pct_chg) >= 3.0%` 或 `volume_ratio >= 1.8`，最少有效样本 `>= 5` 日，排除停牌/零成交量日；阈值可配，不冒充盘中实时延迟）。
  - **公告披露与跨日可见**：首次开启建立基线，不将历史旧公告当新事件（原报告 `as_of` 到开启订阅之间已有变化时在界面明确提示可选补查）；保留重叠窗口与 `pending_visible_json` 跟踪同日 `date_only` 公告（当日 15:00 不可见、次日转为可见时不漏报），覆盖晚到披露、同 URL 更正与延迟完成的 PDF 解析。
  - **到期检查**：到期时先做低成本本地资料差异检查，无新证据仅推进 `next_run_at` 与检查水位，不创建收费研究，不刷 `no_change` 日志行。
  - **事件状态流转**：支持 `waiting_data` / `waiting_budget` 在条件恢复后原子接续（同一 `event_key` 最多派发一次研究），25 小时后重扫同一旧公告仍命中 `UNIQUE(owner_id, goal_id, event_key)` 零重复派发；并发两 worker 同时扫描最多登记/派发一次。

### 4. 增量研究时点推进、`hypothesis_updates` 不可变核验与可控主动提醒
- **增量研究时点与链式基线**：
  - 目标触发的增量研究必须显式设置覆盖触发事件且 `<= now(c)` 的新 `as_of`（绝不沿用旧父版 `as_of` 导致新公告被时间过滤掉）；保留 `origin_report_id` 作长期参照，每次以最近一次成功且适用的增量报告作直接 `parent_report_id`；按目标串行或合并在途事件，防止迟到旧任务覆写新基线。
  - 跨报告按原始来源、内容版本、物理页/段落/单元格与指标口径判定新增证据（新 `evidence_id` 不代表新资料），确保带回触发事件对应的真实证据；已遗忘/撤回的个人观点/记忆绝不重新注入。
- **`hypothesis_updates` 确定性核验与全链路贯通**：
  - 当目标配置了原假设、支持条件、反证条件与指标口径时，在 `research_graph.assemble()` 中基于新增证据与有效历史观点确定性产出 `hypothesis_updates`（每项含 `hypothesis`、`status: 'supported'|'weakened'|'uncertain'`、`evidence_ids`、`prior_view`、`new_evidence_summary`、`reason`、`next_checks`）：仅满足明确可比条件才判 `supported`/`weakened`，口径不可比/材料冲突/定性方向判断无判据一律保留 `uncertain`；无原假设时允许只跟踪事件。
  - **`publish()` 不可变重建与逐项核验**：将 `hypothesis_updates` 纳入 `publish()` 的权威重建与引用校验（校验 `evidence_ids` 全部来自不可变快照），同步贯通 `research_report.content`、05C 报告详情、05D `read_research_report` 章节回读与主动通知，禁止只在通知 JSON 中孤立存放无法回查的结论；兼容旧报告缺字段时留空。
- **可控主动提醒引擎（独立于用户主动研究回执）**：
  - 独立于 05D `research_callback`（目标任务 `conversation_id IS NULL`，绝不写入 `chat_entry` 回调卡，且 05C 顶栏通知条按 `source_channel` 过滤 `event`/`scheduler` 任务，杜绝静默期从旧界面绕过）。
  - 投递管线（在 `owner` 锁内原子裁决）：价值过滤（无变化/无新增重要证据抑制为 `suppressed`；有重要新证据但结论存疑可提醒并写明“原来怎么看、新证据是什么、判断为何变化、还缺什么”）→ 24h 连续窗口去重（按 `(owner_id, goal_id, event_fingerprint)` 跨午夜不重置，不同内容版本更正不被标题误吞）→ 静默时段判断（默认上海左闭右开 `[22:00, 08:00)`，`22:30` 延后至次日 `08:00`，`00:30` 延后至当日 `08:00`，`08:00` 可送达）→ 用户级上海自然日送达上限（默认 `3` 条，按实际 `delivered_at` 计数，已读/忽略仍占额，目标偏好只能在用户总额内收紧）。
  - **静默结束重查**：`release_deferred(now=...)` 在用户锁内重新校验 Goal 状态/授权版本、最新证据未被推翻、静默设置与当日剩余配额，不满足即置 `suppressed`。
  - **站内通知与产物接口（跨用户同构 404）**：
    - `GET /api/copilot/notifications?status=&limit=20`（默认返回已送达 `delivered` 内容及未读计数 `unread_count`，不含未到点 `deferred` 或 `suppressed`）
    - `POST /api/copilot/notifications/{id}/read`（设 `read_at`）
    - `POST /api/copilot/notifications/{id}/dismiss`（设 `dismissed_at`）
    - `POST /api/copilot/notifications/{id}/pause-goal`（暂停对应 Goal，受乐观锁/归属保护）
    - `GET /api/copilot/artifacts?limit=20`（聚合个人研究报告与带 `artifact_id` 的任务产物，复用既有权限）

### 5. 完整工作台前端集成（复用 05C/05D，桌面 + 390px 窄屏）
- **导航与信息架构**：保持顶栏 3 主入口（`投研搭子` | `个股深度研究` | `我的自选与持仓`）+ 顶栏「主动提醒铃铛（未读数）」+「个人中心（含 `Memory`、`Goals & Tasks`、`Artifacts & Reports` 子标签）」，URL Query 同步可刷新直达，始终保持 `ResearchPage` 挂载不断流；**05C 顶栏通知条过滤 `event`/`scheduler` 来源任务防静默泄露**。
- **报告页「持续跟踪」**：在 `copilot-research-report.tsx` 增加「持续跟踪」按钮与显式确认面板（预填标的、父报告、原假设/支持与反证条件、事件类型、频率、预算、通知范围与默认 `L3` 授权预览；仅用户确认后调 `POST /research/reports/{id}/watch`；同时展示报告中的 `hypothesis_updates` 与「原来怎么看 / 新证据 / 变化原因 / 待核实」）。
- **主聊增强**：
  - `copilot-api.ts` 扩展 `messages(id, { limit, before_seq })` 与 `cancelChat(runId)`；
  - `copilot-research.tsx` 接入「加载更早对话」`before_seq` 向上翻页（按 `seq` 合并，按 `turn_id` 组装跨页问答，回调按 `task_id` 去重，保留滚动位置与正在生成的轮次），以及生成中「停止生成」按钮（调用 `POST /api/copilot/chat/cancel/{run_id}`，仅停当前主聊，不取消后台研究）。
- **个人中心与主动通知视图**：
  - **主动提醒中心**：展示原观点、新证据、假设变化（支持/削弱/仍存疑）与待核实项；支持「展开报告（直达 05C 同一报告详情）」「查看旧版报告」「忽略」「暂停跟踪」。
  - **Memory 视图**：按 `profile/core/daily` 查看与搜索，支持新建、乐观锁编辑、候选合并预览（`/merge-preview`）、双版本确认、拒绝与遗忘（409 冲突可操作反馈）。
  - **Goals & Tasks 视图**：展示所有持续跟踪目标（含最新同步状态/“数据未更新”提示、授权等级、下次检查时间）与后台任务列表，支持暂停/恢复/取消/编辑跟踪条件及直达任务详情。
  - **Artifacts & Reports 视图**：统一展示个人研究报告与后台任务产物（可预览任务产物详情，报告直达 05C 同一报告详情）。

## 三、严禁边界与文档同步清单

- **严禁触碰**：
  - 严禁修改 `backend/copilot/migrations/001`–`009` 任何历史迁移文件；
  - 严禁读取或修改 `docs/ORCHESTRATOR.md`；
  - 严禁新增 npm 依赖或改动 `frontend/vite.config.ts` 全局默认端口 `15173`；
  - 严禁内部拉起子 Agent 替代独立审查。
- **必须同步的文件与文档**：
  - 核查既有迁移测试：仅更新硬编码迁移文件列表的测试（保留已动态枚举迁移的测试不机械修改）；
  - 更新 `docs/DATABASE.md`（记录 `010_proactive_notifications.sql` 表、字段与索引约束）并运行 `node scripts/sync-doc-toc.mjs`（确认不改动 `docs/ORCHESTRATOR.md`）；
  - 更新 `.planning/STATE.md`（严格 `<= 100` 行）：刷新 05D 已由 PR #32 合入 `main`，记录 06 当前状态与核心约束；
  - 更新 `.planning/phases/05-debate-and-memory/HANDOFF.md`：刷新 05D（PR #32）与 06 状态；
  - 写入 `.planning/phases/05-debate-and-memory/06-SUMMARY.md`（无 BOM UTF-8），必须包含：**修改文件表、空库 `001→010` 与增量 `009→010` 验证记录、实际运行命令/退出码/通过数/日志路径、DeerFlow/Meta Muse/Pi 原版源码差异自查表、Phase 5 真实总验收报表（分列真实数据/模型样本与受控模拟事件，分项记录主聊/研究/记忆调用次数与费用及估算依据、缓存未命中 Token、用户可见 TTFT P95 与样本量 `N`、跨段连续性通过数/分母、事件首次观察到送达耗时），以及诚实未测项与剩余边界**。

## 四、测试与 Phase 5 总验收命令（长输出重定向至 `logs/`）

1. **后端 TDD 与全量回归**（隔离 Redis DB 11）：
   - `backend/tests/test_copilot_p5_ticket06.py` 必测：
     - 空库 `001→010` 与增量 `009→010` 双迁移；
     - 完整主线（宁德时代现金流报告转 L3 跟踪 → 旧资料反复扫零研究零模型调用 → 23:10 新可见披露触发增量研究并推进 `as_of` 且静默期零打扰 → 次日 07:50 撤权/改条件使旧延后提醒失效、对照组 08:00 仅送达 1 条 → 主窗追问“为什么被削弱”优先回读报告假设更新不重启研究）；
     - 真实 PG `Tasks.claim()` 领取 L3 研究成功、L4 无授权拒绝、旧 `eod_brief` 正常、同一到期点单任务、永久失效任务自动终态释放预扣；
     - 独立源刷新失败标“数据未更新”、同日 `date_only` 跨日转可见、慢源不阻塞普通任务；
     - 双 worker 并发扫描与崩毁重放、`UNIQUE(owner_id, goal_id, event_key)` 25h 不重跑、真更正生成新事件；
     - 静默区间左闭右开 `[22:00, 08:00)`、当日已送达 2 条并被忽略后两目标抢最后 1 额仅送达 1 条、手工研究回执不占主动额度、撤权 vs 发布并发无死锁、跨用户 404。
   - 定向与全量后端测试：`python -m pytest -q backend/tests/test_copilot_p5_ticket06.py > logs/06-unit.log 2>&1` 及全量 `python -m pytest -q backend/tests > logs/06-full-pytest.log 2>&1`。
   - Lint 与文档检查：`ruff check backend/copilot backend/tests/test_copilot_p5_ticket06.py scripts/smoke_p5_06.py > logs/06-lint.log 2>&1`、`node scripts/sync-doc-toc.mjs > logs/06-docs.log 2>&1`。
2. **前端验证**（先 `npm ci` 到 worktree）：
   - 组件测试覆盖主聊 `before_seq` 翻页与停止生成、Memory 增改/候选双版本确认/拒绝/遗忘、Goals & Tasks 暂停/恢复/取消、报告「持续跟踪」显式授权、主动通知展开/忽略/暂停与静默过滤、两入口打开同一报告与 390px 窄屏；
   - `npm test -- --run > ../logs/06-fe-test.log 2>&1`、`npm run typecheck > ../logs/06-fe-typecheck.log 2>&1`、`npm run build > ../logs/06-fe-build.log 2>&1`。
3. **Phase 5 真实总验收冒烟**（`scripts/smoke_p5_06.py`，隔离 PG schema + Redis DB 13，加载主工作树 `.env.local` 不复制密钥，日志 `logs/06-smoke.log`）：
   - 真实 `300750.SZ` + 真实 DeepSeek 跑双入口研究、触发真实跨段 Handoff 续聊、开启持续跟踪并用受控模拟新披露事件跑通增量研究、假设三态更新与静默/送达全链路（明确区分真实样本与模拟事件），汇总输出全部 5 项观测指标与事件观察到送达耗时；关闭临时服务，保持工作树干净并提交到 `feat/p5-06-proactive-service-and-workbench-ui`。
