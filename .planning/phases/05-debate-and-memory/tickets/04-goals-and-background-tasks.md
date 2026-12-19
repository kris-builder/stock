# 04-goals-and-background-tasks — 目标、后台任务与中断恢复

- **Status**：`ready-for-agent`
- **Blocked by**：`03-personal-memory-mvp`
- **交付物**：阶段目录 `04-SUMMARY.md` 与独立复核 `04-VERIFICATION.md`，分别记录实测、未验项和审查结论。

## 必读文档指针

- `docs/specs/0006-agent-runtime-resilience.md` L41–44
- `docs/ARCHITECTURE.md` L13–18、L34–49
- `docs/DATABASE.md` L12–22、L36–49
- `docs/ENGINEERING.md` L17–29、L79–85

## 并行隔离边界

- 前置交付可用后，在独立工作树 `../stock-p5-04` 使用分支 `feat/p5-04-goals-and-background-tasks`。测试 API / Web 默认端口 8104 / 5204，使用独立测试 schema 和隔离 Redis，端口允许覆盖。
- PG 迁移 `007_goals_and_tasks.sql`，新主键使用 copilot_uuidv7()。本票负责通用任务、目标、对话运行控制和任务事件，研究侧仅通过任务接口接入。

## What to build

用户创建一次性任务或长期目标，在任务执行中仍能聊天。取消与崩溃后可以继续下一轮。

1. 支持 goal_create / goal_update / goal_list 与 HTTP 管理。目标有 active、paused、completed、cancelled，保存来源、时间表、授权范围、通知偏好和版本。翻页注入有效目标简表，实时读取校正段内变化。暂停、取消阻止再次派发。
2. 通用任务支持无目标的一次性运行、定时和事件触发。统一使用 /api/copilot 前缀，提供 POST /tasks、GET /tasks/{id} 与 POST /tasks/{id}/cancel。保存 owner、发起渠道、目标和会话可选关联、载荷摘要、状态、阶段、进度、错误、重试次数、心跳、租约版本、取消请求及结果引用。提供处理器接入点，用只读简报任务跑通，不在本票实现研究工具。
3. pending → running → succeeded / failed / cancelled。按用户和幂等键唯一登记，原子领取，续租超时后有限重试，超过上限写明原因。处理器按阶段检查取消，提交时核验租约代次与状态，防止旧执行者迟到覆盖。终态回调可重投，消费端按任务去重。网络调用期间不持 PG 事务。
4. 同一主窗并发写返回 409 SESSION_BUSY。POST /api/copilot/chat/cancel/{run_id} 对有效请求返回 202，已结束 200，不可见 404。主动停止关闭上游并保留已验证片段，刷新不等于取消独立任务。启动、定期及新轮次进入前，在会话锁内核对执行者和持久租约，对确认失活的未闭合轮追加唯一 turn_failed。旧数据无租约时结合最后活动时间与存活检查，禁止直接扫掉全部未闭合轮次。
5. 超时、重试、并发、心跳和租约可配。服务端校验所有资源归属。仅预留跨天审批工作流接入点，日常主图保持无状态。

## Acceptance criteria

- [ ] 同请求重试只产生一个任务，异参 409。并行抢占、旧执行者迟到和取消撞上成功时，仅一个终态、一次有效回调。其他用户读或取消返回同构 404。
- [ ] 任务运行时主聊天仍能正常回复。显式取消、关页重开、同会话双发各自行为正确，后台任务可查询。目标跨段保留，暂停后事件不派发。
- [ ] 复现遗留未闭合轮接三轮已完成对话，模拟进程重启并清理失效租约。仅追加一条终态，Dreaming 水位继续推进，压低预算后能翻页。重复恢复不重复写入，仍在心跳的轮次不受影响。
- [ ] 验证空库与 006 升级、双 Redis、重试耗尽、断网和进程重启。保留既有消息、用量与取消协议回归。
