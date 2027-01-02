# 11-VERIFICATION — Wave 4C Independent Review (Astra Medium)

- **Reviewer**: `codex/gpt-6.3-astra` (`reasoningEffort=medium`, strictly read-only)
- **Round 1 Verdict**: `0 P0`, `3 P1`（54s，0 误报；全部 Wave 4B 3 条 P1 均确认已落实）

## Round 1 Findings & Immediate Resolution

1. **P1 — 深研错误复用快研**：已在 `research.py:candidate()` 增加 `(%s <> 'deep' OR depth = 'deep')` 条件，深研请求不再复用 `quick` 在途任务。
2. **P1 — 重试后提醒 `task_id` 绑定失配**：已在 `research.py:enqueue()` 对所有携带 `notification_id` 的任务（含重试新任务）原子同步更新 `proactive_notification.payload_json['task_id']`。
3. **P1 — `finalize_chat_run()` 写库异常后进程内无法恢复**：已在 `runs.py:finalize_chat_run()` 写库异常分支恢复 `active.status = "running"` 并置位 `control.cancel()`，确保后续 `recover()` 立即补写闭合 `turn_failed`。
