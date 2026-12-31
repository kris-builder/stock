# 01-SUMMARY — 移除早期量化、模拟盘、ML 与旧工作台

- **关联子票** `tickets/01-remove-legacy-code.md`
- **分支 / 提交** `refactor/w1a-remove-legacy-code`，代码与本文件同次提交，运行 `git log -1 --format=%H -- .planning/phases/05.5-repo-slimming/01-SUMMARY.md` 可定位。
- **交付状态** `blocked`。确定性检查已通过，票内两项删除要求与保护范围冲突，见第 3 节。

## 1. 变更文件清单

- `backend/copilot/{models,baostock_source,baostock_worker,llm_provider}.py` 接收行情类型、数值转换、Baostock 子进程与模型客户端。原有 22 个 Copilot 模块、6 个 Copilot 测试文件及 `scripts/smoke_p5_{05d,06}.py` 仅替换导入路径。
- `backend/app.py` 仅挂载 Copilot 路由，保留服务生命周期、请求标识和异常处理。移除 `backend/{agent,market,paper,quant}/`、票列 12 个旧测试与仅覆盖旧接口的 `scripts/smoke-e2e.py`。
- `pyproject.toml` 移除 duckdb、lightgbm、scikit-learn、langgraph-checkpoint-sqlite 和旧 SQL 打包声明，保留 Copilot 数据文件声明。
- `frontend/src/` 移除票列 10 个旧文件。`api.ts` 保留 HTTP 错误、传输类型、幂等键与 SSE 解析。`charts.tsx` 直接使用 DailyBar，仅保留日 K、成交量和均线。`api.test.ts` 与 `format.test.ts` 覆盖现用接口、分块解码、错误、重试、格式和图表。

## 2. 确定性门禁与定向测试证据

| 检查项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| 导入 | `python -c "import backend.app; from backend.copilot.service import CopilotService; print('OK')"` | 0 | OK | `logs/w1a-import.log` |
| 旧引用 | `rg` 检索 backend 和 scripts 内 Python 的旧包路径，并断言无匹配 | 0 | rg 原始码 1，零匹配 | `logs/w1a-refs.log` |
| 编译 | `python -m py_compile backend/app.py @files`，files 为 backend/copilot 下全部 Python 文件 | 0 | 46 个文件 | `logs/w1a-compile.log` |
| 静态检查 | `ruff check` 检查应用入口和 4 个迁入模块 | 0 | 通过 | `logs/w1a-ruff.log` |
| 定向测试 | `python -m pytest -q backend/tests/test_copilot_p4_wave1.py::test_post_close_cache_retries_while_todays_bar_is_missing backend/tests/test_copilot_p4_wave1.py::test_default_bar_source_order_and_redis_endpoints` | 0 | 2/2 通过 | `logs/w1a-pytest.log` |
| 应用启动 | `python -`，FastAPI TestClient 与注入服务 | 0 | 43 个路径均属 Copilot，覆盖三种注入、请求标识、旧路由 404、异常与启停 | `logs/w1a-app.log` |
| 前端类型 | `npm run typecheck` | 0 | 通过 | `logs/w1a-fe-typecheck.log` |
| 前端测试 | `npx vitest run` | 0 | 5 个文件，66/66 通过 | `logs/w1a-fe-test.log` |
| 前端构建 | `npm run build` | 0 | 通过，主 JS 648.87 kB，存在分块体积警告 | `logs/w1a-fe-build.log` |
| 文档 | `node scripts/sync-doc-toc.mjs --check` | 0 | 目录行号一致 | `logs/w1a-docs.log` |
| 范围 | `python -` 比对导入、删除清单与保护文件，`git diff --cached --check` | 0 | 通过 | `logs/w1a-scope.log`、`logs/w1a-diff.log` |

- 前端按要求创建 node_modules 联接。首次 Vitest 退出 1，5 个文件均在收集时找不到当前测试套件，见 `logs/w1a-fe-test-initial.log`。仅在重跑进程设置 `$env:NODE_OPTIONS='--preserve-symlinks --preserve-symlinks-main'`，未修改锁文件。
- 实测 Baostock 子进程取回 600519.SH 在 2025-01-06 至 01-10 的前复权和原始日线各 5 条，耗时 1.031 秒。另用 TestClient 注入绕过存储的服务，通过真实 Baostock 和现有序列化函数返回 5 条前复权日线，耗时 1.266 秒。前端用该响应经过 createCopilotApi 和 Chart 静态渲染，核对末日、收盘价和 MA5，耗时 43 毫秒。见 `logs/w1a-baostock.log`、`logs/w1a-live-api.log`、`logs/w1a-live-ssr.log`。
- **未验证项** 未跑全量后端、真实数据库与缓存联调、浏览器交互或远程 CI。独立审查待协调者安排。

## 3. 偏差与文档同步（Deviations & Promotion）

- 明确禁改任何 SQL，故保留 `backend/migrations/` 下全部 10 个旧 SQL，已取消旧打包声明。若要删除目录需另行授权。
- `backend/copilot/pdf_worker.py:49` 仍在 PyMuPDF 抛出 RuntimeError 时调用 pypdf。本票只允许替换导入路径，保留 pypdf 直接依赖以免新安装缺失回退解析器。对生成的 PDF 注入该异常后成功提取正文，退出 0。本机其余依赖未发现会引入 pypdf 的路径，见 `logs/w1a-pdf.log`、`logs/w1a-deps.log`。
- 现有测试 10 处及 `scripts/smoke_p5_{05a,05b}.py` 仍使用 `create_app(path, copilot=service)`。入口兼容忽略旧目录，支持直接按位置或关键字传服务。
- **文档同步** 本票未授权修改 `.planning/STATE.md` 或 `docs/`。合入前需协调者同步 Wave 1A 实际范围和上述待决项。
