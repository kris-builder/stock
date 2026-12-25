# Ticket 04 目标与后台运行控制

基于 `c9fc4df` 的隔离分支 `feat/p5-04-goals-and-background-tasks`。用户可保存和授权目标、独立运行收盘简报、回读产物及取消聊天。应用从环境创建服务时自动启动任务轮询和聊天恢复。测试注入的服务由调用方显式启动工作线程。

## 实现文件

- `backend/copilot/migrations/007_goals_and_tasks.sql` 新建 9 表，全部以 UUIDv7 为主键。owner_goal_seq 另外唯一约束 owner_id。chat_run_lease 的 run_id 直接作为主键。重复历史终态会中止迁移并列明冲突。
- `backend/copilot/goals.py`、`memory_store.py`、`chat_store.py` 管理用户授权、目标修订序号、同基线快照及增量、会话隔离与写入复核。默认用户沿用原会话标识，其他用户在内部用 owner 摘要隔离历史。
- `backend/copilot/tasks.py`、`service.py`、`backend/app.py` 实现四种派发入口、调度补跑、执行槽、租约、重试、Outbox、回执及简报产物保护。复用 ArtifactStore 的 provider 接口。ApprovalWorkflowSeam 仅定义协议。
- `backend/copilot/runs.py`、`agent.py`、`api.py`、`guardrails.py`、`mcp_server.py` 接入用户身份、目标和任务工具、原子开轮、显式取消、断流与恢复。生产 SDK 使用每次调用独占的连接；共享客户端仅关闭已返回的流。
- `pyproject.toml` 固定 croniter 8.0.1。`backend/tests/test_copilot_p5_ticket04.py` 覆盖新契约，`test_copilot_p5_ticket01r.py`、`test_copilot_p4_wave1.py`、`test_copilot_p4_wave2.py`、`test_copilot_p4_wave3.py` 同步版本和工具清单。`scripts/smoke_p5_04.py` 验证真实简报及新进程查询。
- `docs/DATABASE.md`、`.planning/STATE.md`、本总结及独立复核 `04-VERIFICATION.md`。历史迁移、主图持久化方式、记忆修改机制和个股研究均未变更。

## 测试结果

在工作树根目录使用 Python 3.11.9，DATABASE_URL 指向本地 127.0.0.1:5432/copilot，按用例创建并回收独立 schema。REDIS_URL 和 REDIS_LOCK_URL 分别指向 6379/0、6380/0，Wave 1 夹具设置 COPILOT_TEST_REDIS_DB=14。补测独立进程用 DB 15，避免与主回归争用。日志仅在本地 logs/，未入库。

| 命令 | 退出码和结果 |
| --- | --- |
| `python -m pip install croniter==8.0.1 > logs/04-install.log 2>&1` | 0，安装成功 |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket04.py > logs/04-red.log 2>&1` | 2，红灯，get_owner_id 尚未实现 |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket04.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket02.py backend/tests/test_copilot_p5_ticket03.py backend/tests/test_copilot_p4_wave1.py > logs/04-first.log 2>&1` | 1，70 通过，1 失败。两组测试同时操作 DB 14 时 Wave 1 缓存来源断言失败，后续串行复跑通过 |
| `python -m pytest -vs backend/tests/test_copilot_p5_ticket04.py > logs/04-edge.log 2>&1` | 0，早期 8 通过 |
| `python -m pytest -vs backend/tests/test_copilot_p5_ticket04.py -k "remote or legacy or stuck" > logs/04-cancel.log 2>&1` | 0，4 通过 |
| `python -m pytest -vs backend/tests/test_copilot_p5_ticket04.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket02.py backend/tests/test_copilot_p5_ticket03.py backend/tests/test_copilot_p4_wave1.py > logs/04-regression.log 2>&1` | 0，84 通过 |
| `python -m pytest -vs backend/tests/test_copilot_p5_ticket04.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket02.py backend/tests/test_copilot_p5_ticket03.py backend/tests/test_copilot_p4_wave1.py backend/tests/test_copilot_p4_wave2.py::test_migration_blank_database_and_retry backend/tests/test_copilot_p4_wave2.py::test_migration_upgrades_existing_rows > logs/04-final.log 2>&1` | 0，89 通过，0 跳过，173.71 秒 |
| `python -m pytest -vs backend/tests/test_copilot_p5_ticket04.py -k sdk_blocked_socket > logs/04-process.log 2>&1` | 0，2 通过，包含子进程首次导入模块 |
| `python -m pytest -vs backend/tests/test_copilot_p5_ticket04.py -k sdk_blocked_socket > logs/04-process-warm.log 2>&1` | 0，2 通过，先加载模块后再计时，替代前一版同进程双注册表测试 |
| `python -m pytest -q backend/tests/test_copilot_p4_wave3.py::test_mcp_five_tools_discovery_execution_and_truncation > logs/04-tools.log 2>&1` | 0，1 通过，两个 Redis URL 显式使用 /15 |
| `python -m scripts.smoke_p5_04 > logs/04-smoke.log 2>&1` | 1，首次统计查询 day 别名语法错误，补 AS 后重跑 |
| `python -m scripts.smoke_p5_04 > logs/04-smoke2.log 2>&1` | 0，实际简报与新进程回读成功 |
| `python -m scripts.smoke_p5_04 > logs/04-smoke-final.log 2>&1` | 0，最终代码重跑通过 |
| `node scripts/sync-doc-toc.mjs`、`node scripts/sync-doc-toc.mjs --check > logs/04-toc.log 2>&1` | 均为 0，目录一致 |
| `ruff check backend/copilot/tasks.py backend/copilot/goals.py backend/copilot/runs.py backend/tests/test_copilot_p5_ticket04.py scripts/smoke_p5_04.py --output-format concise`、`git diff --check` | 均为 0 |

