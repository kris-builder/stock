# 08-simple-budget-and-inprocess-tasks — 极简研究预算、在途去重与单进程异步任务收尾（Wave 3C）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`（Wave 3C）
- **关联文档**：`docs/ARCHITECTURE.md`、`.planning/backlog/ticket05c-background-task-simplification.md`、`.planning/backlog/ticket05d-main-chat-research-simplification.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`07-deep-research-3node-llm-loop`（Wave 3B）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`
- `backend/copilot/research_budget.py`、`backend/copilot/research.py`（仅读 `candidate`、`start`、`enqueue`、`read`）
- `backend/copilot/tasks.py`、`backend/copilot/runs.py`、`backend/copilot/proactive.py`（只读核对 `guard`/`incremental`/`tick` 契约）

## 修改范围与负边界

- **分支/工作树**：同 Wave 3 工作树（热复用 3A/3B 开发线程）
- **允许修改/新增的文件**：
  - 修改 `backend/copilot/research_budget.py`、`backend/copilot/research.py`、`backend/copilot/tasks.py`、`backend/copilot/runs.py`、`backend/copilot/research_graph.py`（如需对接极简预算/取消）
  - 新增 `backend/tests/test_copilot_wave3c_budget_tasks.py`；同步调整 `backend/tests/test_copilot_p5_ticket05a.py` / `test_copilot_p5_ticket05d.py` / `test_copilot_p5_ticket04.py` / `test_copilot_p5_ticket01r.py` 中直接断言 5 维字节美元账本或默关草稿确认的旧用例
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`、`backend/copilot/migrations/*.sql`（旧表留待 Wave 4 一次性删表，不改表结构）
  - 严禁修改 `backend/copilot/embeddings.py`、`backend/copilot/reranker.py`、`backend/copilot/announcement_chunks.py`
  - 严禁破坏 `proactive.py` / `goals.py` / `notifications.py` 的现有接口与行为（`test_copilot_p5_ticket06.py` 需保持兼容）
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **极简研究预算（`backend/copilot/research_budget.py`）**：
   - 彻底删除 5 维计费网关账本与字节估美元逻辑（删除 `PRICING = "research-v1-byte-bound"`、`FIELDS` 5 维预算预扣/结算 `reserve()`/`settle()` 对 `research_budget_ledger` 的逐次写表与字节÷100万估算美元）。
   - 简化 `ResearchAutonomyPolicy`：
     - `enabled` 默认改为 **`True`**（环境变量 `COPILOT_RESEARCH_AUTO_ENABLED`，默认 `"true"`），主聊调用 `start_stock_research` 一键直跑，不再默认卡在 `needs_confirmation` 草稿确认；
     - `max_depth` 默认 `"deep"`（允许 `quick` 与 `deep`）；
     - `daily_max_tasks` 改为可配置单计数上限（`COPILOT_RESEARCH_DAILY_MAX_TASKS`，默认 `20`），`check_daily()` 仅统计当日（上海时区）`stock_research` 任务数是否超限。
   - `limits(depth, changes, previous=None)` 精简为单次研究 2 项真实上限：`max_steps`（默认 `quick=3`、`deep=6`）+ `max_duration_seconds`（对接 `deadline.py` / `COPILOT_RESEARCH_TIMEOUT_SECONDS`，默认 `quick=180`、`deep=420`）；为兼容旧客户端传入其他键，忽略或做温和兼容而不强行计美元。
   - `balance(c, r)` 返回轻量兼容视图（`used`: `steps` 已执行步数；`remaining`: `steps`、`duration_seconds`），不再查 `research_budget_ledger`。
   - `call(t, fn)` 直接使用 `deadline.py` 超时控制 + 本地取消检查执行，不再每次数据源调用都写 `research_budget_ledger`。

2. **极简复用与一键直跑（`backend/copilot/research.py`）**：
   - `candidate(c, p)` 彻底删除“6 个规格字段全相等 + 查 4 张表新鲜度”的脆复用逻辑，改为极简明确规则：**同用户同标的若已有 `pending`/`running` 且未取消的非监控研究任务，直接复用并返回该 `task_id`**（除非 `force_refresh=True` 或显式 `parent_report_id` 续研分支）。
   - `start()` 不再因包含 `public_web_search`（Tavily/博查）或默认关闭策略而把主聊研究挡回 `needs_confirmation`（仅在显式配置 `COPILOT_RESEARCH_AUTO_ENABLED=false` 时才退回草稿确认）。
   - 清理 `write()` / `change()` 中往 `research_budget_ledger` 写入无意义 `plan` 零行记录的冗余 SQL。

3. **单进程轻量化运行与取消（`backend/copilot/runs.py` & `backend/copilot/tasks.py`）**：
   - **`runs.py`（主聊单进程取消与并发锁）**：
     - 去掉每轮主聊必起的 `monitor` 后台线程（原每 1 秒轮询一次 PG `UPDATE chat_run_lease` 心跳），改用进程内 `LocalLockManager` + 轻量 `Control`（含 `threading.Event` / `asyncio.Event` 取消信号与单轮 deadline 到期校验）；
     - 保留最小 `chat_run_lease` 写入/结束记录与启动 `recover()`，确保 `/chat/cancel/{run_id}`、重复 `request_id` 防重与重启恢复完全工作，零额外每秒 DB 心跳噪音。
   - **`tasks.py`（单进程后台异步任务）**：
     - 去掉每个研究任务单独起一条 `heartbeat` 后台线程的冗余开销（原每 20s 轮询更新 DB 租约），改为进程内有限并发槽（默认 `COPILOT_TASK_MAX_WORKERS=2`，可配）+ 进程内取消标记集合（`cancel` 时立即置位本地信号 + 更新 DB `cancel_requested_at`）+ `deadline.py` 总预算超时兜底；
     - 在 `execute()` 期间无需频繁租约心跳即可完成 `stock_research`、`eod_brief` 与 `proactive.tick()` 调度，保持 `tasks.advance` / `tasks.read` / `tasks.cancel_goal` 等接口对 `proactive.py` 完全兼容。

4. **测试覆盖与交付总结**：
   - 新增 `backend/tests/test_copilot_wave3c_budget_tasks.py`（全离线/轻量单测，秒级执行）：
     - 验证 `ResearchAutonomyPolicy` 默认 `enabled=True`、每日任务数上限拦截 `DAILY_BUDGET_EXHAUSTED`、不再计算字节美元或写 `research_budget_ledger`；
     - 验证同标的在途任务直接复用、`force_refresh=True` 新开任务；
     - 验证 `RunRegistry` 启动会话不再派生每秒 `monitor` 心跳线程且 `cancel()` 立即触发进程内取消事件；
     - 验证 `Tasks` 并发上限与本地取消信号生效。
   - 同步清理 `backend/tests/test_copilot_p5_ticket05d.py` 等旧测试中对 5 维美元账本或默关自动委派的过时断言。
   - 写入 `.planning/phases/05.5-repo-slimming/08-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零旧字节美元计费与每秒心跳残留核查：`rg "research-v1-byte-bound|cost_usd" backend/copilot/research_budget.py backend/copilot/research.py`（零匹配）
2. 语法与 Lint：
   - `python -m py_compile backend/copilot/research_budget.py backend/copilot/research.py backend/copilot/tasks.py backend/copilot/runs.py backend/tests/test_copilot_wave3c_budget_tasks.py`
   - `ruff check backend/copilot/research_budget.py backend/copilot/research.py backend/copilot/tasks.py backend/copilot/runs.py backend/tests/test_copilot_wave3c_budget_tasks.py`
3. 秒级定向单测（严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_wave3c_budget_tasks.py backend/tests/test_copilot_wave3a_chat.py backend/tests/test_copilot_wave3b_research_graph.py > logs/w3c-unit.log 2>&1`
4. 文档门禁：`node scripts/sync-doc-toc.mjs --check > logs/w3c-docs.log 2>&1`

## Acceptance criteria

- [ ] `research_budget.py` 砍掉 5 维账本与字节估美元，仅保留每日任务数上限 + 单次步数/时长上限，默认开启主聊一键直跑。
- [ ] `research.py` 复用简化为「同标的在途任务直接复用」，无多表新鲜度比对与默认草稿卡拦截。
- [ ] `runs.py` 与 `tasks.py` 取消每任务/每回合后台 DB 心跳线程，改进程内取消信号与并发槽，且 `proactive.py`/`goals.py` 兼容接口不破坏。
