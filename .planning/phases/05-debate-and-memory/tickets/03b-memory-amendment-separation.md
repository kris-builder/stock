# 03b-memory-amendment-separation — 记忆修改建议与生效记忆分离（独立修复票）

- **Status**：`in-progress`（按方案 A 排在 Ticket 04 后、05A 前独立验收；4 行签字卡已获人类批准）
- **Blocked by**：`04-goals-and-background-tasks`（已合入 `main`）
- **交付物**：阶段目录 `03b-SUMMARY.md` 与独立异构复核 `03b-VERIFICATION.md`。

## 必读文档指针

- `AGENTS.md`（全文）
- `.planning/STATE.md`（全文）
- `.planning/phases/05-debate-and-memory/HANDOFF.md` L24–26
- `docs/specs/0006-agent-runtime-resilience.md` L36–44
- `docs/DATABASE.md` L12–22、L36–49
- `docs/ENGINEERING.md` L17–29、L79–85

## 并行隔离边界与严格禁区

- **隔离工作树**：`E:\stockagent\stock-p5-03b`，分支 `fix/p5-03b-memory-amendment-separation`（基于 `main`）。
- **迁移脚本**：`backend/copilot/migrations/007b_memory_amendment_candidates.sql`（词典序严格位于 `007_goals_and_tasks.sql` 与未来 `008_research_reports.sql` 之间）。
- **严禁触碰清单**：
  1. 严禁修改 `001`–`007` 任何历史迁移文件，严禁占用 `008`–`010` 编号；
  2. 严禁读取或修改 `docs/ORCHESTRATOR.md`；
  3. 严禁实现 `05A` 个股研究能力或修改 `04` 后台任务核心调度语义；
  4. 严禁在迁移脚本中自动篡改/还原历史 `memory_document` 行（历史受影响数据须走显式只读诊断 + 运维显式恢复命令）。

## 定稿技术契约

### 1. 数据库迁移：`007b_memory_amendment_candidates.sql`
- 扩展 `memory_document`：
  - 新增列 `base_memory_id UUID REFERENCES memory_document(id)` 与 `base_version INTEGER`；
  - 约束 `CHECK ((base_memory_id IS NULL) = (base_version IS NULL))`、`CHECK (base_memory_id IS NULL OR base_memory_id <> id)`；
  - 扩展 `status` CHECK 约束为 `IN ('confirmed', 'candidate', 'forgotten', 'rejected', 'applied')`，保持 `CHECK ((status = 'forgotten') = (forgotten_at IS NOT NULL))`；
  - 新增索引：`memory_base_candidate_idx ON memory_document (owner_id, base_memory_id) WHERE status = 'candidate' AND base_memory_id IS NOT NULL`。
- 扩展 `memory_revision.action` CHECK 约束为 `IN ('create', 'update', 'confirm', 'forget', 'reject', 'apply')`。
- **只读历史受影响数据巡检**：迁移内使用只读 `DO $$` 检查是否存在旧版原地降级导致的历史受影响行（`d.status='candidate' AND d.base_memory_id IS NULL` 且最新修订为 `action='update' AND actor='agent' AND prev_status='confirmed'`），如存在仅 `RAISE NOTICE` 列出受影响行数，**严禁自动写回覆盖历史**。

### 2. 核心语义（`backend/copilot/memory_store.py` & `api.py`）
- **Agent 更正独立建候选（不覆写原确认行）**：
  - `actor == "agent"` 调用 `memory_update(memory_id, content, expected_version)` 时：
    - 校验目标行存在（跨 owner 同构 `404`）、`status == 'confirmed'`（`forgotten` 返回 `409 MEMORY_REVOKED`，其他非 confirmed 状态返回 `409 INVALID_MEMORY_STATE`）、`version == expected_version`（否则 `409 VERSION_CONFLICT`）；
    - 校验新内容不命中已遗忘墓碑（`409 MEMORY_REVOKED`）且不与同 owner 同 kind 的活跃行重复（`409 MEMORY_DUPLICATE`）；
    - **原确认行保持 `status='confirmed'` 与原版本完全不变**；新建独立行（`copilot_uuidv7()`，`status='candidate'`，`base_memory_id=previous.id`，`base_version=previous.version`，`source_channel='agent'`，`version=1`），写 `memory_revision(action='create', actor='agent')`；
    - 更正待确认期间，原确认值仍可被 `memory_search`、`GET /api/copilot/memory` 与 `snapshot()` 正常检索与投影（移除 `snapshot()` 中因未确认 Agent 更新而隐藏原确认行的旧逻辑）。
