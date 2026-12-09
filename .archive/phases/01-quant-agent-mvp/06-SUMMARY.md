# 06-SUMMARY — 量化 Web 工作台

- **关联子票**：`tickets/06-quant-web-workbench.md`
- **Source Branch / Source Commit**：`feat/06-quant-web-workbench / caf5b13908ef4a5b51e326d7112216a5b6eee649`
- **交付状态**：`dev-complete`，待独立审查与 Wave 4 联调

## 1. 变更文件清单

- `frontend/package.json`、`frontend/package-lock.json`、`frontend/vite.config.ts`、`frontend/tsconfig.json`、`frontend/index.html`、`frontend/.gitignore` 提供前端工程、依赖锁定和 15173 端口的开发与预览代理。
- `frontend/src/contract.ts`、`frontend/src/api.ts`、`frontend/src/demo.ts` 提供契约 DTO、错误与请求编号、幂等键、SSE 流解析、Live API 与本地演示传输。
- `frontend/src/main.tsx`、`frontend/src/styles.css`、`frontend/src/ui.tsx`、`frontend/src/universe.ts` 提供工作台导航、模式切换、交互组件与 ETF 选项。
- `frontend/src/market.tsx` 与 `frontend/src/research.tsx` 提供行情查询与同步、研发输入、LangGraph 轨迹及 Token 成本读数。
- `frontend/src/diagnostics.tsx`、`frontend/src/charts.tsx`、`frontend/src/paper.tsx` 提供报告净值、回撤、交易标记、样本外诊断、晋升和模拟盘。
- `frontend/src/api.test.ts` 与 `frontend/src/workbench.test.tsx` 覆盖 HTTP/SSE、契约演示和关键报告组件。

## 2. 验证与测试证据

以下命令在 `cd frontend` 后执行。日志按仓库约定保留于工作树。

| 验证项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| 类型检查 | `npm run typecheck > ../logs/wave2-06-typecheck.log 2>&1` | `0` | 1/1，零 TypeScript 诊断 | `logs/wave2-06-typecheck.log` |
| 前端测试 | `npm run test -- --run > ../logs/wave2-06-test.log 2>&1` | `0` | 2/2 文件，12/12 用例 | `logs/wave2-06-test.log` |
| 生产构建 | `npm run build > ../logs/wave2-06-build.log 2>&1` | `0` | 1/1 构建，44 个模块 | `logs/wave2-06-build.log` |

- **未验证项 / 阻塞**　后端实例上的 HTTP/SSE、浏览器控制台和 Lightweight Charts 画布待 Wave 4 联调验收，本次依工单仅执行指定的前端检查。独立 Reviewer 审查待协调者安排。

## 3. 偏差登记与知识晋升（Deviations & Promotion）

- **逐日 OOS 拼接曲线**　契约只提供报告级 `equity_curve` 和 `walk_forward` 窗口、汇总及市况指标。界面绘制报告权益与基准，并显示 OOS 年化收益、基准年化、超额年化及各窗口明细。逐日 OOS 拼接图待后端提供独立的逐日策略与基准序列。
- **研发事件到报告的跳转**　SSE `payload` 定义为通用对象。事件携带字符串 `strategy_id` 时可定位报告，否则刷新策略列表供用户选择。演示路径包含该字段。
- **需晋升至 `.planning/STATE.md` 或 `docs/` 的长期规则**　无。本切片沿用锁定契约与精度约束。若后续批准 OOS 逐日 DTO 或研发报告指针，应由协调者同步共享契约。
