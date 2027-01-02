# 09-memory-dreaming-v2-episode — Wave 4A 交付总结

## 变更概览

1. **前向迁移 Section 1**（`backend/copilot/migrations/012_wave4_schema_slimming.sql`）：
   - 新建通用轻缓存表 `kv_cache`（含 `expires_at` 局部索引），迁移存量 `memory_consolidation_cursor` 至 `kv_cache`（key=`dreaming:cursor:<conversation_id>`）。
   - 按 `current_schema()` 安全删除 3 张退役旧表：`memory_revision`、`epoch_memory_snapshot`、`memory_consolidation_cursor`。
   - 演进 `memory_document` 为 2+1 备忘录结构（`profile` / `core` / `episode`）：清理非活跃行与重复候选 `profile`，迁移 `daily -> episode`、`candidate -> confirmed`，移除 `base_memory_id` / `base_version` / `forgotten_at`，新增 `prev_content`、`seq_ranges`（JSONB）与 `embedding vector(1024)` 及空表兼容 HNSW 索引。
2. **备忘录式记忆 2+1 + Dreaming v2 + Episode 混合回忆**（`backend/copilot/memory_store.py`，删除 `backend/copilot/memory_recovery.py`）：
   - 彻底移除 `SENSITIVE` 黑名单、`LOW_RISK` 白名单、候选审批流、双版本乐观锁、`memory_revision` 审计表、`delta()` 变更游标、`epoch_memory_snapshot` 冻结表及全网遗忘子串打码。
   - 用户与 Agent 写/改 `profile` / `core` / `episode` 即时生效（`status='confirmed'`）；`profile` 保持唯一并覆盖更新，所有编辑保留 `prev_content` 并支持单步 `undo()`，删除/遗忘执行物理 `DELETE`。
   - Dreaming v2 读写 `kv_cache` CAS 游标，解耦为空闲防抖（默认 `30` 分钟 + `>=4` 闭合回合）与 `75%` 窗口单次预热；失败绝不推进 `last_processed_seq`；向 LLM 传入 `prior_handoff_draft` + `existing_memories` + `turns` + `epoch_seq`，产出完整重写 `handoff_draft`（上限默认 `2400` 字，删除 600 字 `combine_summary` 机械拼接）、`profile_core_ops`（`add`/`update`/`delete`）与高价值 `episodes`（严格校验 `seq_ranges` 正整数闭区间且禁止跨上海自然日合并，仅在事务外对 `Episode` 调用 `embed_literals` 向量化）。
   - `search()` 复用 `embeddings.py` + `reranker.py`，实现 pgvector 余弦 + PG FTS/CJK 双字 RRF 混合检索与重排；无 `embedding` 或未配 Key 时无缝回退 PG FTS + 子串 + 时间倒序。
3. **主聊翻页时机与历史直搜微修**（`backend/copilot/chat_store.py`）：
   - 清理全部遗忘打码/失效缓存胶水，改用 `active_memory_context()` 注入无易变时间戳的 `memory_context`。
   - 翻页触发收敛为硬上限 `60000` Token 或冷缓存 `idle_hours >= 2.0`（支持小数）且 `tokens >= 15000`；翻页零延迟吃下 `kv_cache` 中预热 `handoff_draft`（仅对未覆盖尾部追加简要回退摘要，上限默认 `2400` 字）。
   - `read_history()` 新增闭区间 `start_seq`/`end_seq` 与 `turn_id` 精确读取（兼容 `after_seq`/`before_seq`）；`search_history()` 每条命中补齐 `seq` 字段。
4. **服务装配、API、工具注册与提示词同步**：
   - `backend/copilot/service.py`：独立初始化记忆专用 `memory_embeddings`（不依赖 `COPILOT_ANNOUNCEMENT_RAG_ENABLED=1`），更新 `_dream_with_deepseek` 提示词为 Dreaming v2 三项产出。
   - `backend/copilot/api.py`：更新 `/memory*` 为 `profile`/`core`/`episode`，新增 `DELETE /memory/{memory_id}` 与 `POST /memory/{memory_id}/undo`，保留 `POST /memory/{memory_id}/forget` 兼容别名，移除 `/merge-preview`、`/confirm`、`/reject`。
   - `backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`、`backend/copilot/agent.py`：更新 `MemoryKind`、`ReadHistory`（`start_seq`/`end_seq`/`turn_id`）、`MemorySearch`（“摘要够用即停”两级溯源指引）及 `SYSTEM_PROMPT`。

## 验证结果

- 零旧记忆重壳残留核查（`Select-String`）：**0 matches**
- `python -m py_compile`：**exit 0**
- `ruff check`：**All checks passed! (exit 0)**
- 定向单测（`logs/w4a-unit.log`，PG16 `127.0.0.1:5432/copilot`）：**101 passed in 24.45s**（`test_copilot_wave4a_memory.py`、`test_copilot_tool_registry.py`、`test_copilot_p5_ticket03.py`、`test_copilot_p5_ticket03b.py`、`test_copilot_p5_ticket02.py`）

## 剩余注意事项（留待后续波次）

- `backend/tests/test_copilot_p4_wave1.py`（硬编码迁移列表至 `011`）与 `backend/tests/test_copilot_p5_ticket04.py`（直接写入 `epoch_memory_snapshot`）超出 Wave 4A 修改范围，未触碰，将在 Wave 4B/4C 同步清理。
- `chat_store.py` 中对 `goals.cursor` / `goals.freeze` 的已有调用按负边界暂留待 Wave 4B 清理。
