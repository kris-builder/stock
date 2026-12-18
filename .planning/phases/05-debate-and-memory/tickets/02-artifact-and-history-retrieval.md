# 02-artifact-and-history-retrieval — 分级 Artifact 外置、历史检索与工具健壮性防线

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`01-chat-entry-and-epoch-runtime`（`01R`）

## 必读文档指针

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L28–L32`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，重点切片 `L17–L29`、`L79–L85`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L12–L34`）、`docs/DATABASE.md`（`L12–L44`）

## 并行隔离边界

- **工作树 / 分支**：基线已合入 `01R` 的 `main`；新分支 `feat/05-02-artifact-history-resilience`
- **独占 / 共享文件**：独占 `ArtifactStore`（本地持久卷 `.data/tool_artifacts`，纳入 `.gitignore`，严禁 `/tmp`）、只读工具 `read_cached_output` / `search_chat_history` / `read_chat_history`、工具截断与坏 JSON 护栏、以及 `chat_store.py` 读侧孤儿双修与紧急预算掩码

## What to build

在 `01R` 的 `chat_entry` 单表底座上，补齐“超长工具结果外置、历史对话按需检索”以及防止长对话崩坏的必要工程防线：

1. **分级外置 `ArtifactStore`（区分持久化阈值与展示阈值）**：
   - `<=1KB`：内联存 `chat_entry` 并完整展示；
   - `1KB–20KB`：存 `chat_entry`（无需重复写文件），折叠或回读时通过 `entry_id` 稳定定位；
   - `>20KB`（`COPILOT_TOOL_OUTPUT_MAX_BYTES=20480`）：按 UTF-8 原文 SHA-256 原子替换写入本地持久化目录 `COPILOT_ARTIFACT_DIR`（默认 `.data/tool_artifacts`），先落文件再提交引用；财报类工具优先生成结构化预览（`symbol`、`report_period`、`sections`、`key_metrics`、`artifact_id`），普通长文本保留 UTF-8 安全头尾预览；
   - 生命周期保护：支持过期清理，但仍在活跃聊天引用中的证据文件不得误删；文件缺失或过期显式返回 `ARTIFACT_EXPIRED`。
2. **只读回读与历史检索工具（纳入白名单与 FastMCP）**：
   - `read_cached_output(artifact_id?, entry_id?, offset_bytes=0, limit_bytes=8192, section?)`：支持按 `artifact_id` 或 `entry_id` 按 UTF-8 安全边界分页/按节回读，单次受 `COPILOT_READ_ARTIFACT_MAX_BYTES=20480` 约束，并累计单轮工具结果 Token 预算防止回读把上下文撑爆；
   - `search_chat_history(query, limit=10)`：基于 `chat_entry.fts_tsv` 检索过往跨 Epoch 对话并返回精简命中摘要与 `seq`/`entry_id`；
   - `read_chat_history(before_seq?, after_seq?, limit=20)`：按 `seq` 区间按需翻阅历史原文。
3. **补齐必要工具与投影工程防线**：
   - **工具调用前硬门禁**：同步与流式客户端捕获 `finish_reason`；一旦 `finish_reason == "length"` 且含 `tool_calls`，整批零执行并逐条返回可恢复错误 `tool` 消息；废除坏 JSON 静默降级 `{}`，保留 `parse_error` 由护栏拦截（错误回显限长 `COPILOT_RECOVERY_ERROR_MAX_CHARS=500`）；
   - **读侧断流孤儿双修**：构建模型上下文时，正向为悬空 `tool_calls` 原位补合成错误 `tool` 消息，反向清理无调用对应的孤儿 `tool` 消息，保持 AI/Tool 协议组与 `reasoning_content` 完整，严禁篡改 `chat_entry` 原始记录；
   - **取消固定 10 轮阶梯掩码 → 仅保留预算紧急掩码**：默认严格 Append-Only 保 KV-Cache；仅当单轮工具循环或投影触及硬窗口预算（`input + reserved_output + safety_margin > model_context_limit`）时，一次性折叠较早完整工具组（写 `mask_cursor` 事件，指向 `artifact_id`/`entry_id`）。

## Acceptance criteria

- [ ] **场景 1（分级外置与回读预算）**：`>20KB` 中文工具输出原子落盘并可多页无乱码拼回原文；`1KB–20KB` 工具输出可通过 `entry_id` 稳定回读；财报类输出包含结构化字段与章节预览；单轮累计回读触顶时显式受限；缺失文件返回 `ARTIFACT_EXPIRED`。
- [ ] **场景 2（历史检索与翻阅）**：跨越多个 Epoch 后，调用 `search_chat_history` 与 `read_chat_history` 可精准找回早先对话段落且不污染默认前缀。
- [ ] **场景 3（截断、坏 JSON 与孤儿双修）**：`finish_reason="length"` 整批工具零执行；坏 JSON 不降级 `{}` 而是被护栏拦截；向 `chat_entry` 注入悬空 `tool_calls` 与孤儿 `tool` 后发新请求，模型视图严格闭合且库内原文未被修改。
- [ ] **场景 4（紧急掩码替代固定 10 轮掩码）**：常规 25 轮对话前缀保持 100% Append-Only 零改写；当人工调低 `COPILOT_MODEL_CONTEXT_LIMIT` 触发硬预算红线时，紧急掩码生效且不拆开 AI/Tool 配对。
