# 03-memory-bitemporal-soft-invalidation — `memory_document` 双时间戳软失效（0 新表、不上图谱）（Phase 6A-3）

- **所属阶段**：`.planning/phases/06-generalized-research-and-checkpointer/`（Phase 6A-3）
- **关联文档**：`docs/specs/0007-phase6-generalized-research-and-checkpointer.md`（§2.4）
- **Status**：`ready-for-agent`
- **Blocked by**：`02-dual-graph-pg-checkpointer`（Phase 6A-2）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`、`docs/specs/0007-phase6-generalized-research-and-checkpointer.md`（§2.4）
- `backend/copilot/migrations/012_wave4_schema_slimming.sql`（Section 1 `memory_document` 现状）
- `backend/copilot/memory_store.py`、`backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`、`backend/copilot/api.py`（仅 `/memory*` 端点）、`backend/copilot/agent.py`（仅 `SYSTEM_PROMPT` 中 memory_search 提示）
- `frontend/src/copilot-personal.tsx`（个人记忆卡片展示 `valid_at` / `invalid_at` 日期与可选“查看已失效历史观点”切换）
- `backend/tests/test_copilot_wave4a_memory.py`、`backend/tests/test_copilot_p5_ticket03.py`、`backend/tests/test_copilot_tool_registry.py`、`frontend/src/copilot-personal.test.tsx`

## 修改范围与负边界

- **工作树**：独立 Phase 6A 工作树（分支 `feat/p6a-dev`）
- **允许修改/新增的文件**：
  - 新增前向迁移 `backend/copilot/migrations/013_phase6a_memory_bitemporal.sql`（0 新表！仅给 `memory_document` 加 2 列 + 重建唯一索引与有效行索引）
  - 修改 `backend/copilot/memory_store.py`、`backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`、`backend/copilot/api.py`（仅 `/memory*`）、`backend/copilot/agent.py`（仅 `SYSTEM_PROMPT` 历史观点演变提示）
  - 修改 `frontend/src/copilot-personal.tsx`、`frontend/src/copilot-personal.test.tsx`
  - 新增 `backend/tests/test_copilot_p6a3_bitemporal_memory.py`；同步更新 `backend/tests/test_copilot_p4_wave1.py`（迁移清单含 `013_phase6a_memory_bitemporal.sql`）、`backend/tests/test_copilot_wave4a_memory.py`、`backend/tests/test_copilot_tool_registry.py`
- **严禁触碰（负边界）**：
  - 严禁新建任何数据库表（严格 0 新表，继续保持 14 张核心业务表）
  - 严禁引入 Neo4j / Graphiti 等图谱依赖
  - 严禁改动 `research_graph.py`、`checkpointer.py`、`proactive.py`
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **前向迁移 `backend/copilot/migrations/013_phase6a_memory_bitemporal.sql`（0 新表）**：
   - 给 `memory_document` 新增 2 列：
     - `valid_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`（回填存量行使用 `COALESCE(created_at, clock_timestamp())`）；
     - `invalid_at TIMESTAMPTZ`（默认 `NULL`，表示现行有效）；
   - **关键唯一索引重建（防 `UniqueViolation`）**：
     - `DROP INDEX IF EXISTS memory_confirmed_profile_idx;`
     - `CREATE UNIQUE INDEX memory_confirmed_profile_idx ON memory_document (owner_id) WHERE kind = 'profile' AND status = 'confirmed' AND invalid_at IS NULL;`
   - 新增轻量复合索引 `memory_document_active_idx ON memory_document (owner_id, kind, valid_at DESC) WHERE invalid_at IS NULL;`。
   - 必须同时通过空库 `001→013` 与增量 `012→013` 升级。

2. **软失效写入与单步撤销语义（`backend/copilot/memory_store.py`）**：
   - **更新 / 推翻软失效**：
     - 当 `profile` / `core` / `episode` 被新观点更新或覆盖（无论用户编辑、Agent `memory_update`、还是 Dreaming `update`/`delete`）时：
       - 删除（`delete`/`forget`）：执行软失效 `UPDATE memory_document SET invalid_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = %s AND invalid_at IS NULL`，不再物理抹除历史轨迹；
       - 更新（`update` 或新 `profile` 覆盖旧 `profile`）：将旧行标记 `invalid_at = now`（保留历史有效记录供演变追溯），同时插入/写入新有效行（`valid_at = now`, `invalid_at = NULL`, `prev_content = old.content`, `version = old.version + 1`），或者当用户点 `undo` 时将当前行恢复回 `prev_content`（并同步调整最新失效快照或保持单步撤销语义清晰自洽——核心不变量：**任意时刻 `invalid_at IS NULL` 下 `profile` 最多 1 条、同条观点的旧版仍可在 `include_historical=True` 下按 `valid_at` 追溯！**）；
   - **默认检索与 Dreaming 严格过滤 `invalid_at IS NULL`**：
     - `active_memory_context(...)`、`dreaming(...)` 读取现有记忆、`search(..., include_historical=False)` **默认全部带 `AND invalid_at IS NULL`**，彻底杜绝“1 月看好红利、3 月转成长”新旧相反观点同时召回打架；
     - `search(..., include_historical=True)`：返回含已失效记录的完整历史视图，并按 `valid_at ASC`（或当 `include_historical=True` 且有演变历史时按 `valid_at` 清晰排序，同时保留相关性）返回每条记录显式携带 `valid_at`、`invalid_at`（ISO 字符串或 `None`）绝对时间；
     - `Episode` 创建与返回均显式携带 `valid_at`（默认可取来源对话时间或当前时间）与 `invalid_at`。

3. **工具、API 与前端最小同步**：
   - `backend/copilot/tool_registry.py` & `mcp_server.py`：`MemorySearch` 新增可选参数 `include_historical: bool = False`，工具描述明确说明“默认仅返回现行有效记忆；当用户明确追问过去/年初/历史观点变化时传 `include_historical=True` 展示按 `valid_at` 排列的观点演变时间线”；
   - `backend/copilot/api.py`：`GET /api/copilot/memory` 支持可选查询参数 `include_historical: bool = False`；
   - `backend/copilot/agent.py`：`SYSTEM_PROMPT` 补 1 句历史观点演变指引；
   - `frontend/src/copilot-personal.tsx`：每条记忆（尤其 `Episode`）展示生效日期（`valid_at`）及若已失效的失效日期（`invalid_at` 灰标），记忆页顶部提供一个轻巧复选框“显示历史已失效观点”（默认不勾选，勾选后传 `include_historical=true` 按时间线展示）。

4. **测试覆盖与交付总结**：
   - 新增 `backend/tests/test_copilot_p6a3_bitemporal_memory.py`（真实 PG16）：验证 `013` 迁移（0 新表、唯一索引允许软失效后写入新 `profile`）、1 月“看好红利”被 3 月“转向成长”更新推翻后：① 默认 `memory_search` 仅召回 3 月新观点（零打架）、② `memory_search(include_historical=True)` 返回两条并带真实 `valid_at`/`invalid_at` 时间线、③ Dreaming 读取现行记忆忽略已失效旧观点、④ 软删除 + 单步撤销均保持唯一约束健康；
   - 更新 `frontend/src/copilot-personal.test.tsx` 验证“显示历史已失效观点”切换与日期显示；
   - 写入 `.planning/phases/06-generalized-research-and-checkpointer/03-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 后端语法、Lint 与定向单测（`DATABASE_URL`）：
   - `python -m py_compile backend/copilot/memory_store.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/copilot/api.py backend/copilot/agent.py backend/tests/test_copilot_p6a3_bitemporal_memory.py`
   - `ruff check backend/copilot/memory_store.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/copilot/api.py backend/copilot/agent.py backend/tests/test_copilot_p6a3_bitemporal_memory.py`
   - `$env:DATABASE_URL="postgresql://copilot:copilot@127.0.0.1:5432/copilot"; python -m pytest -q backend/tests/test_copilot_p6a3_bitemporal_memory.py backend/tests/test_copilot_wave4a_memory.py backend/tests/test_copilot_p5_ticket03.py backend/tests/test_copilot_tool_registry.py backend/tests/test_copilot_p4_wave1.py > logs/p6a3-be.log 2>&1`
2. 前端检查：
   - `Set-Location frontend; npm run typecheck > ../logs/p6a3-tsc.log 2>&1`
   - `Set-Location frontend; npx vitest run src/copilot-personal.test.tsx > ../logs/p6a3-vitest.log 2>&1`

## Acceptance criteria

- [ ] `013_phase6a_memory_bitemporal.sql` 0 新表，仅增 `valid_at`/`invalid_at` 2 列并重建 `memory_confirmed_profile_idx`（`WHERE invalid_at IS NULL`）。
- [ ] 默认 `memory_search` 与 Dreaming 严格过滤 `invalid_at IS NULL` 杜绝新旧相反观点打架；`include_historical=True` 按 `valid_at` 返回完整演变时间线。
- [ ] 前后端均显式展示 `valid_at`/`invalid_at` 日期并支持历史观点切换，全部定向门禁绿灯。
