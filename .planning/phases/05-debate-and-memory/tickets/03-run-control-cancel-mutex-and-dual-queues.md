# 03-run-control-cancel-mutex-and-dual-queues — 运行取消、同会话并发互斥与 Pi 双队列

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`02-projection-resilience-masking-and-artifacts`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L106–L147`、`L148–L165`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，重点切片 `L17–L29`、`L79–L85`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L29–L40`）、`docs/DATABASE.md`（`L38–L43`）

## 并行隔离边界

- **工作树 / 分支**：基线已合入 `02` 的 `main`；新分支 `feat/05-03-run-control-cancel-queues`
- **独占 / 共享文件**：独占活跃运行注册表（`RunRegistry`）、会话级 `redis-lock` 互斥封装、`cancel` / `steer` / `follow-up` HTTP 端点与双层运行循环改造
- **端口 / 测试库隔离**：使用独立临时 PG schema 与独立 Redis DB 索引，避免并发锁键与其他测试冲突

## What to build

将 Pi Agent 的双层事件循环、双队列与 `AbortSignal` 零孤儿取消机制落地到 FastAPI + LangGraph + `redis-lock` 后端运行时：

1. **同会话并发互斥（防 `PostgresSaver` Double-Texting）**：
   - 使用独立 `redis-lock` 实例按 `lock:copilot:session:{conversation_id}` 获取互斥锁（租期 `COPILOT_SESSION_LOCK_TTL_SECONDS=180`，释放校验所有权）并结合进程内 `RunRegistry` 追踪活跃 `run_id`。
   - 同 `conversation_id` 已有活跃运行时，新的 `POST /api/copilot/chat/stream` 立即返回 `409 Conflict`（错误码 `SESSION_BUSY`，`details` 含 `active_run_id`）；运行结束、异常或取消时 `finally` 必然释放锁与注册表。
2. **全链路优雅取消与源头零孤儿（严格照抄 Pi `#9986`）**：
   - 新增 `POST /api/copilot/chat/cancel/{run_id}`（活跃中返回 `202`，已结束/已取消幂等返回 `200`，未知返回 `404`），同时监听 FastAPI SSE 客户端断连自动触发同一取消信号。
   - 流式输出中取消立即关闭上游 HTTP 流、保留已流出文本、归档为 `cancelled` 状态并推送 `run_cancelled` + `done`；工具准备/执行中取消跳过未启动工具，并强制为每个未执行 `tool_call_id` 补写中止状态 `tool` 消息，源头不留悬空调用。
3. **Pi 双队列与双层循环**：
   - 活跃 Run 维护 `steering_queue` 与 `follow_up_queue`（默认 `COPILOT_QUEUE_MODE=one-at-a-time`，可配 `all`）。
   - 新增 `POST /api/copilot/chat/{run_id}/steer` 与 `POST /api/copilot/chat/{run_id}/follow-up`（活跃入队返回 `202`，未知返回 `404`，已结束返回 `409`）。
   - 内层在每批工具全部写完 `tool` 消息后的安全边界消费 `steering_queue`（推送 `steer_applied` 并继续推理）；外层在当前回答与 `card` 完成后、最终 `done` 前消费 `follow_up_queue`（同流推送 `turn_start` 标注 `trigger: "follow_up"` 并重置本轮步数配额续跑，直至双队列清空再发 `done`）。

## Acceptance criteria

- [ ] **场景 1（同会话并发互斥与释放恢复）**：同一 `conversation_id` 并发发起第二个流式请求返回 `409 (SESSION_BUSY)` 且携带 `active_run_id`；不同 `conversation_id` 并发不受阻塞；首个运行结束后锁正确释放，新请求恢复正常。
- [ ] **场景 2（流式与工具阶段优雅取消零孤儿）**：分别在 LLM 流式输出中与多工具执行中触发 `cancel/{run_id}`，验证立刻停止输出、收到 `run_cancelled` 与 `done`、保留半截已输出文本、所有未执行 `tool_calls` 均补齐中止 `tool` 消息，且紧接着发起下一轮提问不触发 400；重复调用取消接口幂等返回 `200`。
- [ ] **场景 3（运行中 `steer` 插话纠偏）**：在工具执行期间向活跃 `run_id` 提交 `steer`，验证工具批次全部落完 `tool` 消息后立即注入插话内容、发射 `steer_applied` 事件并影响后续回答（不插队破坏 `assistant -> tool` 顺序）。
- [ ] **场景 4（`follow-up` 排队续问与错误边界）**：运行中提交 `follow-up`，验证首问完整输出正文与 `card` 后自动发射 `turn_start (trigger="follow_up")` 并在同一 SSE 流中完成第二问与第二张 `card` 后再发 `done`；对已结束/不存在 `run_id` 调用 `steer` 或 `follow-up` 正确返回 `409` / `404`。
