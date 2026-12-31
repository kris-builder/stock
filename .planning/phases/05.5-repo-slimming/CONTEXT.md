# Phase 5.5 Context — 全仓原地瘦身与架构校准（Wave 1）

> 锁定全仓瘦身蓝图（`.planning/backlog/repo-wide-slimming-blueprint.md`）中已拍板的 Wave 1 边界，防止开发越界或回滚新基线。

## 1. Wave 1 目标与拆分

- **总目标**：① 彻底清理早期 Phase 1–3 量化/模拟盘/ML/旧前端死代码与无用重依赖；② 彻底移除双 Redis（`redis` + `redis-lock`），收敛为单 PostgreSQL 16 + 进程内 `Lock` + `TTLCache`。
- **串行垂直切片（避免共享 `backend/copilot/*.py` 冲突）**：
  - `01-remove-legacy-code`（Wave 1A）：抽 3 个共享小件入 `backend/copilot/`，删旧 4 后端目录 + 12 个旧测试 + 旧路由 + 前端 9 死文件与旧测试 + 5 个旧依赖。
  - `02-zero-redis-local-runtime`（Wave 1B）：在 01 合入基线后，彻底替换 `cache_redis`/`lock_redis`/Lua 锁，清理 `docker-compose.yml`/`ci.yml`/`pyproject.toml` 中的双 Redis。

## 2. 已锁定的负边界（Wave 1 严禁触碰）

- 严禁删除或修改通用 RAG 组件（`embeddings.py`、`reranker.py`、`announcement_chunks.py`）。
- 严禁在 Wave 1A 提前修改 Redis、`FastMCP`、LangGraph 主图、记忆/研究/提醒业务逻辑（分别归属 Wave 1B / Wave 2–4）。
- 严禁在开发线程内运行全量后端 `pytest` 套件；仅运行本切片秒级确定性检查与定向单测。
