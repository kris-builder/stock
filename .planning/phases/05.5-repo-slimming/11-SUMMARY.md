# 11-db-table-consolidation — 彻底压表（35→14 核心表）+ 一键直跑研究与单进程运行态（Wave 4C）交付总结

## 变更概览

1. **完稿前向迁移 Section 3**（`backend/copilot/migrations/012_wave4_schema_slimming.sql`）：
   - 全库从历史峰值 **35 张业务表**累计净砍 **22 张**（4A 砍 3 张 + 4B 砍 5 张 + 4C 砍 14 张），精准收敛为 **14 张唯一核心表**（另加迁移元数据表 `copilot_schema_migration`）：
     `announcement_chunk`、`announcement_directory`、`announcement_document`、`background_task`、`chat_entry`、`financial_metric_snapshot`、`kv_cache`、`market_bar_cache`、`market_bar_sync`、`memory_document`、`proactive_notification`、`research_report`、`symbol_catalog`、`watchlist_item`。
   - Section 3 一次性清理外键/列依赖并删除 14 张退役旧表（均按 `current_schema()`）：
     `announcement_parent`、`operation_receipt`、`research_receipt`、`research_budget_ledger`、`research_report_section`、`research_evidence_snapshot`、`research_run_step`、`research_run`、`research_plan_version`、`research_plan`、`task_callback_receipt`、`task_callback_outbox`、`task_event`、`chat_run_lease`。
   - 单表化承载：`background_task` 吸收 `symbol`、`depth`、`as_of`、`spec_json`、`steps_json`、`evidence_json`、`supplements_json`、`supplement_version`、`parent_report_id`、`origin_report_id`、`published_report_id`、`retry_of_task_id`、`budget_id`、`total_deadline_at`、`stop_reason`、`progress_text`、`notification_id`；`research_report` 吸收 `origin_report_id`、`status`、`summary`、`markdown_report`、`report_json`、`evidence_refs_json` 并保留不可变触发器；支持全新 `001→012` 与存量 `011→012` 无损升级。
2. **研究与任务存储层收口 + AI 对比上一版**（`backend/copilot/research.py`、`research_graph.py`、`research_budget.py`、`tasks.py`、`api.py`）：
   - 彻底移除两段式 `research_plan*` 草稿锁与 `task_callback_outbox` / `task_callback_receipt` 队列；新增一键直跑 `POST /api/copilot/research/start`（返回 `202` + `{task_id, status, symbol, depth, as_of, reused}`），同标的未取消普通在途任务直接复用（`force_refresh=True` 或传 `parent_report_id` 跳过复用）。
   - 完整保留 3 节点真 LLM 研究图（`gather → reflect → report`）与证据真实性/时点可见性校验，步骤与证据写入 `background_task.steps_json` / `evidence_json`，产出原子发布至单表 `research_report`，研究完成回调直写 `chat_entry`（进程内幂等）。
   - 新增 `Research.compare_with_previous(owner, report_id)` 与 `POST /api/copilot/research/reports/{id}/compare`：优先对比 `parent_report_id`（否则同标的前一份已发布报告），支持 LLM 差异总结与无 Key 确定性摘要降级。
   - 移除废弃端点：`GET/POST/PATCH /research/plans*`、`GET /tasks/{tid}/callbacks`、`POST /tasks/{tid}/callbacks/redrive`。
3. **移除 `chat_run_lease` 与 `~owner~` 改写、清零 `operation_receipt` / `announcement_parent`**（`backend/copilot/runs.py`、`announcements.py`、`watchlist.py`、`chat_store.py`、`memory_store.py`）：
   - `runs.py` 改用进程内 `RunRegistry`（`threading.Lock` + 活跃字典）管理单会话并发互斥与即时取消，重启恢复直接扫描 `chat_entry` 未闭合 `user_message` 补写 `turn_failed (RUN_RECOVERED)`；`conversation_for()` 原样返回 `conversation_id`，彻底移除 `~owner~<hash>:` 改写。
   - `watchlist.py`、`announcements.py`、`research.py` 幂等回执统一复用 `kv_cache`，`announcements.py` 移除 `announcement_parent` 读写，`chat_store.recent_research()` 直接查询 `background_task`。
4. **联合收口 Wave 4B 审查 3 条 P1**（`backend/copilot/proactive.py`、`notifications.py`、`research_graph.py`）：
   - **P1-1（并发点击提醒卡去重）**：`trigger_deep_research()` 在 `research_owner_lock` + `proactive_notification ... FOR UPDATE` 事务内校验 `report_id` / `payload_json.task_id` 并原子创建/复用任务，并发点击绝不重复派发。
   - **P1-2（首次关注观察基线）**：`Proactive.check_symbol(..., baseline_on_first_scan=True)` 首次扫描（`last_checked_at IS NULL` 且 `observed_json` 为空）仅采集存量公告与最新日线基线而不刷屏，后续仅增量变化触发提醒（保留 `baseline_on_first_scan=False` 供显式触发测试）。
   - **P1-3（原子绑定消灭 `report_id` 回填竞态）**：提交后台任务前在同一事务内写入 `background_task.notification_id` 与 `proactive_notification.payload_json['task_id']` 后再 `tasks.wake()`，`research_graph.publish()` 同时按 `id = notification_id OR payload_json->>'task_id' = task_id` 原子回填 `report_id`。

## 验证结果

- **零 14 张退役旧表残留核查**（`Select-String -Path backend/copilot/*.py`）：**0 matches**
- **最终 PG16 空库 `001→012` 实测表数**：**14 张核心表**（+ `copilot_schema_migration` 共 15 张，22 张退役旧表 0 残留）
- **语法与静态检查**：
  - `python -m py_compile`（全部 13 个核心后端模块 + `test_copilot_wave4c_schema.py`）：**exit 0**
  - `ruff check`（全部 13 个核心后端模块 + Wave 3/4 与 05a/05d 测试）：**All checks passed! (exit 0)**
- **PG16 定向测试批次**（`TEST_DATABASE_URL` & `DATABASE_URL = postgresql://copilot:copilot@127.0.0.1:5432/copilot`）：
  - `logs/w4c-unit.log`（`wave4c_schema`、`wave4b_alerts`、`wave4a_memory`、`wave3a_chat`、`wave3b_research_graph`、`wave3c_budget_tasks`）：**58 passed in 19.38s**
  - Legacy P5 批次（`p5_ticket01r`、`p5_ticket02`、`p5_ticket05a`、`p5_ticket05b`、`p5_ticket05d`）：**124 passed**（首次跑 122 passed + 修复 2 处 `tasks.terminal` mock 签名后复测 `2 passed in 3.91s`）
  - Legacy P5 ticket04 + Wave 2B（`p5_ticket04`、`wave2b_storage`）：**14 passed + 9 passed**
  - Legacy P4 批次（`p4_wave1`、`p4_wave2`、`p4_wave3`）：**40 passed**（首次跑 39 passed + 修复 `p4_wave3` 截断测试 `top_k=15` 后复测 `1 passed in 3.30s`）

## 严格负边界确认

- 未触碰 `frontend/`（留待 Wave 4D）。
- 未修改通用 RAG 保留文件（`embeddings.py`、`reranker.py`、`announcement_chunks.py`）。
- 未运行全量 `pytest` 套件；全部高输出日志已重定向至 `logs/`。
