# 11-db-table-consolidation — 彻底压表（33→13 核心表）+ 一键直跑研究与单进程运行态（Wave 4C）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`（Wave 4C）
- **关联文档**：`docs/DATABASE.md`、`.planning/backlog/repo-wide-slimming-blueprint.md`、`.planning/backlog/ticket05c-research-launch-simplification.md`、`.planning/backlog/ticket05c-report-reader-simplification.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`10-light-watchlist-alerts`（Wave 4B）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`、`docs/DATABASE.md`（先读前 30 行目录再切片）
- `backend/copilot/migrations/012_wave4_schema_slimming.sql`（承接 4A+4B，补完 Section 3）
- `backend/copilot/research.py`、`backend/copilot/research_graph.py`、`backend/copilot/research_budget.py`、`backend/copilot/research_tools.py`
- `backend/copilot/tasks.py`、`backend/copilot/runs.py`、`backend/copilot/announcements.py`、`backend/copilot/watchlist.py`、`backend/copilot/chat_store.py`、`backend/copilot/api.py`

## 修改范围与负边界

- **工作树**：独立 Wave 4 工作树（分支 `refactor/p5.5-wave4-slimming`）
- **允许修改/新增的文件**：
  - 完稿 `backend/copilot/migrations/012_wave4_schema_slimming.sql`（**Section 3：合并研究/任务/公告冗余表，最终全库精准收敛为 13 张核心表**）
  - 修改 `backend/copilot/research.py`、`backend/copilot/research_graph.py`、`backend/copilot/research_budget.py`、`backend/copilot/research_tools.py`、`backend/copilot/tasks.py`、`backend/copilot/runs.py`、`backend/copilot/announcements.py`、`backend/copilot/watchlist.py`、`backend/copilot/chat_store.py`、`backend/copilot/api.py`、`backend/copilot/service.py`
  - 新增 `backend/tests/test_copilot_wave4c_schema.py`；同步精简/更新受压表影响的后端测试（`test_copilot_wave3b_research_graph.py`、`test_copilot_wave3c_budget_tasks.py`、`test_copilot_p5_ticket05a.py`、`test_copilot_p5_ticket05b.py`、`test_copilot_p5_ticket05d.py`、`test_copilot_p5_ticket01r.py`、`test_copilot_p4_wave1.py`、`test_copilot_p4_wave2.py`）
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`（留待 Wave 4D）
  - 严禁修改 `backend/copilot/embeddings.py`、`backend/copilot/reranker.py`、`backend/copilot/announcement_chunks.py`
  - 严禁破坏 Wave 3 已验收的 3 节点真 LLM 研究图逻辑（`gather → reflect → report`、`markdown_report`、`retrieved_at` 网页证据）与主聊 `async` 2 节点真流式能力
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **完稿迁移 `012_wave4_schema_slimming.sql`（Section 3：彻底压表至 13 张核心表）**：
   - **保留的 13 张唯一核心表**（从历史峰值 35 张表净砍 **22 张**）：
     1. `symbol_catalog`
     2. `watchlist_item`（含轻关注要点与提醒开关）
     3. `market_bar_cache`
     4. `market_bar_sync`
     5. `financial_metric_snapshot`
     6. `announcement_directory`
     7. `announcement_document`
     8. `announcement_chunk`（移除 `parent_id` 外键，删除 `announcement_parent`）
     9. `chat_entry`
     10. `memory_document`（2+1 备忘录 + Episode 向量）
     11. `kv_cache`（Dreaming 水位/草稿 + 轻缓存）
     12. `background_task`（精简为单一极简异步任务表：吸收 `research_plan` / `research_run` / `research_run_step` / `task_event` 核心字段，含 `symbol`、`depth`、`spec_json`、`steps_json`、`published_report_id`、`parent_report_id`、`origin_report_id`、`as_of`、`error_code`、`error_message`、`progress_text` 等）
     13. `research_report`（精简为单一极简研报表：吸收 `research_report_section` / `research_evidence_snapshot` 核心字段，含 `task_id`、`symbol`、`parent_report_id`、`origin_report_id`、`as_of`、`summary`、`markdown_report`、`report_json`、`evidence_refs_json`、`status`、`created_at`）
     14. `proactive_notification`（极简轻提醒；注：若将 `market_bar_sync` 保留共 14 张，或将 `market_bar_sync` 迁入 `kv_cache` 精准 13 张——优先**不动 `market.py` 保留 `market_bar_sync`（共 14 张）或直接迁入 `kv_cache`（13 张）**，以零破坏 `market.py` 为先，严禁超过 14 张！）
   - **Section 3 一次性删除以下 14 张退役旧表**（含 `CASCADE`）：
     - `announcement_parent`
     - `operation_receipt`
     - `research_receipt`
     - `research_budget_ledger`
     - `research_report_section`
     - `research_evidence_snapshot`
     - `research_run_step`
     - `research_run`
     - `research_plan_version`
     - `research_plan`
     - `task_callback_receipt`
     - `task_callback_outbox`
     - `task_event`
     - `chat_run_lease`
   - 迁移必须同时通过 **空库从 001→012 全量初始化** 与 **已有 011 数据增量升级到 012** 两种验证。

2. **研究与任务存储层收口（`research.py` + `research_graph.py` + `research_budget.py` + `tasks.py`）**：
   - **`background_task` 单表承载研究任务**：
     - 彻底移除草稿计划版本锁（`research_plan` / `research_plan_version` / `research_receipt`）与两段式强制创建；
     - `research.start(...)` 一步直跑：校验标的与上海自然日任务上限（`COPILOT_RESEARCH_DAILY_MAX_TASKS`，默认 20）→ 同标的未取消普通在途任务直接复用（`force_refresh=True` 或传 `parent_report_id` 时跳过复用）→ 写入 1 行 `background_task`（含 `spec_json`、`symbol`、`depth`、`as_of`、`parent_report_id`）并立即提交进程内并发池执行！
     - 执行过程步骤摘要记入 `background_task.steps_json` 与 `progress_text`，不再写 `research_run` / `research_run_step` / `task_event`；
     - 保持 3 节点真 LLM 研究图（`gather → reflect → report`）的逻辑、证据真实性校验（`evidence_id` 完整性、`retrieved_at` 支持）和离线降级完整不变，产出直接原子写入 1 行 `research_report`（`summary`、`markdown_report`、`report_json`、`evidence_refs_json`）并回填 `background_task.published_report_id`。
   - **砍掉 `task_callback_outbox` / `task_callback_receipt`**：任务完成后如需写回主对话卡片，直接调用 `chat_store.append(...)`（单进程内存直写 + 进程内幂等检查），不再维护跨表 Outbox 重试队列。
   - **新增 AI 对比上一版能力（服务 4D 方案 B 研报）**：
     - `research.compare_with_previous(report_id, owner)`：查找同一标的的上一份报告（优先 `parent_report_id`，否则同标的前一份已发布报告），调用轻量 LLM（无 Key 时返回确定性关键字段/指标摘要对比）生成简洁中文差异总结（核心判断变化 + 关键数字变化 + 新增来源），供 `POST /api/copilot/research/reports/{id}/compare` 返回。

3. **去掉 `chat_run_lease` 与伪多租户改写（`runs.py` + `announcements.py` + `watchlist.py` + `chat_store.py`）**：
   - `runs.py`：移除 `chat_run_lease` 全部 SQL，改用进程内活跃运行注册表（`threading.Lock` + 内存 dict 管理单会话并发互斥与取消信号）；重启恢复直接检查 `chat_entry` 中未闭合的 `user_message` 补写 `turn_failed`；彻底移除 `~owner~<hash>:` 会话名改写（直接用原始 `conversation_id`）。
   - `announcements.py` & `watchlist.py`：移除残留 `announcement_parent` 与 `operation_receipt` 引用（单人本地写入直接基于唯一键 `ON CONFLICT` 实现自然幂等）。
   - `chat_store.py`：`recent_research(...)` 改为直接查精简后的 `background_task`（不再 join `research_run` / `research_receipt`）。

4. **`api.py` 端点收口**：
   - 新增一键直跑 `POST /api/copilot/research/start`（参数：`symbol`, `objective`, `questions?`, `depth="quick"|"deep"`, `scope?`, `parent_report_id?`, `force_refresh?`）直接返回 `202` + `{task_id, status, reused, ...}`；
   - 新增 `POST /api/copilot/research/reports/{id}/compare`；
   - 保留 `GET /research/tasks`、`GET /research/tasks/{id}`、`POST /research/tasks/{id}/cancel`、`POST /research/tasks/{id}/retry`、`GET /research/reports`、`GET /research/reports/{id}`、`GET /research/reports/{id}/documents/{document_id}`；
   - 移除废弃端点：`GET/POST/PATCH /research/plans*`、`GET /tasks/{tid}/callbacks`、`POST /tasks/{tid}/callbacks/redrive`。

5. **测试与交付总结**：
   - 新增 `backend/tests/test_copilot_wave4c_schema.py`：实测真实 PG16 空库 001→012 迁移后 `information_schema.tables` 仅剩 13–14 张核心表、22 张旧表 100% 不存在；测试一键直跑 `/research/start`、同标的复用、取消/重试、3 节点发布单表 `research_report`、AI 对比上一版 `/compare`、单进程 `runs.py` 并发锁与启动恢复、无 `~owner~` 改写。
   - 同步更新受旧表删除影响的后端定向测试。
   - 写入 `.planning/phases/05.5-repo-slimming/11-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零被删旧表残留核查：`Select-String -Path backend/copilot/*.py -Pattern "announcement_parent|operation_receipt|research_receipt|research_budget_ledger|research_report_section|research_evidence_snapshot|research_run_step|research_run\b|research_plan_version|research_plan\b|task_callback_outbox|task_callback_receipt|task_event|chat_run_lease"`（零匹配）
