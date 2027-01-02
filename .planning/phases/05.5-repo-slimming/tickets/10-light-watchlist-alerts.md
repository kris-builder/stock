# 10-light-watchlist-alerts — 极简关注清单 + LLM 2 句快评轻提醒（Wave 4B）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`（Wave 4B）
- **关联文档**：`.planning/backlog/ticket06-proactive-and-personal-simplification.md`、`.planning/backlog/ticket04-auth-simplification.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`09-memory-dreaming-v2-episode`（Wave 4A）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`、`.planning/backlog/ticket06-proactive-and-personal-simplification.md`
- `backend/copilot/watchlist.py`、`backend/copilot/proactive.py`、`backend/copilot/notifications.py`、`backend/copilot/goals.py`
- `backend/copilot/api.py`（watchlist/goals/notifications 端点）、`backend/copilot/service.py`、`backend/copilot/tasks.py`、`backend/copilot/chat_store.py`
- `backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`、`backend/copilot/migrations/010_proactive_notifications.sql`、`backend/copilot/migrations/012_wave4_schema_slimming.sql`

## 修改范围与负边界

- **工作树**：独立 Wave 4 工作树（分支 `refactor/p5.5-wave4-slimming`）
- **允许修改/新增/删除的文件**：
  - 追加 `backend/copilot/migrations/012_wave4_schema_slimming.sql`（**Section 2: Watchlist 关注扩展 + `proactive_notification` 瘦身 + 删除 `copilot_goal`/`owner_goal_seq`/`goal_revision`/`conversation_goal_cursor`/`proactive_event_log`**）
  - 修改 `backend/copilot/watchlist.py`、`backend/copilot/proactive.py`、`backend/copilot/notifications.py`、`backend/copilot/api.py`、`backend/copilot/service.py`、`backend/copilot/tasks.py`、`backend/copilot/chat_store.py`、`backend/copilot/research.py`（仅移除 `proactive_event_log`/`watch_version` 耦合）、`backend/copilot/research_graph.py`（仅移除 `notifications.changes`/`notifications.complete` 旧假设规则耦合）、`backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`、`backend/copilot/agent.py`（仅更新工具提示，去除旧 goal 工具）
  - 删除 `backend/copilot/goals.py`（全部目标多表与 L1–L4 授权退役，由极简 `watchlist_item` 关注清单替代）
  - 新增 `backend/tests/test_copilot_wave4b_alerts.py`；同步替换/精简 `backend/tests/test_copilot_p5_ticket04.py`、`backend/tests/test_copilot_p5_ticket06.py`、`backend/tests/test_copilot_tool_registry.py`
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`（留待 Wave 4D）
  - 严禁修改 `backend/copilot/memory_store.py`（已在 Wave 4A 验收）
  - 严禁提前删除 `research_plan*`/`research_run*`/`background_task`/`chat_run_lease` 等表（留待 Wave 4C 统一收口）
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **迁移 `012_wave4_schema_slimming.sql` 追加 Section 2（极简关注与轻提醒 Schema）**：
   - 扩展 `watchlist_item` 承载极简关注清单（单人自选 + 关注合一）：
     - 新增列：`watch_focus TEXT NOT NULL DEFAULT ''`（一句话自然语言关注要点）、`alert_enabled BOOLEAN NOT NULL DEFAULT FALSE`、`quiet_start TEXT NOT NULL DEFAULT '22:00'`、`quiet_end TEXT NOT NULL DEFAULT '08:00'`、`daily_limit INTEGER NOT NULL DEFAULT 3`、`anomaly_pct_threshold NUMERIC(10,4) NOT NULL DEFAULT 3.0`、`volume_ratio_threshold NUMERIC(10,4) NOT NULL DEFAULT 1.8`、`observed_json JSONB NOT NULL DEFAULT '{}'::jsonb`、`last_checked_at TIMESTAMPTZ`、`updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`。
   - 瘦身重建 `proactive_notification`（先删旧外键/重表后建精简表，保留核心提醒信息）：
     - 列：`id UUID PRIMARY KEY DEFAULT copilot_uuidv7()`、`symbol TEXT NOT NULL`、`event_type TEXT NOT NULL`（`announcement` / `price_anomaly`）、`event_fingerprint TEXT NOT NULL`、`title TEXT NOT NULL`、`summary TEXT NOT NULL`（LLM 2 句人话快评）、`source_url TEXT NOT NULL DEFAULT ''`、`source_title TEXT NOT NULL DEFAULT ''`、`report_id UUID`、`status TEXT NOT NULL DEFAULT 'delivered' CHECK (status IN ('delivered', 'deferred', 'suppressed'))`、`deliver_after TIMESTAMPTZ`、`delivered_at TIMESTAMPTZ`、`read_at TIMESTAMPTZ`、`dismissed_at TIMESTAMPTZ`、`payload_json JSONB NOT NULL DEFAULT '{}'::jsonb`、`created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`。
   - 删除 5 张重型目标与事件队列表：
     - `DROP TABLE IF EXISTS proactive_event_log CASCADE;`
     - `DROP TABLE IF EXISTS conversation_goal_cursor CASCADE;`
     - `DROP TABLE IF EXISTS goal_revision CASCADE;`
     - `DROP TABLE IF EXISTS owner_goal_seq CASCADE;`
     - `DROP TABLE IF EXISTS copilot_goal CASCADE;`（先清 `background_task.goal_id` / `event_log_id` 外键依赖）。

2. **极简关注清单（`backend/copilot/watchlist.py`）**：
   - `list()` 返回自选列表并附带 `watch_focus`、`alert_enabled`、`quiet_start`、`quiet_end`、`daily_limit`、`anomaly_pct_threshold`、`volume_ratio_threshold`、`last_checked_at`；
   - 新增 `update_watch(symbol, data)`：一键更新一句话 `watch_focus`、`alert_enabled` 及可选阈值/静默时段（若标的不在自选则自动校验目录并加入自选），**零 L1–L4 授权等级、零改条件重置授权、零版本冲突锁**。

3. **轻检查 + LLM 2 句快评轻提醒（`backend/copilot/proactive.py` + `notifications.py`）**：
   - 彻底删除 `goals.py`、8 级锁序、`guard()`、`watch_version`、L1–L4 `allowed()` 与 4 指标规则引擎 `notifications.changes()`；
   - `Proactive` 轻定时检查逻辑（`poll()` / `check_symbol(symbol)`）：
     - 扫描所有 `alert_enabled = TRUE` 的 `watchlist_item`；
     - 轻量检查该标的新公告（`announcement_directory` 增量，同步拉取最新公告目录）与最新交易日收盘异动（`market_bar_cache` 涨跌幅 `>= anomaly_pct_threshold` 或量比 `>= volume_ratio_threshold`，由确定性 `Decimal` 计算）；
     - 比对 `observed_json` + 24 小时 `event_fingerprint` 去重，仅对真正的新动态生成提醒；
     - **LLM 2 句快评**：调用轻量 `alert_llm`（默认复用 `_DeepSeekChatClient`，未配置或失败时自动回退简洁确定性 2 句中文事实摘要），输入标的代码、`watch_focus` 与新公告/行情事实，产出 2 句人话快评并附真实 `source_url` 与 `source_title`；
     - **静默时段与日上限**：使用上海时间检查 `quiet_start`–`quiet_end`（命中则标 `deferred` 待静默结束后由 `release()` 投递）与全局/单标的 `daily_limit`（默认 3，可配 `COPILOT_NOTIFICATION_DAILY_LIMIT`）；
     - **默认不自动派重型研究**：轻提醒只落卡片；提供 `trigger_deep_research(notification_id)`（对应 `POST /api/copilot/notifications/{id}/deep-research`）在用户点击卡片“一键展开深研”时调用 `service.research` 发起 1 次个股深度研究并回填 `report_id` / 返回 `task_id`。

4. **清理主聊与后台任务中的旧 Goal 耦合**：
   - `chat_store.py`：移除 `goals.cursor` / `goals.lock` / `[目标实时变更通知]`；新篇章快照仅带精简 `profile` + `core` + 开启关注清单简表（`symbol` + `watch_focus`）。
   - `tasks.py`、`research.py`、`research_graph.py`：移除 `proactive.guard`、`copilot_goal`、`proactive_event_log`、`notifications.changes`、`notifications.complete`、`hypothesis_updates` 硬编码规则链路；保留 `eod_brief` 与 `stock_research` 后台任务正常执行。
   - `tool_registry.py` & `mcp_server.py`：删除 `goal_list`、`goal_create`、`goal_update`、`task_dispatch` 4 个旧重目标工具，新增 1 个轻工具 `update_watchlist_alert(symbol, watch_focus=None, alert_enabled=None)`（总工具 21→18），并同步更新 `agent.py` `SYSTEM_PROMPT`。
   - `api.py`：
     - 新增 `PATCH /watchlist/{symbol}`（更新关注要点与提醒开关）与 `POST /watchlist/check`（手动立即触发一次轻检查，便于测试与冒烟）；
     - 精简 `GET /notifications`（返回 `items` 与 `unread_count`）、`POST /notifications/{nid}/read`、`POST /notifications/{nid}/dismiss`、`POST /notifications/{nid}/deep-research`；
     - 移除废弃 `/goals*` 与 `/research/reports/{id}/watch` 端点（或让 `/research/reports/{id}/watch` 极简转发到 `watchlist.update_watch` 开启轻关注）。

5. **测试与交付总结**：
   - 新增 `backend/tests/test_copilot_wave4b_alerts.py`（离线 mock LLM + 真实 PG）：验证关注清单开关与关注要点更新、公告/收盘异动确定性检测 + LLM 2 句快评生成（含无 Key 降级）、24h 去重、静默时段延迟投递与释放、日上限保护、已读/忽略、“一键展开深研”触发后台研究任务、以及 5 张旧目标/事件表已彻底删除。
   - 精简/更新 `test_copilot_p5_ticket04.py`、`test_copilot_p5_ticket06.py`、`test_copilot_tool_registry.py`。
   - 写入 `.planning/phases/05.5-repo-slimming/10-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零旧目标/8级锁/4指标规则残留核查：`Select-String -Path backend/copilot/*.py -Pattern "copilot_goal|proactive_event_log|owner_goal_seq|goal_revision|conversation_goal_cursor|watch_version|hypothesis_updates|operating_cashflow"`（零匹配）
