# 10-light-watchlist-alerts — 极简关注清单 + LLM 2 句快评轻提醒（Wave 4B）交付总结

## 变更概览

1. **前向迁移 Section 2**（`backend/copilot/migrations/012_wave4_schema_slimming.sql`）：
   - 扩展 `watchlist_item` 承载单人自选 + 轻提醒合一：新增 `watch_focus`、`alert_enabled`、`quiet_start`、`quiet_end`、`daily_limit`、`anomaly_pct_threshold`、`volume_ratio_threshold`、`observed_json`、`last_checked_at`、`updated_at` 与局部索引 `watchlist_item_alert_enabled_idx`。
   - 清理 `background_task` 指向 `copilot_goal` / `proactive_event_log` 的外键依赖，清零 `goal_id` 并删除 `event_log_id`、`goal_version`（保留 `background_task` 主体与可空 `goal_id` 留待 Wave 4C 收口）。
   - 安全保留存量提醒核心数据后瘦身重建 `proactive_notification`（16 列极简结构：`id`、`symbol`、`event_type`、`event_fingerprint`、`title`、`summary`、`source_url`、`source_title`、`report_id`、`status`、`deliver_after`、`delivered_at`、`read_at`、`dismissed_at`、`payload_json`、`created_at`），并按 `current_schema()` 彻底删除 5 张退役旧表：`proactive_event_log`、`conversation_goal_cursor`、`goal_revision`、`owner_goal_seq`、`copilot_goal`。
   - 兼容全新 `001→012` 初始化以及从 `006`/`009`/`011`（含旧目标与旧提醒数据）增量升级。
2. **极简关注清单**（`backend/copilot/watchlist.py`）：
   - `list()` 补齐 `watch_focus`、`alert_enabled`、`quiet_start`、`quiet_end`、`daily_limit`、`anomaly_pct_threshold`、`volume_ratio_threshold`、`last_checked_at`。
   - 新增 `update_watch(symbol, data)`：一键更新自然语言关注要点、提醒开关与可选阈值/静默时段；标的不在自选时自动校验 `symbol_catalog` 目录并加入自选，彻底消除 L1–L4 授权等级、改条件重置授权与版本冲突锁；新增 `active_watches()` 供主聊快照复用。
3. **轻检查 + LLM 2 句快评轻提醒**（`backend/copilot/proactive.py`、`backend/copilot/notifications.py`，删除 `backend/copilot/goals.py`）：
   - 彻底删除 `goals.py`、8 级锁序、`guard()`、`watch_version`、L1–L4 `allowed()` 与 4 指标规则引擎 `notifications.changes()` / `complete()`。
   - `Proactive.poll()` / `check_symbol(symbol)` 扫描 `alert_enabled = TRUE` 标的，事务外轻量同步并检测 `announcement_directory` 新公告与 `market_bar_cache` 最新收盘异动（涨跌幅 `>= anomaly_pct_threshold` 或量比 `>= volume_ratio_threshold`，全程确定性 `Decimal` 计算）。
   - 经 `observed_json` + 24 小时滚动 `event_fingerprint` 去重，调用 `alert_llm`（默认复用 `_DeepSeekChatClient`，未配置或异常自动回退确定性 2 句中文事实摘要）生成 2 句人话快评并附真实 `source_url` / `source_title`。
   - 按上海时间执行 `quiet_start`–`quiet_end` 静默延迟（`deferred` → `release()`）与全局（`COPILOT_NOTIFICATION_DAILY_LIMIT`，默认 3）/ 单标的 `daily_limit` 日上限保护（忽略后仍计入当日已投递配额）。
   - 默认不自动派重型研究；提供 `trigger_deep_research(notification_id)`（幂等防重复点击）发起 1 次个股 `deep` 研究，并在 `research_graph.publish()` 发布报告时自动回填 `proactive_notification.report_id`。
4. **核心解耦、工具层与 API 收敛**：
   - `backend/copilot/tasks.py`、`runs.py`、`service.py`：迁入通用轻量工具函数（`missing`/`uid`/`digest`/`payload`），彻底移除 `copilot_goal` / `proactive.guard` / 定时 Goal 调度耦合，保留 `eod_brief` 与 `stock_research` 后台任务与单进程并发/取消链路。
   - `backend/copilot/chat_store.py`：移除 `goals.cursor` / `goals.lock` / `[目标实时变更通知]` 及 `include_goals=True`，主聊上下文与翻页快照仅注入 `profile` + `core` + 开启关注清单简表 `active_watchlist`。
   - `backend/copilot/research.py`、`research_graph.py`、`research_budget.py`、`research_tools.py`：清除 `proactive_event_log` / `_watch` / `proactive.guard` / `hypothesis_updates` 耦合，并在报告发布后自动回填关联轻提醒的 `report_id`。
   - `backend/copilot/tool_registry.py`、`mcp_server.py`、`agent.py`：删除 `goal_list`、`goal_create`、`goal_update`、`task_dispatch` 4 个旧目标工具，新增 1 个轻工具 `update_watchlist_alert`（总工具 **21 → 18**），同步更新 `SYSTEM_PROMPT`。
   - `backend/copilot/api.py`：新增 `PATCH /watchlist/{symbol}`、`POST /watchlist/check`、`POST /notifications/{nid}/read`、`POST /notifications/{nid}/dismiss`、`POST /notifications/{nid}/deep-research`；移除 `/goals*` 端点；`POST /research/reports/{id}/watch` 精简桥接至 `watchlist.update_watch`。

## 验证结果

- 零旧目标/8 级锁/假设规则残留核查（`Select-String -Path backend/copilot/*.py -Pattern "copilot_goal|proactive_event_log|owner_goal_seq|goal_revision|conversation_goal_cursor|watch_version|hypothesis_updates"`）：**0 matches**
- `proactive.py` 与 `notifications.py` 中 `operating_cashflow` 核查：**0 matches**
- `python -m py_compile`（全部修改与新增模块）：**exit 0**
- `ruff check`（全部修改与新增模块）：**All checks passed! (exit 0)**
- 秒级定向单测（`logs/w4b-unit.log`，PG16 `127.0.0.1:5432/copilot`）：**90 passed in 21.49s**（`test_copilot_wave4b_alerts.py`、`test_copilot_tool_registry.py`、`test_copilot_p5_ticket04.py`、`test_copilot_p5_ticket06.py`）

## 剩余注意事项（留待后续波次）

- `operating_cashflow` 在 `financials.py`、`evidence.py`、`breakdown.py`、`research_graph.py`、`research_sources.py` 中为正常财报指标字段名，未改动；4 指标提醒规则引擎中的 `operating_cashflow` 已随 `proactive.py`/`notifications.py` 重构彻底清除。
- 因删除 `goals.py`、`proactive.guard` 与 `hypothesis_updates`，同步最小化清理了 `runs.py`、`research_budget.py`、`research_tools.py` 中的失效导入与字面量。
- 严格遵守负边界：未修改 `frontend/`（留待 Wave 4D）、未修改 `backend/copilot/memory_store.py`、未提前删除 `research_plan*`/`research_run*`/`background_task`/`chat_run_lease`（留待 Wave 4C）。
- 范围外旧测试（`test_copilot_p5_ticket05d.py` 引用 `goals.digest`、`test_copilot_wave3b_research_graph.py` 断言 `hypothesis_updates` 字段，以及部分旧迁移测试硬编码列表止于 `011`）留待 Wave 4C 统一收口。