## 取消与真实简报

真实 PostgreSQL，A 进程运行官方 SDK 并连接本地阻塞 HTTP 服务，B 进程调用独立 RunRegistry 写取消。各时间从发出请求起累计，单位毫秒。受理取 B 进程数据库提交返回，停止输出取 SSE 迭代结束，资源释放取服务器观察到 TCP 断开，因此释放可能早于迭代结束。每种情形一次采样，轮询相位影响结果。

| 状态 | 取消受理 | 停止输出 | 资源释放 |
| --- | ---: | ---: | ---: |
| 已加载，等待响应头 | 21.32 | 942.36 | 924.09 |
| 已加载，流中 | 23.41 | 114.84 | 96.79 |
| 含首次导入，等待响应头 | 3957.34 | 4973.83 | 4957.54 |
| 含首次导入，流中 | 3913.78 | 4135.71 | 4117.90 |

隔离 schema 从 public 只读复制 1 个真实自选、120 条行情和同步状态。最新交易日 2026-12-15，简报异动 0 条。进程 35924 从派发到查询成功 70.4 ms。关闭服务后另起进程 36344 回读任务 `01a2a1e3-2118-7ed6-b6f4-8210d7209253` 及外置产物，状态 succeeded，日期和条数一致。脚本随后清理临时 schema。该数据来自本地真实缓存，无当日在线刷新。最终代码复跑 69.2 ms，进程 40280 派发，进程 30388 回读 `01a2a1eb-84ff-7cc8-aee2-4fdd5e551c02`，状态 succeeded，日期、自选及异动条数一致。

## DeerFlow/Pi 原版源码与本地实现差异自查表

| 参考源码 | 复用的行为 | 本地差异 |
| --- | --- | --- |
| DeerFlow 18113de，config/run_ownership_config.py、persistence/migrations/versions/0004_run_ownership.py | 租约、按三分之一周期续租、活动执行唯一 | PG 事务锁与 Redis 令牌互斥，硬截止独立于续租。历史冲突中止迁移 |
| 同版本 scheduler/schedules.py | croniter、时区和固定时间 fold=1 跳过 | 上海默认，错过周期只补最近一次，交易日由本地自选行情冻结 |
| 同版本 persistence/migrations/versions/0010_run_cancel_request.py、persistence/scheduled_task_runs/finalization.py | 持久取消请求和统一终结 | 主聊终态与租约一起提交，任务使用租约代次、事件和本地回执保证有效消费一次 |
| Pi 2411087，packages/coding-agent/src/core/session-manager.ts L579、L1218–1255 | 追加日志及上下文投影 | 继续使用 PG chat_entry 的线性会话序号与逻辑 Epoch，未引入 JSONL 分叉树 |

## 验证边界

独立复核 APPROVED，初审六项已关闭。未验证外部模型网络、真实代理断连、线上多机持续负载或远程 CI。额外注入的共享 HTTP 客户端等待响应头时仍依赖 httpx 超时。模拟崩溃以事务异常、过期租约和消费后未标记状态注入，未对数据库进程执行强杀。自选列表仍属于本地单人应用，未开放共享部署。
