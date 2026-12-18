# Phase 5 新对话交接单（HANDOFF）

> 本文件用于开启干净新对话无缝推进 **Phase 5 Wave 1 编码执行**（新对话同时自动加载已更新的全局 `~/.gemini/config/GEMINI.md`）。启动请按顺序读取：`AGENTS.md` → `.planning/STATE.md` → `docs/specs/0006-agent-runtime-resilience.md` → 本文件及当前待办票据。

## 1. 当前基线与已完成前置工作

- **主干基线**：`main` 包含 Phase 4 全部交付（PR #18/#19/#20/#21）与最新文档基线；本次仅落盘规划与规格文档，**尚未修改任何业务代码**。
- **Lesson 2 源码共研**：已完成（覆盖 `Pi` `agent-loop.ts`/`agent.ts`、`DeerFlow` `dangling_tool_call_middleware`/`dynamic_context_middleware`/`TOOL_OUTPUT_PERSISTENCE`、`LangGraph PostgresSaver`、`Hermes` 分层记忆与财搭子分角色对比）。
- **已冻结规格与 4 行签字卡**：[docs/specs/0006-agent-runtime-resilience.md](../../../docs/specs/0006-agent-runtime-resilience.md) 已置为 `Approved`，核心决策全部拍板锁定：
  1. 保留现有双 Redis（`redis-cache` + `redis-lock`）不返工；超长工具输出（>20KB）改落**本地持久化文件卷 `ArtifactStore`**（SHA-256 寻址，严禁 `/tmp`），通过 `read_cached_output` 分页回读。
  2. 严格照抄 Pi（`finish_reason == "length"` 整批工具禁执行、取消后按 `#9986` 为未执行工具补写中止结果、内层 `steer` / 外层 `follow-up` 双队列）与 DeerFlow（只读投影层断流孤儿双修 + 坏参数限长 500 字符 + 首轮冻结日期），并废除 `_normalize_tool_call` 坏 JSON 静默降级 `{}`。
  3. 落地 **P3 改进版：单表 Append-Only 事件日志 `chat_entry` + 无状态 `LangGraph 1.x` 主图 + 单主 Agent 无限滚动（`3C`）+ 预算驱动无感翻页（`>=60K` OR `idle>=4h & >=20K`）+ 冻结单轮时间戳与 DeepSeek `reasoning_content` 协议保真 + 新版确定性 Structured Handoff**，为 Wave 3 独立持久化审批工作流、异步冷记忆与多空辩论子图预留干净接缝。
  4. K 线 `raw + adjust_factor` / 15:35 窗口、ETF 持仓落 PG、EOD 日报快照落 PG 与 `halfvec`/中文分词已登记至 `.planning/ROADMAP.md` Wave 2 顺手消化，不打断 Wave 1 主线。

## 2. 已拆分的 Wave 1 切片票据（严格串行：`01R → 02 → 03 → 04`）

全部票据位于 `.planning/phases/05-debate-and-memory/tickets/`，状态均为 `ready-for-agent`：

1. `01-postgres-saver-personas-and-silent-epoch.md`（Ticket 01R，`Blocked by: None`）：升级 `langgraph>=1.0,<2` + `psycopg-pool`、PG 迁移 `005` 单权威表 `chat_entry`、无状态主图上下文构建器（冻结时间戳 / `reasoning_content` 保真 / 预算驱动翻页 / Structured Handoff / `usage_json` 埋点）与 `before_seq` 游标分页历史接口。
2. `02-projection-resilience-masking-and-artifacts.md`（`Blocked by: 01`）：`finish_reason="length"` 与坏 JSON 拦截、只读投影层（断流孤儿双修 / 取消固定 10 轮掩码改为预算紧急掩码）、分级外置 `ArtifactStore`（`>20KB` 外置 + `1KB-20KB` 靠 `entry_id` 回读 + 财报结构化预览）与 `read_cached_output`。
3. `03-run-control-cancel-mutex-and-dual-queues.md`（`Blocked by: 02`）：`RunRegistry` + `redis-lock` `409` 并发互斥、全链路优雅取消（零孤儿）、Pi `steer` / `follow-up` 双队列。
4. `04-workbench-runtime-ui-and-e2e-smoke.md`（`Blocked by: 03`）：前端单主窗 `before_seq` 无限流 + 场景快捷胶囊 / 停止生成 / 插话与续问联动 + Vitest + 真实标的（`515880` / `600519`）与真实 DeepSeek 全链路 5 大指标冒烟。

## 3. 新会话第一步

1. 先核实本地 Docker Compose（`postgres` `5432`、`redis` `6379`、`redis-lock` `6380`）健康运行。
2. 切新分支 `feat/05-01-postgres-saver-personas-epoch`，严格按 TDD 红绿闭环推进 **Ticket `01`**；每票完成后执行独立审查与 `SUMMARY.md` / `VERIFICATION.md` 闭环，再按序推进下一票。
