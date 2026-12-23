# 03b 记忆修改建议与生效记忆分离

## 变更摘要

Agent 更正独立写入关联候选。原值持续可检索，Profile 和 Core 按 Epoch 冻结，Daily 按需召回。确认在 owner 事务锁内校验双版本并追加 confirm / apply 审计。拒绝不写墓碑，遗忘原行联动拒绝待审候选。HTTP 复用服务端身份，拒绝支持幂等重试。终态提案退出检索、实时通知和产物保护范围。

007b 仅扩展约束、索引和只读巡检。001–007 未改。Wave 1、Wave 2、01R、04 保留完整迁移顺序断言并追加 007b。复用既有 psycopg、UUIDv7、事务锁和修订记录，无新增外部框架。

## 测试结果

在隔离工作树根目录使用 PowerShell，PostgreSQL 16.16 与双 Redis。测试夹具使用临时 schema 和测试 Redis 库。命令按下列环境执行。

```powershell
$env:DATABASE_URL='postgresql://copilot:copilot@127.0.0.1:5432/copilot'; $env:REDIS_URL='redis://127.0.0.1:6379/0'; $env:REDIS_LOCK_URL='redis://127.0.0.1:6380/0';
python -m pytest -q backend/tests/test_copilot_p5_ticket03b.py > logs/03b-red.log 2>&1
python -m pytest -q backend/tests/test_copilot_p5_ticket03b.py -s > logs/03b-target.log 2>&1
python -m pytest -q backend/tests/test_copilot_p5_ticket03b.py backend/tests/test_copilot_p5_ticket03.py backend/tests/test_copilot_p5_ticket04.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket02.py backend/tests/test_copilot_p4_wave1.py backend/tests/test_copilot_p4_wave2.py backend/tests/test_copilot_p4_wave3.py > logs/03b-regression.log 2>&1
python -m pytest -q backend/tests/test_copilot_p5_ticket03b.py -k "reject_and_forget or standalone_profile" > logs/03b-edge-red.log 2>&1
python -m pytest -q backend/tests/test_copilot_p5_ticket03b.py -s > logs/03b-final.log 2>&1
```

| 日志 | 退出码 | 实测结果 |
| --- | --- | --- |
| logs/03b-red.log | 1 | 实现前 6 项失败，覆盖原行降级、并发、拒绝与归属 |
| logs/03b-target.log | 0 | 8 项通过，18.71 秒 |
| logs/03b-regression.log | 0 | 八文件 124 项通过，216.60 秒，零跳过 |
| logs/03b-edge-red.log | 1 | 1 通过，1 失败，7 未选。已遗忘行拒绝操作返回 409 但错误码不符 |
| logs/03b-final.log | 0 | 修正拒绝错误码并增加独立画像替换覆盖后 9 项通过，19.40 秒，零跳过。此后未重跑其他七文件 |

## 真实 PostgreSQL 恢复冒烟

test_upgrade_and_cli 通过 sys.executable 启动独立 CLI 子进程，将 DATABASE_URL 替换为夹具生成的连接串，search_path 为 copilot_test_c9e9ac87a16c4b9698c9ce6b22c21acb,public。先建 001–007 并植入 confirmed v1 被 Agent 原地降级为 candidate v2 的样本。007b NOTICE 命中 1 行，迁移与诊断后原行及两条修订不变。以下命令各退出 0，输出见 logs/03b-final.log。夹具已清理临时 schema。

```powershell
python -m backend.copilot.memory_recovery --dry-run
python -m backend.copilot.memory_recovery --apply
python -m backend.copilot.memory_recovery --apply
python -m backend.copilot.memory_recovery --dry-run
```

依次检出 1 条、拆分 1 条、0 条、0 条。原 ID 恢复 original v3，独立 proposal v1 绑定原 ID 与版本 3，审计为 create → update → confirm → create。未对实际用户历史执行恢复。输出含原文，运维需在受控终端核对，遇冲突整批回滚。

## 文档与交付检查

以下命令均退出 0，STATE 共 33 行。独立异构审查、远程 CI 与合入另行安排。

```powershell
node scripts/sync-doc-toc.mjs > logs/03b-toc.log 2>&1
node scripts/sync-doc-toc.mjs --check > logs/03b-check.log 2>&1
git diff --check
git diff --cached --check
```
