# Ticket 03b 独立复核报告（Gemini Helium 只读审查）

- **审查模型**：`antigravity / gemini-helium`（`thought_level=medium`，异构独立只读审查）
- **审查对象**：工作树 `E:\stockagent\stock-p5-03b`，分支 `fix/p5-03b-memory-amendment-separation`（`git diff main..HEAD`）
- **终审结论**：**`PASS WITH MERGE CHECKLIST`**（**0 High / 0 Medium 阻塞项**，仅 1 项 Low 合入前全量复跑清单，已由 Orchestrator 在 `HEAD` 集中跑完闭环）

## 审查发现（仅 Low 非阻塞项）

| 级别 | 位置 | 依据与说明 |
| --- | --- | --- |
| Low | `.planning/phases/05-debate-and-memory/03b-SUMMARY.md:25` | 末尾补修拒绝已遗忘行错误码与新增独立画像替换用例后，开发线程仅重跑了 `test_copilot_p5_ticket03b.py`（9 项通过），其余 7 个回归文件在前一版通过（124 项）。**合入清单**：由协调者与远程 CI 在 `HEAD` 执行完整全量回归。 |

## 核心核查结论

1. **边界与迁移安全**：`001`–`007` 历史迁移未改动，`008`–`010` 编号未占用，未混入 `05A` 研究代码或修改 `04` 后台任务调度；`007b_memory_amendment_candidates.sql` 仅扩展列/约束/索引并做只读 `DO $$` `RAISE NOTICE` 巡检，绝不自动改写历史数据；`db.py` 词典序确保 `007_ < 007b_ < 008_`。
2. **修改建议与生效记忆分离**：Agent 对 `confirmed` 行调用 `memory_update` 保持原行不变，新建绑定 `(base_memory_id, base_version)` 的未确认 `candidate`（`not base` 阻断自动确认）；更正待审期间原值持续可检索并在 `snapshot()` 中正常投影。
3. **双版本原子确认**：`confirm` 在 `self.lock(conn, owner)` 事务内原子复核候选状态/版本、基准 `confirmed` 状态（已遗忘返 `409 MEMORY_REVOKED`）、`base.version == candidate.base_version` 及可选 `expected_base_version`，成功后原子推进基准版本并将提案置 `applied`，过期或并发兄弟提案均返 `409 VERSION_CONFLICT`。
4. **拒绝与遗忘隔离**：`POST /api/copilot/memory/{id}/reject` 校验 `expected_version` 与幂等键，仅将候选置 `rejected` 而不触碰原行、不写遗忘墓碑；遗忘原行时同事务将所有待审关联候选置 `rejected`（`Base memory forgotten`），杜绝借旧候选复活。
5. **多 Owner 隔离、副作用清理与历史恢复**：`/api/copilot/memory*` 路由全部绑定 `get_owner_id`，跨用户同构 `404`；`delta()` 过滤至 `confirmed`/`forgotten`，`protected_artifact_ids()` 过滤至 `confirmed`/`candidate`；`memory_recovery.py` 区分只读 `--dry-run` 与排序锁幂等 `--apply`，冲突整批回滚且保留完整审计链。
6. **文档与既有测试**：既有测试仅追加 `007b_memory_amendment_candidates.sql` 到迁移列表断言，无削弱断言；`STATE.md` 33 行（`<= 100`），`DATABASE.md` 目录与 `HANDOFF.md` 已同步。
