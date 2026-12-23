# Ticket 04 独立复核报告（Gemini Helium 只读审查）

- **审查模型**：`antigravity / gemini-helium`（`thought_level=medium`，异构独立只读审查）
- **审查对象**：工作树 `E:\stockagent\stock-p5-04`，分支 `feat/p5-04-goals-and-background-tasks`（`git diff main..HEAD`，相对基线 `545624e`）
- **终审结论**：**`PASS WITH MERGE CHECKLIST`**（**0 High / 0 Medium 阻塞项**；已由 Orchestrator 将本异构审查记录替换原开发线程自写版本并执行集中全量验证）

## 审查发现（仅 Low 非阻塞项）

| 级别 | 位置 | 依据与说明 |
| --- | --- | --- |
| Low | `backend/copilot/runs.py:266-282` | `recover()` 每次巡检先拉取未闭合无租约 `user_message` 并在 `finalize_chat_run()` 内过滤 24h / 60s 阈值；正确性完好（且保住 01R 5h 回归），后续可将阈值下推至候选 SQL 进一步降低扫描频次。 |
| Low | `backend/copilot/tasks.py:230-235` | `Tasks.read()` 对只读查询（`GET /tasks/{id}`、`/callbacks`、`/artifact`）也带 `FOR UPDATE`；隔离性安全，后续可仅在 `cancel` / `redrive` 写路径加行锁。 |
| Low | `backend/copilot/agent.py:210-247` | 生产 `_DeepSeekChatClient` 独占连接在首包前可经 `sock.shutdown(SHUT_RDWR)` 立即释放且不关共享客户端；测试注入共享 `_http_client` 时仅绑定 `stream.close`，首包前受 `httpx` 超时约束（已在 `04-SUMMARY.md` 诚实声明）。 |

## 核心核查结论

1. **严禁触碰清单**：`001`–`006` 迁移未改动；未捆绑「记忆修改建议与生效记忆分离」重构；未提前引入 `stock_research`；主聊天 LangGraph 保持无状态（`ApprovalWorkflowSeam` 仅为 `Protocol`）。
2. **数据模型与迁移（`007_goals_and_tasks.sql`）**：9 张新表全部采用 `UUID PRIMARY KEY DEFAULT copilot_uuidv7()`；创建 `chat_entry` 唯一终态索引前通过 `DO $$` 预检历史冲突并中止，不自动删改数据；`epoch_memory_snapshot` 唯一键升级为 `(owner_id, conversation_id, epoch_seq)`。
3. **授权边界与多 Owner 隔离**：Agent 工具 Schema（`mcp_server.py` / `guardrails.py` / `goals.py`）不暴露 `auth_scope`、`owner_id`、`conversation_id`，模型不可自授或抬高授权；非默认用户经 `conversation_for()` 在 `runs.py`、`chat_store.py` 与 `api.py` 严格隔离；跨用户读/改/取消/回调/产物均返回同构 `404`。
4. **并发、锁序与执行权**：全局锁顺序（`copilot:memory` → `copilot:goal` → `copilot:conv` → `copilot_goal` → `background_task` → `chat_run_lease`）全路径一致；外部 IO 均在 PG 事务外执行；`begin_turn_with_lease` 前移 UUIDv7 `run_id`、先判 `DUPLICATE_REQUEST` 再判 `SESSION_BUSY` 并同事务提交；中段工具/记忆/目标写操作均复核有效租约；先占本地 `BoundedSemaphore` 槽位再 `SKIP LOCKED` 领取；`execution_deadline_at` 不可被心跳延长且到期禁提交。
5. **跨进程取消、恢复与 Outbox**：跨进程取消写 PG `cancel_requested_at` 并按间隔轮询触发本轮关流钩子；取消优先于重试、成功优先于取消（返回 `200`）；`RunRegistry` 不永久否决 PG 失活恢复；全部任务终态同事务写 `task_event` + `task_callback_outbox`，Outbox 支持 `SKIP LOCKED` 领取、`task_callback_receipt` 消费去重与死信 `redrive`；任务外置产物受 `ArtifactStore` 保护并可按 owner 回读。
6. **回归测试与文档同步**：既有测试仅补齐 `007` 迁移与 4 个新工具名称，无削弱断言；`.planning/STATE.md` 共 33 行（`<= 100`）；`docs/DATABASE.md` 目录同步校验通过。
