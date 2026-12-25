
# Phase 4 Wave 1 交付摘要

## 架构评审后的更新

- Compose 中 PostgreSQL 上限为 1 GiB。缓存实例 `redis` 使用 320 MiB 容器限额、256 MiB 缓存上限和 `allkeys-lru`。锁实例 `redis-lock` 使用 128 MiB 容器限额、64 MiB 上限和 `noeviction`。CI 起同样的三个服务，并在测试前配置两套 Redis 的内存策略。
- 行情快照、重试标记和证券目录刷新标记走缓存实例。行情及证券目录单飞锁走锁实例。行情保留 PostgreSQL 会话级 `pg_advisory_lock`，自选列表从锁实例读取同步状态。
- 日线按 BaoStock、AKShare 的顺序获取。标准开发以本地生产级架构为主，2C2G 为 Phase 6 可选轻量部署档。

```powershell
docker compose -p stock-p4-01 up -d --wait > logs/p4-01-dual-redis-compose.log 2>&1
docker compose -p stock-p4-01 ps
docker compose -p stock-p4-01 exec -T redis redis-cli CONFIG GET maxmemory maxmemory-policy
docker compose -p stock-p4-01 exec -T redis-lock redis-cli CONFIG GET maxmemory maxmemory-policy
$env:DATABASE_URL = 'postgresql://copilot:copilot@127.0.0.1:5432/copilot'
$env:REDIS_URL = 'redis://127.0.0.1:6379/0'
$env:REDIS_LOCK_URL = 'redis://127.0.0.1:6380/0'
python -m pytest backend/tests/test_copilot_p4_wave1.py -q > logs/p4-01-dual-redis-pytest.log 2>&1
node scripts/sync-doc-toc.mjs
node scripts/sync-doc-toc.mjs --check
```

- 三个容器均为 `healthy`。实测两套 Redis 的 `run_id` 不同，缓存侧为 `268435456/allkeys-lru`，锁侧为 `67108864/noeviction`。
- 定向测试 11 项通过，验证了键隔离、自选同步状态、默认源顺序、5 并发单飞与 Redis 锁丢失后的 PostgreSQL 兜底。独立复审通过，远端 CI 待运行。
- 另用独立 PostgreSQL schema 和两侧 Redis 的 DB 13 跑了真实冷缓存。BaoStock 成功返回 `600519.SH` 和 `300750.SZ`，`510300.SH` 在 BaoStock 会话失败后由 AKShare 回退成功。三只标的第二次读取均命中 `redis_cache`，见 `logs/p4-01-dual-redis-live.log`。

## 首次交付记录

以下保留首次交付时的配置和验证证据。

## 变更摘要

- PostgreSQL 16 启用 pgvector，提供事务化版本迁移、证券目录、自选、日线缓存、财务与公告基础表及幂等回执。自选变更和回执同事务提交，重复请求重放原响应。
- 提供 A 股与 ETF 的代码、中文名、拼音简称搜索及自选增删。证券目录从轻量种子启动，可后台刷新，也可运行 `python -m backend.copilot.service` 主动刷新。拼音首字母使用 Unicode 17.0.0 Unihan `kMandarin` 字表，保留常见证券名词组消歧。
- 日线先读 Redis 和 PostgreSQL，缺失或过期时由 AKShare 获取，失败时回退 BaoStock。Redis 按标的单飞，PostgreSQL 会话锁处理 Redis 锁被淘汰的情况。更旧的上游结果保留现有日线并按 PostgreSQL 缓存返回。
- Compose 使用 PostgreSQL 512 MiB 和 Redis 192 MiB，Redis 缓存上限 128 MiB、策略 `allkeys-lru`。GitHub Actions 的后端任务配置同类真实容器。

## 本机验证命令

以下命令在 `E:/stockagent/stock-p4-01` 使用 PowerShell 运行。Compose 项目名用于隔离本机其他容器。

```powershell
docker compose -p stock-p4-01 up -d --wait > logs/p4-01-compose.log 2>&1
docker compose -p stock-p4-01 ps
docker compose -p stock-p4-01 exec -T redis redis-cli CONFIG GET maxmemory maxmemory-policy
$env:DATABASE_URL = 'postgresql://copilot:copilot@127.0.0.1:5432/copilot'
$env:REDIS_URL = 'redis://127.0.0.1:6379/0'
python -m pytest backend/tests -q > logs/p4-01-baseline.log 2>&1
$env:OMP_NUM_THREADS = '2'
$env:OPENBLAS_NUM_THREADS = '2'
python -m pytest backend/tests -q > logs/p4-01-full.log 2>&1
$env:COPILOT_TEST_REDIS_DB = '15'
python -m pytest backend/tests/test_copilot_p4_wave1.py -q > logs/p4-01-targeted-final.log 2>&1
$env:PYTHONPATH = (Get-Location).Path
$env:PYTHONIOENCODING = 'utf-8'
python logs/p4-01-live-smoke.py > logs/p4-01-live-contract-final.log 2>&1
python -m pip wheel . --no-deps -w logs/p4-01-wheel > logs/p4-01-wheel.log 2>&1
python -m pip check
node scripts/sync-doc-toc.mjs --check
git diff --cached --check
```

## 验证结果

- 原有后端基线 165 项通过，基线命令在新增测试文件落盘前启动。合并回归 174 项通过。合并回归启动后替换了拼音字表及其测试断言，最终版本的新增 9 项定向测试已另行复跑通过。测试输出中的 LangGraph 弃用提示来自现有依赖。
- PostgreSQL 16.16 与 Redis 7 容器均为 `healthy`。已核对容器内存限制、Redis `maxmemory=134217728` 和 `allkeys-lru`。
- 新增定向测试 9 项通过，覆盖空 schema 初始化、并发迁移幂等、表和索引精度、并发回执、证券查询、自选增删、Redis 回读、复权隔离、失败降级和单飞。5 个并发冷请求跨两个应用实例只调用 1 次注入上游。模拟 Redis 锁被淘汰后仍只调用 1 次。
- 真实外部行情验收使用独立 PostgreSQL schema 与 Redis DB 13，临时跑批脚本及日志位于忽略的 `logs/`。AKShare 证券目录返回 7,329 条股票与 ETF。日线请求由 BaoStock 回退成功覆盖 `600519.SH`、`300750.SZ` 和 `510300.SH`，分别通过查找、加入、重复加入 409、添加和删除幂等重放及 Redis 日线读取。三个标的各返回截至 2026-12-11 的 5 根日线。
- 已确认 wheel 包含 SQL 迁移和 Unihan 字表，`pip check`、文档目录校验及独立交叉审查通过。

## 待验证项

- AKShare 日线主源在本机网络返回失败，股票重现诊断出现 `Push2RateLimitError`。真实日线成功路径为 BaoStock 回退，AKShare 主源成功取数待其恢复后复验。
- GitHub Actions 服务配置已提交，本次验收使用本机容器，远端 CI 结果以推送后的运行记录为准。