2. 语法与 Lint：
   - `python -m py_compile backend/copilot/watchlist.py backend/copilot/proactive.py backend/copilot/notifications.py backend/copilot/api.py backend/copilot/service.py backend/copilot/tasks.py backend/copilot/chat_store.py backend/copilot/research.py backend/copilot/research_graph.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/tests/test_copilot_wave4b_alerts.py`
   - `ruff check backend/copilot/watchlist.py backend/copilot/proactive.py backend/copilot/notifications.py backend/copilot/api.py backend/copilot/service.py backend/copilot/tasks.py backend/copilot/chat_store.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/tests/test_copilot_wave4b_alerts.py backend/tests/test_copilot_tool_registry.py`
3. 秒级定向单测（严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_wave4b_alerts.py backend/tests/test_copilot_tool_registry.py backend/tests/test_copilot_p5_ticket04.py backend/tests/test_copilot_p5_ticket06.py > logs/w4b-unit.log 2>&1`

## Acceptance criteria

- [ ] 彻底删除 `goals.py` 及 5 张目标/事件队列旧表，关注要点与提醒开关合并进 `watchlist_item`。
- [ ] 新公告/收盘异动通过轻检查 + LLM 2 句人话快评生成轻提醒（附原链接与“一键展开深研”按钮接口），默认不自动派重型研究。
- [ ] 主聊工具删除 4 个旧目标工具、新增 1 个轻关注工具（总工具 18 个），`chat_store` 与 `tasks` 零旧 Goal 耦合。
