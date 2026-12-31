# 02-zero-redis-local-runtime — 彻底移除双 Redis 改进程内 Lock 与 TTLCache（Wave 1B）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`
- **关联文档**：`docs/ARCHITECTURE.md`、`docs/DATABASE.md`、`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`01-remove-legacy-code`（已完成）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`、`.planning/phases/05.5-repo-slimming/CONTEXT.md`
- `docs/DATABASE.md`（仅读“缓存与并发边界（0 Redis 目标态）”节）
- `docs/ENGINEERING.md`（按需读开发验证与确定性门禁节）

## 修改范围与负边界

- **分支**：`refactor/w1b-zero-redis`
- **允许修改的文件/目录**：
  - 新增 `backend/copilot/local_runtime.py`、`backend/tests/test_copilot_local_runtime.py`
  - 修改 `backend/copilot/{service,announcements,api,brief,catalog,financials,market,market_intel,memory_store,proactive,research_graph,runs,watchlist}.py`
  - 修改 `pyproject.toml`（移除 `redis` 依赖）、`docker-compose.yml`（仅留 `postgres`）、`.github/workflows/ci.yml`（移除 `redis`/`redis-lock` 服务、`REDIS_*` 环境变量与 `redis-cli` 步骤）
  - 修改 `backend/tests/test_copilot_*.py` 与 `scripts/smoke_p5_*.py`（移除 `redis` 夹具/参数/Redis 专属断言，改为注入 `LocalCache` / `LocalLockManager`；多实例并发测试显式共享同一 `locks`/`cache` 实例）
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`、`backend/copilot/migrations/*.sql`、`embeddings.py`、`reranker.py`、`announcement_chunks.py`、`mcp_server.py`、`agent.py`、`guardrails.py`、`research.py`
  - 严禁改动 `pyproject.toml` 中除移除 `redis` 外的其他依赖（`pypdf`、`mcp`、`langgraph` 均保留）
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **新增极简线程安全进程内运行时 `backend/copilot/local_runtime.py`（零新增第三方依赖）**：
   - `LocalLockNotOwnedError(RuntimeError)`：锁释放时非持有者或已过期抛出，替代 `redis.exceptions.LockNotOwnedError`。
   - `LocalCache`：基于 `threading.RLock` + `time.monotonic()` TTL 的线程安全内存缓存，提供现有调用方所需的全部接口：`get`、`set(key, value, ex=None)`、`exists(*keys)`、`delete(*keys)`、`expire(key, seconds)`、`hget(name, key)`、`hset(name, key, value)`、`scan_iter(match="*")`、`pipeline(transaction=False)`、`flushdb()`、`close()`。
   - `LocalLockManager`：基于 `threading.Condition` + `time.monotonic()` 的进程内命名锁与令牌租约管理器：
     - `lock(name, timeout=None, blocking=True, blocking_timeout=None)` 返回支持上下文管理器及 `acquire(...)`/`release()` 的 `LocalLock`（支持 TTL 自动过期防死锁、`blocking_timeout` 等待、释放校验 token 所有权）；
     - `set(key, value, nx=False, ex=None)`、`renew(key, token, ex)`、`release_token(key, token)`（替代 `runs.py` 的 `RELEASE` / `RENEW` Lua 脚本）；
     - `exists(*keys)`、`pipeline(transaction=False)`（供 `watchlist.py` 查询 `lock:sync:{symbol}` 同步态）、`flushdb()`、`close()`。
2. **全仓移除 Redis 与双容器配置**：
   - `service.py`：`CopilotService.__init__(self, database_url: str, *, cache: LocalCache | None = None, locks: LocalLockManager | None = None, ...)`，去掉 `redis_url`/`redis_lock_url`/`DEFAULT_REDIS_*` 与 `from redis import Redis`；保留属性名 `self.cache_redis` / `self.lock_redis` 或统一改名为 `self.cache` / `self.locks`（推荐直接清晰命名为 `self.cache` 和 `self.locks`，并同步更新所有内部引用与测试，彻底消除 `redis` 残留命名）。
   - `runs.py`：删除 `RELEASE`/`RENEW` Lua 脚本，改调 `self.locks.set(..., nx=True, ex=...)`、`self.locks.renew(...)`、`self.locks.release_token(...)`。
   - `api.py`、`research_graph.py`、`memory_store.py`：移除 `RedisError` / `LockNotOwnedError` 导入（`memory_store.py` 改捕获 `LocalLockNotOwnedError`）。
   - `docker-compose.yml`、`.github/workflows/ci.yml`、`pyproject.toml`：彻底删除 `redis`、`redis-lock` 与 `REDIS_URL`/`REDIS_LOCK_URL`。
   - 同步更新 `backend/tests/test_copilot_*.py` 与 `scripts/smoke_p5_*.py` 中所有 Redis 夹具/调用（确保所有既有测试逻辑不弱化、零残余 `import redis`）。
3. **新增定向单元测试 `backend/tests/test_copilot_local_runtime.py`**：
   - 覆盖：`LocalCache` TTL 过期、`hget`/`hset` + `pipeline`、`scan_iter` 模式匹配与删除；`LocalLock` 互斥阻塞、超时返回 `False`、TTL 过期接管、非持有者释放抛 `LocalLockNotOwnedError`；`set(nx=True)` 原子性、`renew` 与 `release_token` 令牌不匹配保护。
4. **交付总结**：按 `.planning/templates/SUMMARY.md` 写入 `.planning/phases/05.5-repo-slimming/02-SUMMARY.md`（无 BOM UTF-8），并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零 Redis 残留核查：`rg -i "redis" backend/ scripts/ docker-compose.yml .github/workflows/ci.yml pyproject.toml`（零匹配）
2. 语法与静态检查：
   - `python -m py_compile` 覆盖 `backend/app.py`、全部 `backend/copilot/*.py` 与修改的 `backend/tests/test_copilot_*.py`（退出 0）
   - `ruff check backend/copilot/local_runtime.py backend/copilot/service.py backend/copilot/runs.py backend/copilot/api.py backend/tests/test_copilot_local_runtime.py`（退出 0）
3. 秒级定向测试（无需容器，严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_local_runtime.py > logs/w1b-local-runtime.log 2>&1`
   - 另跑 2–3 条纯内存逻辑定向单测（如 `test_copilot_p4_wave1.py` 中不依赖 PG 的用例）验证导入与行为无回归
4. YAML/TOML 与文档门禁：
   - 验证 `pyproject.toml`、`docker-compose.yml`、`.github/workflows/ci.yml` 语法可正常解析
   - `node scripts/sync-doc-toc.mjs --check > logs/w1b-docs.log 2>&1`

## Acceptance criteria

- [ ] 全仓（`backend/`、`scripts/`、`docker-compose.yml`、`ci.yml`、`pyproject.toml`）零 `redis` 依赖、零 Lua 锁脚本、零双 Redis 配置。
- [ ] `LocalCache` 与 `LocalLockManager` 线程安全且通过全部并发/TTL/令牌边界单测。
- [ ] `CopilotService` 仅需 `DATABASE_URL` 即可启动运行；所有 `test_copilot_*.py` 测试文件完成无损适配且无语法/导入错误。
