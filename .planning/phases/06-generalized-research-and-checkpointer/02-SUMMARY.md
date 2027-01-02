# Phase 6A-2 双图 PostgreSQL 检查点

## 实现与边界

- 按 Spec 0007 §2.3 实现双图状态持久化。依赖 langgraph-checkpoint-postgres>=2,<4，本机核实版本 3.3.0，异步方法继承自 BaseCheckpointSaver。五个异步入口通过 asyncio.to_thread 复用同步 PostgresSaver。写入取消时等待已提交给线程的操作结束，再执行清理。
- 同一 PG16 独立连接池，public 对应 langgraph_ckpt，可用 COPILOT_CHECKPOINT_SCHEMA 指定独立的 *_ckpt。其他业务 schema 按名称派生隔离的兄弟 schema。初始化加咨询锁，服务关闭时释放连接池。数据库账号需有创建 schema 权限。
- 主聊以 chat:<turn_id> 隔离，调用次数、指纹、循环警告、预算、用量、重试、遮罩及校准由 State 传递。正常结束与中途断流均清理检查点。UI、历史与 Dreaming 仍只读 chat_entry。仅提供公司名称时不再用当前选中标的过滤其他引用。
- 研究按 research:<task_id> 同步落盘，State 只保存轻量任务字段、问题、轮次、反思、已执行步骤和剩余步数。恢复时用 steps_json 补齐已提交的取证步骤，沿用任务租约和发布事务。已有报告直接返回，未完成节点用空输入续跑，成功后保留研究检查点。
- 按票据白名单未修改前端、记忆、迁移、STATE 或规格。研究任务仍受既有总时限和重试次数限制，进程硬退出无法执行主聊 finally，可能留下临时检查点。

## 验证结果

- Windows 本机 PG 16.16，票据指定 py_compile、ruff check、git diff --check 通过。定向 pytest 37 项通过（新增 5 项，已有 32 项），耗时 10.89 秒。
- 核实业务核心表 14 张（另有迁移记录表），独立检查点表 4 张。主聊逐 token 输出、状态 JSON 序列化、单份业务消息、正常与断流清理均通过。
- 在 reflect 入口注入异常，另一服务实例回收任务并取得新租约，实际顺序为 gather → reflect（中断）→ reflect → report。相同任务再次执行后仍为 1 个取证步骤、1 份报告。此测试模拟服务重启，未实际断电。
- 真实本地缓存经 HTTP TestClient 冒烟，600519.SH 和 512890.SH 各 30 条日线，截至 2026-12-15。主聊 HTTP 200，116 毫秒返回 2 条引用，结束后查不到该轮检查点。未调用外部模型。
- 未跑全量后端、Linux CI 或独立复审，交由协调者安排。
