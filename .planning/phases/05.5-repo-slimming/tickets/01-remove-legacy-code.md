# 01-remove-legacy-code — 清理早期量化/模拟盘/ML与前端死代码（Wave 1A）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`
- **关联文档**：`docs/ARCHITECTURE.md`、`docs/DATABASE.md`、`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`None`

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`、`.planning/phases/05.5-repo-slimming/CONTEXT.md`
- `docs/ENGINEERING.md`（先看前 30 行目录，按需读开发验证与确定性门禁节）

## 修改范围与负边界

- **分支**：`refactor/w1a-remove-legacy-code`
- **允许修改的文件/目录**：
  - 新增 `backend/copilot/models.py`、`backend/copilot/baostock_source.py`、`backend/copilot/baostock_worker.py`、`backend/copilot/llm_provider.py`
  - 修改 `backend/app.py`、`pyproject.toml`、`backend/copilot/*.py`（仅更新 import 路径）、`backend/tests/test_copilot_*.py`（仅更新 import 路径）、`scripts/smoke_p5_05d.py` & `scripts/smoke_p5_06.py`（仅更新 import 路径，删除旧量化 `scripts/smoke-e2e.py` 若仅测旧量化）
  - 删除 `backend/paper/`、`backend/quant/`、`backend/agent/`、`backend/market/`、`backend/migrations/`
  - 删除 12 个旧量化测试：`backend/tests/test_{factor_library_stepper,market_anomaly_radar,market_sync,ml_alpha,ml_wave2,paper_stepper_reviews,paper_trading,quant_backtest,research_agent,research_memory,risk_debate,walkforward_promote}.py`
  - 前端瘦身：删除 `frontend/src/{demo.ts,contract.ts,ml.tsx,paper.tsx,diagnostics.tsx,risk.tsx,research.tsx,market.tsx,universe.ts,workbench.test.tsx}`；同步清理 `frontend/src/api.ts`、`frontend/src/charts.tsx`、`frontend/src/api.test.ts`、`frontend/src/format.test.ts` 中对已删旧文件的死引用（保留 `copilot-*` 依赖的 `ApiError`、`createIdempotencyKeys`、`readEvents`、`Transport`、`Chart`、`Bar`、`format*` 与有效单测）
- **严禁触碰（负边界）**：
  - 严禁修改 Redis 代码、`docker-compose.yml`、`.github/workflows/ci.yml`（归属下一票 `02-zero-redis-local-runtime`）
  - 严禁删改 `embeddings.py`、`reranker.py`、`announcement_chunks.py`、`mcp_server.py`、`agent.py`（除 import 替换外）或任何 SQL 迁移文件
  - 严禁在 `pyproject.toml` 中移除 `redis` 或 `mcp`（本票仅移除 `duckdb`、`lightgbm`、`scikit-learn`、`langgraph-checkpoint-sqlite`、`pypdf` 及 `backend = ["migrations/*.sql"]`）
  - 严禁运行全量后端 `pytest`

## What to build

1. **抽出 3 个极小共用基础件入 `backend/copilot/`**：
   - `backend/copilot/models.py`：迁入原 `backend/market/models.py`（`Adjustment`, `Bar`, `MarketBatch`, `MarketError`）。
   - `backend/copilot/baostock_source.py` + `backend/copilot/baostock_worker.py`：迁入 `number`, `optional_number`, `BaostockSource` 及独立子进程 worker，子进程调用路径更新为 `-m backend.copilot.baostock_worker`。
   - `backend/copilot/llm_provider.py`：迁入原 `backend/agent/llm.py`（`Completion`, `LLMProvider`, `ModelProfile`, `PROFILES`, `OpenAICompatibleProvider`）。
2. **清理后端遗留代码与路由**：
   - 将所有 `backend/copilot/*.py`、`backend/tests/test_copilot_*.py`、`scripts/smoke_p5_*.py` 中对 `backend.market.*` / `backend.agent.llm` 的导入替换为 `backend.copilot.*`。
   - 瘦身 `backend/app.py`：移除全部 `agent`/`risk`/`paper`/`quant`/`market` 初始化与路由，仅保留 `create_copilot_router()`、`CopilotService` 生命周期、`X-Request-Id` 中间件及 `MarketError`/`RequestValidationError`/`Exception` 异常处理；保持 `create_app(copilot: CopilotService | None = None)` 签名向后兼容现有 `test_copilot_*`。
   - 删除上述 5 个旧后端目录、12 个旧测试文件与 `pyproject.toml` 中 5 个无用重依赖。
3. **清理前端零引用旧文件与孤立测试**：
   - 删除上述 10 个死文件；将 `frontend/src/api.ts` 收敛为仅保留 `copilot` 实际使用的 HTTP/SSE/幂等基础工具；将 `frontend/src/charts.tsx` 依赖的 `Bar` 类型内联或改引用 `copilot-contract.ts`；清理 `api.test.ts` 与 `format.test.ts` 中测试旧量化页面的用例（保留通用格式化、图表辅助与 SSE 解析有效测试）。
4. **交付总结**：按 `.planning/templates/SUMMARY.md` 写入 `.planning/phases/05.5-repo-slimming/01-SUMMARY.md`（无 BOM UTF-8），并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 后端 import 与零旧引用核查（无残留 `backend.{market,agent,paper,quant}`）：
   - `python -c "import backend.app; from backend.copilot.service import CopilotService; print('OK')" > logs/w1a-import.log 2>&1`
   - 核查 `backend/copilot`、`backend/app.py`、`backend/tests` 无残留旧包引用
2. 后端秒级无容器定向测试（仅测不依赖外部服务的纯单测，例如 `backend/tests/test_copilot_p4_wave1.py` 中纯逻辑用例或 `python -m py_compile` 覆盖所有 `backend/copilot/*.py` 与 `backend/app.py`；严禁跑全量 `pytest`）
3. 前端全绿（均重定向至 `logs/`）：
   - `cd frontend && npm run typecheck > ../logs/w1a-fe-typecheck.log 2>&1`
   - `cd frontend && npx vitest run > ../logs/w1a-fe-test.log 2>&1`
   - `cd frontend && npm run build > ../logs/w1a-fe-build.log 2>&1`
4. 文档门禁：`node scripts/sync-doc-toc.mjs --check > logs/w1a-docs.log 2>&1`

## Acceptance criteria

- [ ] `backend/{paper,quant,agent,market,migrations}`、12 个旧后端测试、前端 10 个死文件与 `pyproject.toml` 5 个旧依赖全部移除，全仓无悬空 import。
- [ ] `backend.app:create_app` 正常启动且保持 `create_app(copilot=...)` 兼容；`baostock_source.py` 子进程模块路径指向 `backend.copilot.baostock_worker`。
- [ ] 前端 `typecheck`、`vitest run`、`vite build` 全部退出码 0；后端 `py_compile` 与定向检查退出码 0。
