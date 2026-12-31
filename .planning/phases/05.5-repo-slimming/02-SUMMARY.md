# 02-SUMMARY — 单进程缓存与命名锁

- **关联子票**：`tickets/02-zero-redis-local-runtime.md`
- **分支 / 实现提交**：`refactor/w1b-zero-redis` / `bb5c2c0ae3d7453d9657a9ef876898f2fc141ce5`
- **交付状态**：`dev-complete`

## 1. 变更文件清单

本地运行只需配置 PostgreSQL 的 `DATABASE_URL`。行情内存命中的来源标识改为 `local_cache`，持久化命中仍为 `postgres_cache`。共 35 个实现、配置与测试文件，另附本总结。

- `backend/copilot/local_runtime.py` 新增基于单调时钟的缓存与命名租约。缓存批量操作在同一把可重入锁下执行，行情哈希保留最长有效期。等待者按租约到期与等待上限中较早的时刻醒来，释放时通知等待者，过期或不匹配的令牌不能续租或释放新租约。
- `backend/copilot/{service,runs,api,research_graph}.py` 改用可注入的缓存和锁，移除连接配置、Lua 脚本及专属异常。聊天持久化租约、跨进程取消与恢复仍走 PostgreSQL。
- `backend/copilot/{announcements,brief,catalog,financials,market,market_intel,memory_store,proactive,watchlist}.py` 迁移读写、退避、同步状态及锁所有权异常处理，保留行情的 PostgreSQL 咨询锁。
- `docker-compose.yml`、`.github/workflows/ci.yml` 仅保留 PostgreSQL 服务，`pyproject.toml` 仅移除 `redis` 依赖。
- `backend/tests/test_copilot_local_runtime.py` 新增 9 项测试，覆盖过期、并发、唤醒、令牌保护和共享运行时的关闭行为。
- `backend/tests/test_copilot_p4_wave{1,2,3}.py` 与 `backend/tests/test_copilot_p5_ticket{01r,02,03,03b,04,05a,05b,05d,06}.py` 移除外部夹具，同进程并发实例显式共享缓存和锁，保留跨进程取消用例。
- `scripts/smoke_p5_{04,05a,05b,05d,06}.py` 移除外部缓存连接与探活，简报缓存检查按现用 v3 键匹配。

## 2. 确定性门禁与定向测试证据

| 检查项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| 残留扫描 | `rg -i "redis" backend/ scripts/ docker-compose.yml .github/workflows/ci.yml pyproject.toml` | 1 | 零匹配，符合预期 | `logs/w1b-scan.log` |
| 旧脚本与端口 | 同范围用 `rg -n` 查 Lua、脚本执行调用、旧常量和端口 | 1 | 零匹配 | `logs/w1b-legacy.log` |
| 语法 | `python -m py_compile backend/app.py backend/copilot/*.py backend/tests/test_copilot_*.py scripts/smoke_p5_*.py`（PowerShell 展开路径） | 0 | 65 个文件通过 | `logs/w1b-compile.log` |
| 导入 | `python -c` 通过 `importlib.import_module` 逐个导入 `test_copilot_*.py` | 0 | 13 个模块通过 | `logs/w1b-imports.log` |
| Ruff | `ruff check backend/copilot/local_runtime.py backend/copilot/service.py backend/copilot/runs.py backend/copilot/api.py backend/tests/test_copilot_local_runtime.py` | 0 | 5 个文件通过 | `logs/w1b-ruff.log` |
| 名称检查 | `ruff check --select F821,F822,F823` 加全部改动的 Python 文件 | 0 | 32 个文件通过 | `logs/w1b-names.log` |
| 运行时 | `python -m pytest -q backend/tests/test_copilot_local_runtime.py` | 0 | 9/9，2.08 秒 | `logs/w1b-local-runtime.log` |
| 内存回归 | `python -m pytest -q backend/tests/test_copilot_p4_wave1.py::test_post_close_cache_retries_while_todays_bar_is_missing backend/tests/test_copilot_p4_wave1.py::test_default_bar_source_order_and_local_runtime backend/tests/test_copilot_p5_ticket04.py::test_cron` | 0 | 3/3，2.11 秒 | `logs/w1b-regression.log` |
| 配置 | `python -c` 调用 `tomllib.loads`、`yaml.safe_load` 并断言两处服务列表仅含 `postgres` | 0 | 3 份配置通过 | `logs/w1b-config.log` |
| 文档 | `node scripts/sync-doc-toc.mjs --check` | 0 | 目录行号一致 | `logs/w1b-docs.log` |

- **未验证项 / 阻塞**：按开发角色仅跑定向检查。真实 PostgreSQL 集成、跨进程取消、外部冒烟、全量后端、独立审查与远程 CI 待协调者验收。服务构造测试未连接数据库。

## 3. 偏差与文档同步（Deviations & Promotion）

- **偏离原切片的改动**：无。保留现有行情调用和测试所需的 `expire(nx=True/gt=True)`、`ttl()`。缓存及命名锁仅在同一进程内共享，进程退出即丢失。默认每个服务实例独立，显式共享时关闭一个实例不会清空其他实例的数据。
- **`.planning/STATE.md` / `docs/` 同步情况**：现有 Wave 1B 约束与 `docs/DATABASE.md` 第 58–63 行已覆盖本次变更。按文件白名单未修改全局文档，合入进度由协调者更新。
