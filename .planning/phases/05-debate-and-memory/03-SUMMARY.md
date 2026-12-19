# Ticket 03 个人记忆 MVP

## 变更摘要

- `006_personal_memory.sql` 新增四张 UUIDv7 表，保存分层记忆、追加式修订、整理游标与 Epoch 冻结快照。
- `memory_store.py`、`api.py` 和 `mcp_server.py` 提供记忆检索、编辑、确认和遗忘，接入请求回执、版本校验和 Profile 合并预览。确认新 Profile 后，原生效条目保留为候选，修订记录保留切换历史。
- `guardrails.py` 和 `agent.py` 注册 10 个读工具与 3 个写工具。纯读并行执行，含写批次按模型给出的调用顺序串行执行。
- `chat_store.py` 和 `service.py` 接入冻结快照、HTTP 修订通知、遗忘净化、Artifact 引用保护与 Dreaming。Dreaming 在数据库事务外调用模型，通过 Redis 单飞、PostgreSQL CAS 与失败退避保护增量整理。
- `test_copilot_p5_ticket03.py` 共 11 项集成测试。四个既有测试文件同步工具清单或迁移清单。

## 测试结果

- RED：`python -m pytest backend/tests/test_copilot_p5_ticket03.py -q` 初始两项测试均因记忆路由返回 404 而失败，见 `logs/p5_t03_red.log`。
- 首轮六文件 GREEN：使用 PostgreSQL 16.16、端口 6379 与 6380 的 Redis 7.4.11，以及 `COPILOT_TEST_REDIS_DB=14`。以下命令退出码 0，89 通过、0 失败、0 跳过，耗时 154.73 秒。

```powershell
python -m pytest backend/tests/test_copilot_p4_wave1.py backend/tests/test_copilot_p4_wave2.py backend/tests/test_copilot_p4_wave3.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket02.py backend/tests/test_copilot_p5_ticket03.py -q > logs/p5_t03_copilot.log 2>&1
```

- 复核修订：带用户原话来源的显式低风险 Core 或 Daily 偏好可自动确认，首个用户 Profile 通过预算校验后直接生效。短于 4 字符的遗忘内容继续以精确指纹拦截重建，写入、检索及投影中的子串过滤统一使用 4 字符门槛。使用相同 PG16 与双 Redis 配置运行 `python -m pytest backend/tests/test_copilot_p5_ticket03.py -q > logs/p5_t03_fix.log 2>&1`，退出码 0，11 通过、0 失败、0 跳过，耗时 22.24 秒。
- 真模型冒烟：从仓库根目录设置 `PYTHONPATH` 和 `DATABASE_URL`，运行 `python .scratch/p5_t03_real_smoke.py > logs/p5_t03_real_smoke.log 2>&1`，退出码 0。DeepSeek Flash 用 2.76 秒产出两条候选，消费到序号 4。确认 600519.SH 长期研究、遗忘 515880.SH 临时兴趣后，下一段的冻结快照只有一条 Core。真实聊天在 0.87 秒内复述了季度经营现金流跟踪计划，遗忘条目未出现在交接或回答中。
- 自检：`python -m compileall -q backend/copilot` 与 `git diff --check` 退出码均为 0。独立审查返回 PASS WITH MERGE CHECKLIST，本次修订落实两项低严重性观察，合入前的热记忆同步由协调者处理。

## Reference Source vs Our Implementation

| DeerFlow 源码切片 | 采用的设计 | 本票实现 |
| --- | --- | --- |
| `tools.py:31–185` | 运行时绑定作用域、持久化时判重 | `ToolExecutionContext` 注入身份，PG 回执和内容指纹在同一事务检查 |
| `manager.py:112–160` | 将检索、注入与写入冲突收口到存储边界 | 四张 PG 表记录版本、修订和快照，写操作返回明确的版本冲突 |
| `judging.py:30–98` | 按批组织待判断输入，校验模型输出后再接受 | 增量提取与累积摘要分开，事务外推理，PG CAS 成功后原子提交整理结果 |
