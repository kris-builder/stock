# 09-VERIFICATION — Wave 4A Independent Review (Astra Medium)

- **Reviewer**: `codex/gpt-6.3-astra` (`reasoningEffort=medium`, strictly read-only)
- **Round 1 Verdict**: `CHANGES_REQUESTED`（59s，1 P0 + 3 P1，0 误报）

## Round 1 Findings

1. **P0 — Dreaming 并发硬删/覆写用户最新记忆**：Dreaming 在锁外推理期间若用户修改了现有记忆，提交阶段仅校验篇章和水位未复核目标记忆 `version`，会导致旧推理结果直接 `DELETE`/`UPDATE` 用户最新内容。**修复要求**：在提交锁内校验本次 `profile_core_ops` 涉及的每个已读记忆的 `version`（以及新增/修改 `profile` 时检查是否并发新增/改动了 `profile`），发生冲突时整批回滚（不推进水位）并返回 `{"status": "stale"}`；补 1 个并发冲突单测。
2. **P1 — `012` 升级自引用外键阻塞**：`memory_document.base_memory_id` 存在自引用外键，先 `DELETE` 历史非活跃行会被外键阻塞。**修复要求**：在 `DELETE` 之前先 `UPDATE memory_document SET base_memory_id = NULL WHERE base_memory_id IS NOT NULL;`（或先解除约束/删列）。
3. **P1 — Episode 越界 `seq_ranges` 未拦截**：若模型返回超出本批可见消息范围（或超过合法 seq 上限）的 `[start_seq, end_seq]`，日期集合为空时仍可能通过并落库。**修复要求**：校验每个 `[start_seq, end_seq]` 必须落在当前批次可见消息的有效 `seq` 范围内（且至少覆盖 1 条可见消息），否则按无效校验处理。
4. **P1 — Episode 更新/撤销后无 Key 保留过期向量**：更新或撤销已有向量的 Episode 时，若嵌入服务不可用导致返回 `None`，应显式将 `embedding` 置为 `NULL` 清空旧向量，避免过期向量召回。

## Round 2 Verdict
- **Status**: `APPROVED`（22s，warm-reused `Astra Medium`，0 remaining P0，全部 1 P0 + 3 P1 已修复并验证通过 104 项定向单测）
