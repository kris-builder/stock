# 06-quant-web-workbench — Vite + React 专业量化工作台

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`01-market-sync-and-hygiene`（按 `API_CONTRACT.md` 契约与 `02` 在 Wave 2 并行开发，Wave 4 全栈联调）

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L12–L43`、`L66–L78`）
- **跨切片统一契约**：`.planning/phases/01-quant-agent-mvp/API_CONTRACT.md`（**必须逐字段严格对齐全部请求/响应 DTO、枚举、错误码与 SSE 事件格式**）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L13–L29`）

## 并行隔离边界

- **工作树 / 分支**：基于 Wave 1 合入后的 `phase/01-quant-agent-mvp`；分支 `feat/06-quant-web-workbench`（与 `02` 并行）
- **独占 / 共享文件**：**仅独占 `frontend/` 目录**（Vite + React + TypeScript + Tailwind + TradingView Lightweight Charts + Vitest），严禁触碰任何后端或文档文件
- **端口 / 测试库隔离**：前端开发/预览端口 `15173`，Vite 代理 `/api` 至后端 `http://127.0.0.1:8000`（可由 `VITE_API_BASE` 覆盖）

## What to build

构建面向真实交易员与量化研究体验的现代 Web 工作台，全量消费 `API_CONTRACT.md` 定义的 HTTP + SSE 契约（前端严禁自行做资金/净值计算，所有数值直接渲染后端返回的精确十进制字符串）：

1. **统一类型化 API + SSE 客户端层**：严格按 `API_CONTRACT.md` 定义 TypeScript 接口、统一错误解析（`{ code, message, details }` + `X-Request-Id`）与 SSE 流订阅器；同时提供可切换的本地契约演示模式开关（便于在后端 Wave 3/4 尚未合入前也能真实预览全部专业图表与交互）。
2. **行情数仓与策略研发工作台**：
   - 行情同步触发与核心 ETF 日线 K 线展示（直连已落地的 `/api/v1/market/sync` 与 `/api/v1/market/bars`）；
   - 自然语言策略研发输入框、ETF 标的池选择、SSE 实时流式展示 LangGraph 节点流转（`node_started` / `sandbox_result` / `backtest_completed` / `reflection_triggered` / `run_completed` / `run_failed`）与每次运行的 Token/成本统计。
3. **高标准量化诊断看板（TradingView Lightweight Charts）**：
   - K 线/净值曲线叠加真实买卖点标记（区分 `BUY` / `SELL` / `REJECTED` 及拒单原因）；
   - Walk-Forward 样本外拼接净值 vs 沪深 300 基准曲线、水下回撤曲线（Underwater Plot）、分市况拆解表、参数 `±10%` 稳健性对比表、月度收益热力图与试错次数 `trials_count` 风险提示。
4. **纯自动模拟盘看板**：
   - `VERIFIED` 策略一键上架模拟盘（携带前端生成的 `Idempotency-Key`），未过门禁策略明确置灰并展示 `gate.reasons` 或后端 `GATE_NOT_PASSED` 拦截原因；
   - 模拟盘现金、持仓（`available_qty` / `frozen_qty` 分离展示）、累计净值 vs 基准、水下回撤、逐笔成交/拒单明细与指定交易日 `run-eod` 触发按钮。

## 负边界与严禁事项（Forbidden Scope）

- **严禁触碰**：`backend/`、`pyproject.toml`、`docs/*`、`.planning/backlog/*`、`.archive/*`。
- **定向验证命令**：开发完成后仅运行前端类型检查、单元测试与生产构建并重定向日志：
  `cd frontend; npm run typecheck > ../logs/wave2-06-typecheck.log 2>&1; npm run test -- --run > ../logs/wave2-06-test.log 2>&1; npm run build > ../logs/wave2-06-build.log 2>&1`
- **交付动作**：将实际执行的命令、退出码、通过数、日志路径与 `Deviations & Promotion` 写入 `.planning/phases/01-quant-agent-mvp/06-SUMMARY.md` 后 `git commit`（严禁 push `main` 或 `--no-verify`）。

## Acceptance criteria

- [ ] **场景 1（研发流与实时轨迹）**：在工作台提交策略想法，界面实时流式渲染 Agent 各节点状态、反思轮次、Token/成本与最终生成的 Walk-Forward 诊断图表（含净值、水下回撤与稳健性结果）。
- [ ] **场景 2（上架与模拟盘看板）**：点击 `VERIFIED` 策略上架模拟盘并触发日终撮合后，模拟盘页正确渲染现金、可用/冻结持仓、净值 vs 基准曲线与成交/拒单记录；对未过门禁策略明确置灰或展示后端 `GATE_NOT_PASSED` 拦截原因。
- [ ] **场景 3（构建与关键路径 Smoke）**：前端 TypeScript 类型检查与生产构建零报错，关键页面在连接后端测试实例时无控制台未捕获异常。