- **原子双版本确认（`POST /api/copilot/memory/{memory_id}/confirm`）**：
  - 若目标为关联修改提案（`base_memory_id IS NOT NULL`）：
    - 在 `self.lock(conn, owner)` 事务内同时加载 `candidate` 与 `base`；
    - 原子校验：`candidate.status == 'candidate'`、`candidate.version == expected_version`、`base.status == 'confirmed'`（若 `base.status == 'forgotten'` 则返回 `409 MEMORY_REVOKED`，禁止复活！）、`base.version == candidate.base_version`（若基准已变动则 `409 VERSION_CONFLICT`），若入参带 `expected_base_version` 也须等于 `base.version`（`profile` 提案与合并预览保持兼容，冲突返回 `409`）；
    - 校验 `profile` Token 预算与遗忘墓碑；
    - 同事务更新 `base`（`content = final_content or candidate.content`、`version = base.version + 1`、`memory_revision(action='confirm', actor='user')`）并将 `candidate` 置为 `status='applied'`（`version + 1`、`memory_revision(action='apply', actor='user')`）；确保全库仅存在**一个**生效 `confirmed` 版本，返回更新后的 `base`；
  - 独立新建候选（`base_memory_id IS NULL`，含 `profile` 首次合并与普通 `core`/`daily` 候选确认）保持既有 Ticket 03 契约与 `merge_preview` 行为（其中被替换旧 profile 置 `applied` 而非滞留 `candidate`）。
- **拒绝提案不遗忘原文（`POST /api/copilot/memory/{memory_id}/reject`）**：
  - 必传 `expected_version`（冲突 `409`），支持 `Idempotency-Key` 与 `get_owner_id`（跨 owner 同构 `404`）；
  - 仅允许对 `status == 'candidate'` 执行（其他状态 `409 INVALID_MEMORY_STATE`）；
  - 将候选置 `status='rejected'`、`version + 1`、写 `memory_revision(action='reject', actor='user')`；**绝不修改或遗忘原确认行，绝不写入遗忘墓碑**。
- **遗忘原条目后旧候选不可复活**：
  - 对 `base` 执行 `forget` 时，同事务将指向该 `base_memory_id` 的所有 `status='candidate'` 提案置为 `status='rejected'`（写审计 `reason='Base memory forgotten'`）；后续再尝试 `confirm` 或 `reject` 均被拒绝（`409 MEMORY_REVOKED` / `409 INVALID_MEMORY_STATE`），且被遗忘原条目绝不能借旧候选复活。
- **辅助清理与隔离**：
  - `delta()` 过滤不向主聊推送无意义的 `applied`/`rejected` 提案噪声，仅推送用户确认/编辑/遗忘的有效变更；
  - `protected_artifact_ids()` 仅保护 `status IN ('confirmed', 'candidate')`，释放 `rejected`/`applied` 提案占位；
  - `/api/copilot/memory*` HTTP 路由接入 `get_owner_id` 依赖，确保多 owner 跨用户读写/确认/拒绝/遗忘同构 `404`；
  - 既有 `memory_search` 与 `GET /api/copilot/memory` 返回项包含 `base_memory_id` / `base_version` 供前端展示对照，且不返回 `rejected` / `applied` / `forgotten`。

### 3. 显式历史受影响数据恢复工具（`backend/copilot/memory_recovery.py`）
- 提供独立模块与 CLI：`python -m backend.copilot.memory_recovery --dry-run`（只读列出被旧逻辑原地降级为 `candidate` 的历史记忆 ID、旧确认版本与当前提案）与 `--apply`（在事务锁内显式把原确认内容恢复回 `confirmed` 原行，并把 Agent 提案拆分为独立关联 `candidate` 行，全程保留审计记录，支持幂等重跑）。

## Acceptance criteria

- [ ] **AC1（更正期间原值仍可用）**：Agent 对已确认记忆（`core` / `profile` / `daily`）发起 `memory_update` 生成独立 `candidate`（绑定 `base_memory_id` 与 `base_version`），期间原值仍可被 `memory_search`、HTTP 列表与 `snapshot()` 检索/注入。
- [ ] **AC2（双版本原子确认与 409）**：确认提案时原子校验候选版本与基准版本；基准已被用户编辑或候选版本过期均返回 `409 VERSION_CONFLICT`；确认成功后仅存在一个 `confirmed` 版本，提案进入 `applied` 不可重复确认，且同基准的其他过期并发提案确认返 `409`。
- [ ] **AC3（拒绝不遗忘原文）**：`POST /api/copilot/memory/{candidate_id}/reject` 拒绝提案后，原确认记忆仍保持 `confirmed`、可检索、不触发遗忘墓碑红线屏蔽。
- [ ] **AC4（遗忘原条目后候选不可复活）**：遗忘原确认记忆后，关联提案自动失效为 `rejected` 且无法通过 `confirm` 复活原记忆（返回 `409`）。
- [ ] **AC5（历史受影响数据诊断与显式恢复）**：模拟旧版原地降级产生的历史 `memory_revision` + `candidate` 数据，验证迁移不自动篡改、`--dry-run` 准确检出、`--apply` 幂等拆分恢复原确认行与关联提案并保住完整审计链。
- [ ] **AC6（迁移、隔离与全量回归）**：验证空库初始化与 `007 → 007b` 增量升级；跨用户操作记忆（读/改/确认/拒绝/遗忘）返回同构 `404`；全量通过 `test_copilot_p5_ticket03.py`、`test_copilot_p5_ticket04.py`、`test_copilot_p5_ticket01r.py`、`test_copilot_p5_ticket02.py` 与 `test_copilot_p4_wave1/2/3.py`；同步更新 `docs/DATABASE.md`（执行 `node scripts/sync-doc-toc.mjs`）、`.planning/STATE.md`（<= 100 行）与 `.planning/phases/05-debate-and-memory/HANDOFF.md`（标注该独立待修已完成待验收）。
