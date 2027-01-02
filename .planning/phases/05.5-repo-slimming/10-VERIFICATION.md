# 10-VERIFICATION — Wave 4B Independent Review (Astra Medium)

- **Reviewer**: `codex/gpt-6.3-astra` (`reasoningEffort=medium`, strictly read-only, warm-reused)
- **Round 1 Verdict**: `0 P0`, `3 P1`（41s，0 误报；全部 3 条 P1 在紧邻的 Wave 4C 统一重构 `research.start` / `background_task` 与 `proactive.py` 时一并彻底收口，避免重复修改同一批研究/任务代码）

## Round 1 Findings (Carried Into Wave 4C for Joint Resolution)

1. **P1 — 并发点击同一提醒卡片重复派发深研**：在通知锁内校验 `payload_json`/`task_id` 并在入队前原子绑定，确保同一提醒卡片并发点击“一键展开深研”绝不重复派发。
2. **P1 — 首次开启关注时历史公告挤占当日额度**：首次开启某标的关注且 `observed_json` 为空、`last_checked_at IS NULL` 时，首次扫描建立已有公告/行情观察基线（不把过去 20 条旧公告当新动态刷屏），仅后续新增变化触发轻提醒（同时保留现有测试显式触发能力）。
3. **P1 — 深研完成回填 `report_id` 竞态**：`research.start` 在提交后台池执行前先原子完成 `proactive_notification` 与 `task_id` 绑定（或任务记录携带 `notification_id`），彻底消灭发布端早于回填执行的竞态。
