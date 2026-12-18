# 03-personal-memory-mvp — Personal Memory 分层记忆、冻结快照与后台 Dreaming 整理

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`planned`
- **Blocked by**：`02-artifact-and-history-retrieval`

## 必读文档指针

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L33–L40`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L12–L34`）、`docs/DATABASE.md`（`L12–L44`）

## 并行隔离边界

- **工作树 / 分支**：基线已合入 `02` 的 `main`；新分支 `feat/05-03-personal-memory-mvp`
- **独占 / 共享文件**：PG 迁移 `006_personal_memory.sql`（全部新表强制 `copilot_uuidv7()` 主键）、`backend/copilot/memory_store.py`、记忆读写工具与 HTTP 查看/编辑/遗忘接口、后台异步 Dreaming 整理器与 `Handoff Draft` 生成

## What to build

提前落位 Personal Agent 最核心的长期护城河，参考 Hermes（冻结记忆快照）+ OpenClaw（日常与持久分离）+ Letta（后台 Dreaming 整理），并补齐防污染与并发安全细节：

1. **PG 迁移 `006_personal_memory.sql`（统一 `copilot_uuidv7()` 主键）**：
   - `memory_document`：承载 `User Profile`（可编辑自然语言文档，容量预算 `500–800` tokens）与 `Core Memory` 条目（含 `id`, `kind['profile'|'core'|'daily']`, `status['confirmed'|'candidate'|'forgotten']`, `title`, `content`, `day_date`, `source_entry_id`, `version`, `updated_at`, `fts_tsv`）；
   - `memory_consolidation_cursor`：记录后台 Dreaming 整理水位线（`conversation_id`, `last_processed_seq`, `handoff_draft_json`, `updated_at`）。
2. **双写入通道与防污染工程护栏**：
   - **通道一（主 Agent 工具 + 用户直管）**：暴露 `memory_search`、`memory_write`、`memory_update`、`memory_forget`；程序落库成功后方允许向用户确认；新增 HTTP 端点供用户直接查看、编辑、确认候选或一键遗忘记忆；敏感用户特征/风险偏好推断默认落为 `status='candidate'` 待用户确认，避免随口吐槽污染长期画像；乐观版本字段 `version` 防并发覆盖。
   - **通道二（后台异步 Dreaming 整理）**：在静默期/翻页前/长任务完成后，通过 `redis-lock` 单飞仅读取 `seq > last_processed_seq` 的增量 `chat_entry`，一次调用同时生成 `Daily Memory`（`YYYY-MM-DD` 经历记录）、提出 `Core Memory` 候选变更并预生成最新 `Handoff Draft`，推进水位线；整理失败不影响主聊天路径。
3. **新 Epoch 冻结快照注入（保护 Prefix Cache）**：
   - 上下文构建顺序固定为：`System Prompt` → `固定工具 Schema` → `User Profile 冻结快照` → `Core Memory 冻结快照` → `活跃 Goals 简要索引`（空则省略）→ `Handoff v2`（优先消费 `Handoff Draft`）→ `当前段消息`；
   - 所有记忆快照包装为带来源标识的普通背景数据（严禁发第二条 `system` 消息），段内保持冻结不变；段内用户显式纠正/遗忘通过新消息与工具返回即时生效，无需等待下次翻页。

## Acceptance criteria

- [ ] **场景 1（自然交流沉淀与可编辑/遗忘）**：用户表达交流偏好后主 Agent 调 `memory_write` 落库；用户通过 API 修改或遗忘后，新 Epoch 不再出现已遗忘记忆，当前段内通过实时工具立即感知变更。
- [ ] **场景 2（敏感画像候选隔离与容量封顶）**：后台 Dreaming 提炼的敏感风险偏好默认落 `candidate` 不自动进冻结快照，经用户确认后方进入下个 Epoch；Profile 与 Core 注入严格遵守 Token 上限。
- [ ] **场景 3（增量水位线与 `Handoff Draft` 联动）**：Dreaming 仅处理未整理增量且幂等单飞；翻页时优先采用预生成的 `Handoff Draft`，且 `Daily Memory` 默认不占常驻前缀、可通过 `memory_search` 召回。
- [ ] **场景 4（冻结前缀稳定）**：同一 Epoch 内修改记忆后，发往 LLM 的历史前缀逐字节不变。
