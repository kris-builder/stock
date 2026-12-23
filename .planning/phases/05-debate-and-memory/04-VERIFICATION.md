# Ticket 04 独立复核

**返修结论为 APPROVED**。按当前隔离工作树复核，初审 3 项 High、3 项 Medium 均已关闭。该结论仅覆盖代码审查，合入仍需满足仓库其他门禁。

| 初审问题 | 返修证据 |
| --- | --- |
| 同名会话隔离 | chat_store.py L367–369 将直接入口也映射到 owner 专属会话，api.py L260–265 拒绝非默认用户调用旧 Dreaming 入口。快照测试补查完整投影。 |
| 领取与撤权竞争 | tasks.py L291–318 先锁目标并复核授权及范围，再锁任务。test_goal_lock_and_noop 覆盖暂停事务提交前后。 |
| 首包前关流 | agent.py L210–247 为本次请求独占的 HTTP 连接绑定 socket 中断；共享客户端只关闭已返回的流。SDK 本地阻塞服务在等待响应头和流中均实测释放连接。 |
| 行锁顺序 | goals.py L201–241、tasks.py L130–135 在关联任务变更后、提交前复核聊天租约，失效时事务整体回滚。 |
| 重复通知 | goals.py L162–170 对无变化的补丁直接返回已有版本，保留幂等回执。 |
| 远程恢复后残留 | runs.py L154–162 心跳失权后清理本地注册，test_recovery_on_service_start_and_before_new_turn 覆盖跨注册表回收。 |

审查人执行 git diff --check 退出 0。未独立重跑测试。已读开发者日志 logs/04-regression.log 的 84 项通过记录及 logs/04-final.log 中 Ticket 04 的 18 项通过记录。后者的其他回归仍在执行，最终结果以开发者总结为准。logs/04-smoke2.log 记录真实自选 1 项、行情 120 条、交易日 2026-12-15、异动 0 项、70.4 ms，新进程回读 succeeded。SDK 测试使用本地 HTTP 服务，未验证外部模型网络或注入共享客户端等待响应头时的主动关流，后者仍受超时约束。

## 初审记录（已关闭）
**初审结论为 CHANGES_REQUESTED**。审查对象为 feat/p5-04-goals-and-background-tasks 工作树相对 c9fc4df 的改动，含未跟踪实现文件。按票据及 Spec 0006 L41–44 静态核对，未独立运行测试。以下行号为初审版本。

| 等级 | 位置 | 复现与修复要求 |
| --- | --- | --- |
| High | backend/copilot/chat_store.py L361–402、backend/tests/test_copilot_p5_ticket04.py L92–113 | 直接以 a、b 两个 owner 调用同名 begin_turn，虽然快照隔离，_epoch 仍按同一 conversation_id 回放前者写入的目标变更。直接入口也需隔离历史并对全量模型输入作负断言。后台 Dreaming 入口同样需要防止使用原始会话名读取其他用户数据。 |
| High | backend/copilot/tasks.py L283–304 | 领取只锁 t，授权所在的 g 可在领取查询期间被暂停或撤权，旧快照仍可启动任务。先锁所属目标，复核授权后再抢任务，并验证与暂停并发的顺序。 |
| High | backend/copilot/agent.py L217–225、L634–640 | SDK 返回响应头前只绑定同步生成器的 close，正在执行的生成器跨线程 close 会抛 ValueError。应验证真实 SDK 等待响应头及流中两种状态下的资源释放，隔离其他请求。 |
| Medium | backend/copilot/goals.py L152–199、backend/copilot/tasks.py L122–127 | Agent 取消目标时先锁聊天租约再更新关联任务，违反目标行、任务行、租约行的固定锁序。应在事务最终提交前复核聊天执行权，失效整体回滚。 |
| Medium | backend/copilot/goals.py L158–210 | 只提交 expected_version 或完全相同的状态也生成 revision，触发无语义变更的通知。拒绝空更改或原样返回。 |
| Medium | backend/copilot/runs.py L143–169、L195–203 | 其他进程先恢复后，本地心跳发现已终止，finalize 提前返回，local 残留本轮控制对象。退出时需清理。 |

007 已包含 UUIDv7 主键、历史冲突中止、目标快照唯一键及聊天终态唯一索引。STATE 与 DATABASE 已同步。需返修后按最终差异与实测证据复核。