2. 语法与 Lint：
   - `python -m py_compile backend/copilot/research.py backend/copilot/research_graph.py backend/copilot/research_budget.py backend/copilot/research_tools.py backend/copilot/tasks.py backend/copilot/runs.py backend/copilot/announcements.py backend/copilot/watchlist.py backend/copilot/chat_store.py backend/copilot/api.py backend/tests/test_copilot_wave4c_schema.py`
   - `ruff check backend/copilot/research.py backend/copilot/research_graph.py backend/copilot/research_budget.py backend/copilot/research_tools.py backend/copilot/tasks.py backend/copilot/runs.py backend/copilot/announcements.py backend/copilot/watchlist.py backend/copilot/chat_store.py backend/copilot/api.py backend/tests/test_copilot_wave4c_schema.py`
3. 秒级定向单测（严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_wave4c_schema.py backend/tests/test_copilot_wave3b_research_graph.py backend/tests/test_copilot_wave3c_budget_tasks.py backend/tests/test_copilot_wave3a_chat.py > logs/w4c-unit.log 2>&1`

## Acceptance criteria

- [ ] `012_wave4_schema_slimming.sql` 完稿并验证空库 001→012 迁移后全库表数 `<= 14` 张，22 张退役旧表零残留。
- [ ] 一键直跑 `POST /api/copilot/research/start` 与 AI 对比上一版 `POST /api/copilot/research/reports/{id}/compare` 跑通，3 节点真 LLM 研究图逻辑与证据约束完整保留。
- [ ] `runs.py` 彻底移除 `chat_run_lease` DB 表与 `~owner~<hash>:` 改写，全部 `operation_receipt` 与 `announcement_parent` 残留清零。
