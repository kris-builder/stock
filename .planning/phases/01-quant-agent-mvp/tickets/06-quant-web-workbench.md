# 06-quant-web-workbench — Vite + React 专业量化工作台

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`04-auto-paper-trading-ledger`, `05-langgraph-research-agent`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L12–L43`、`L66–L78`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L13–L29`）

## 并行隔离边界

- **工作树 / 分支**：基于 Wave 4（`04`、`05`）合入后的基线；分支 `feat/06-quant-web-workbench`
- **独占 / 共享文件**：独占前端目录（Vite + React + TypeScript + Tailwind + TradingView Lightweight Charts），不改动后端领域逻辑
- **端口 / 测试库隔离**：前端开发/预览端口 `15173`，代理至后端测试端口 `18006`

## What to build

构建面向真实交易员与量化研究体验的现代 Web 工作台，全量消费后端 HTTP + SSE 契约（前端严禁自行做资金/净值计算）：

1. **策略研发与实时 Agent 轨迹面板**：自然语言输入框、ETF 标的池选择、SSE 实时流式展示 LangGraph 节点流转（思考、代码生成、沙箱拦截、Walk-Forward 评估、反思迭代）与每次运行的 Token/成本统计。
2. **高标准量化诊断看板**：基于 TradingView Lightweight Charts 展示 K 线/净值与真实买卖点标记、Walk-Forward 样本外拼接净值 vs 沪深 300 基准曲线、水下回撤曲线（Underwater Plot）、参数 `±10%` 稳健性对比表、月度收益热力图与试错次数提示。
3. **纯自动模拟盘看板与操作**：对 `VERIFIED` 策略提供一键上架模拟盘按钮（带幂等键）、模拟盘持仓（可用/冻结分离）、累计收益/回撤曲线、逐笔成交/拒单原因明细与手动触发指定交易日 `run-eod` 调试入口。

## Acceptance criteria

- [ ] **场景 1（研发流与实时轨迹）**：在工作台提交策略想法，界面实时流式渲染 Agent 各节点状态、反思轮次、Token/成本与最终生成的 Walk-Forward 诊断图表（含净值、水下回撤与稳健性结果）。
- [ ] **场景 2（上架与模拟盘看板）**：点击 `VERIFIED` 策略上架模拟盘并触发日终撮合后，模拟盘页正确渲染现金、可用/冻结持仓、净值 vs 基准曲线与成交/拒单记录；对未过门禁策略明确置灰或展示后端 `GATE_NOT_PASSED` 拦截原因。
- [ ] **场景 3（构建与关键路径 Smoke）**：前端 TypeScript 类型检查与生产构建零报错，关键页面在连接后端测试实例时无控制台未捕获异常。
