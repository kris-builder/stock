# 02-projection-resilience-masking-and-artifacts — 工具健壮性拦截、只读投影层与本地 Artifact 外置回读

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`01-postgres-saver-personas-and-silent-epoch`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L70–L105`、`L148–L165`、`L174–L178`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，重点切片 `L17–L29`、`L79–L85`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L12–L28`）、`docs/DATABASE.md`（`L12–L22`）

## 并行隔离边界

- **工作树 / 分支**：基线已合入 `01` 的 `main`；新分支 `feat/05-02-projection-masking-artifacts`
- **独占 / 共享文件**：独占本地 `ArtifactStore` 抽象与实现、只读工具 `read_cached_output` 的 MCP/护栏注册、以及请求投影与工具参数拦截逻辑；确保默认本地 Artifact 目录（`.data/tool_artifacts`）加入 `.gitignore`
- **端口 / 测试库隔离**：使用独立临时 PG schema 与 `pytest tmp_path` 隔离的 Artifact 目录，严禁写入 `/tmp` 或污染工作区目录

## What to build

在 `01` 持久化底座之上补齐工具执行前健壮性门禁、只读请求投影层（防断流 400 + KV-Cache 经济学）与本地持久化文件卷外置回读闭环：

1. **工具调用执行前健壮性门禁（严格照抄 Pi `agent-loop.ts` 语义）**：
   - 同步与流式模型客户端统一捕获并回传 `finish_reason`；一旦 `finish_reason == "length"` 且包含 `tool_calls`，整批工具禁止执行，直接逐条返回可恢复错误 `tool` 消息让模型重发完整调用。
   - 废除工具参数坏 JSON 静默降级为 `{}` 的行为：解析失败或结果非 JSON 对象时保留显式 `parse_error`，交前置护栏拦截并返回截断后的错误提示供模型重试。
2. **只读请求投影层（不篡改 PG Checkpointer 原始历史）**：
   - **只读投影层（不篡改 `chat_entry` 原始事件日志）**：
     - **静态前缀锁与冻结时间戳**：唯一静态 `SYSTEM_PROMPT`、工具 Schema 键序稳定、历史 `user_message` 使用创建时冻结的 `model_content`，严禁重算历史前缀。
     - **断流孤儿双修（照抄 DeerFlow `DanglingToolCallMiddleware`）**：正向为悬空 `tool_calls` 紧邻原 `assistant` 消息之后插入合成错误 `tool` 消息；反向丢弃无上游调用对应的孤儿 `tool` 消息；空工具名与畸形参数规范化，错误详情限长 `COPILOT_RECOVERY_ERROR_MAX_CHARS=500`。
     - **取消固定 20/10 轮强制阶梯掩码 → 改为预算驱动紧急掩码**：默认严格 Append-Only 保 KV-Cache；仅当单轮工具循环或投影触及硬窗口预算（`input + reserved_output + safety_margin > model_context_limit`）时，才对较早完整工具组执行一次性紧急折叠（写 `mask_cursor` 事件，不拆开 AI/Tool 协议组，且不丢弃 `reasoning_content` 协议字段）。
3. **分级外置 `ArtifactStore` 与 `read_cached_output`**：
   - 区分持久化与展示阈值：`<=1KB` 内联；`1KB–20KB` 存 `chat_entry` 支持按 `entry_id` 稳定回读（修补 1KB–20KB 折叠无句柄漏洞）；`>20KB`（`COPILOT_TOOL_OUTPUT_MAX_BYTES=20480`）落本地持久化卷 `COPILOT_ARTIFACT_DIR`（SHA-256 原子写、严禁 `/tmp`），财报类优先输出结构化字段/章节预览 + `artifact_id`。
   - 新增只读工具 `read_cached_output`（支持 `artifact_id` 或 `entry_id` 分页/按节回读，受单次与单轮累计预算限制，纳入白名单与 MCP 工具集；缺失或过期显式返回 `ARTIFACT_EXPIRED`）。

## Acceptance criteria

- [ ] **场景 1（输出截断与坏 JSON 一票拦截）**：模拟 `finish_reason="length"` 带 `tool_calls` 时验证零工具被执行且每个 `tool_call_id` 收到可恢复错误 `tool` 消息；模拟半截 JSON、数组字符串等非法参数调用无必填参数工具（如 `get_market_news`）时被护栏拦截而非静默以 `{}` 执行。
- [ ] **场景 2（断流孤儿双修且 PG 原文不篡改）**：向持久化历史注入悬空 `tool_calls` 与孤儿 `tool` 消息后发起新一轮请求，验证发往 LLM 的消息序列因果紧邻闭合、无孤儿残留、畸形错误详情 `<= 500` 字符，且 PG 原始记录保持不变。
- [ ] **场景 3（KV-Cache 稳定与块级可恢复掩码）**：验证 ≤20 轮请求前缀逐字节 Append-Only；越过阈值后游标阶梯推进、随后连续多轮前缀保持逐字节一致，且被掩码的旧工具输出可通过其 `artifact_id` 还原原文。
- [ ] **场景 4（超长中文外置、分页回读与过期降级）**：超过 `20480` 字节的中文工具输出触发外置落盘，调用 `read_cached_output` 多页读取无 UTF-8 乱码且完整拼接等于原文；清理过期文件后调用显式返回 `ARTIFACT_EXPIRED`。
