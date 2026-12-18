# 04-goals-and-background-tasks — Goals 长期委托、后台任务调度与主聊天运行控制

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`planned`
- **Blocked by**：`03-personal-memory-mvp`

## 必读文档指针

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L41–L44`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L29–L34`）、`docs/DATABASE.md`（`L12–L44`）

## 并行隔离边界

- **工作树 / 分支**：基线已合入 `03` 的 `main`；新分支 `feat/05-04-goals-background-tasks`
- **独占 / 共享文件**：PG 迁移 `007_goals_and_tasks.sql`（`copilot_uuidv7()` 主键）、`backend/copilot/goals.py`、`backend/copilot/task_runner.py`、主聊天 `RunRegistry` 取消与 `redis-lock` 并发保护

## What to build

落地 Muse 式的「长期目标（Goals）+ 非阻塞后台任务 + 可随时打断的主聊天控制」，并补齐任务幂等、超时熔断与零孤儿取消等生产细节：

1. **PG 迁移 `007_goals_and_tasks.sql`（统一 `copilot_uuidv7()` 主键）**：
   - `agent_goal`：`id`, `conversation_id`, `title`, `objective`, `status['active'|'paused'|'completed'|'cancelled']`, `schedule`, `notification_policy`, `source_entry_id`, `next_run_at`, `created_at`, `updated_at`；
   - `background_task`：`id`, `goal_id`, `conversation_id`, `task_type`, `trigger_type['once'|'schedule'|'event']`, `idempotency_key`（部分唯一索引防定时/事件重复触发）, `status['pending'|'running'|'completed'|'failed'|'cancelled']`, `input_json`, `result_json`, `error_text`, `attempts`, `max_attempts`, `timeout_seconds`, `created_at`, `started_at`, `finished_at`。
2. **Goals 工具与后台任务执行器**：
   - 主 Agent 工具：`goal_create`、`goal_update`、`goal_list` 与任务派发/查询/取消接口；活跃 `Goals` 简要索引自动接入新 Epoch 冻结快照（翻页不丢目标）；
   - 后台任务支持一次性研究、定时触发与事件触发，具备超时熔断、有限重试、完成回调与失败恢复，**主聊天流绝不被后台任务阻塞**；
   - 预留跨天人工审批类长任务的独立顶层持久化工作流边界（不污染无状态主图）。
3. **主聊天运行控制基础护栏**：
   - 引入进程内 `RunRegistry` + `redis-lock` 会话写锁（`409 SESSION_BUSY` 防同会话并发写乱）与 `POST /api/copilot/chat/cancel/{run_id}`（`202`/`200`/`404`），触发取消时立刻关上游流、保留半截已输出文本并落盘完整终态，区分浏览器刷新与显式取消。

## Acceptance criteria

- [ ] **场景 1（Goals 跨翻页持久与快照注入）**：通过工具或 API 创建/更新 Goal 后，经历 Epoch 翻页仍保留在新段活跃目标索引中；取消目标后立即停止后续调度。
- [ ] **场景 2（非阻塞后台任务与幂等/取消）**：派发耗时后台任务期间主聊天可正常并行响应；相同 `idempotency_key` 不重复执行；取消运行中任务后状态准确流转为 `cancelled` 且无僵尸状态；失败重试达上限后标记 `failed` 并可查原因。
- [ ] **场景 3（主聊天取消与互斥）**：流式生成中调用 `cancel/{run_id}` 立即中止且下一轮追问无协议报错；同会话并发流式提交返回 `409 SESSION_BUSY`，结束后锁自动释放。
