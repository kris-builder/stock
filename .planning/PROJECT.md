# StockQuant Agent — 项目定位与范围

> 本文档定义项目“做什么”和“不做什么”，作为需求拆解与架构冻结的唯一基线。

## 1. 项目愿景与核心目标

- **目标用户**：个人量化投资者（主用人，以真实可在市场跑出经得起检验的超额收益为第一目标；工程质量自然反哺 Agent 开发能力沉淀）。
- **核心问题**：纯对话投研助手缺乏确定性回测与账本约束（容易自欺欺人）；自由让 LLM 写回测脚本极易引入未来函数、忽略 A 股微结构成本与过拟合。
- **成功标准**：以 A 股核心 ETF 池跑通“数据质量门禁 -> 受控信号沙箱 -> Walk-Forward + 参数稳健性防过拟合门禁 -> 纯自动模拟盘净值追踪 -> LangGraph 反思研发闭环 -> 专业量化工作台”，所有撮合与资金账本精确守恒且可独立复现。

## 2. MVP 范围（In-Scope，Phase 1）

- [ ] **行情数仓与数据质量门禁**：统一 `MarketAdapter`（A 股 ETF 实现：AKShare 主 + Baostock 兜底 + 美股占位契约）、缺口/非正价/复权跳变阻断、DuckDB 单写口列式仓 + SQLite WAL 幂等表。
- [ ] **确定性回测引擎与受控信号沙箱**：`SandboxRunner`（AST 白名单 + 隔离进程超时 + 逐日历史切片防未来函数）、A 股 ETF 撮合（T+1、涨跌停/停牌拒单、100 股一手、佣金/滑点、`Decimal` 账本）。
- [ ] **高标准防过拟合晋升门禁**：至少 3 段滚动 Walk-Forward 样本外拼接、参数 `±10%` 扰动稳健性检验、分市况/水下回撤归因与策略族试错计数（`trials_count`）。
- [ ] **纯自动模拟盘闭环**：策略上架后按交易日 `as_of_date` 幂等撮合记账、T+1 跨日解冻、净值 vs 沪深 300 基准超额与回撤看板。
- [ ] **LangGraph 研发反思闭环**：极薄 4 节点状态机（`Strategist -> SandboxValidator -> BacktestEvaluator -> Reflector`，上限 3 轮）、OpenAI 兼容多模型路由、Token/成本统计与 SSE 轨迹流。
- [ ] **专业量化 Web 工作台**：Vite + React + TypeScript + TradingView Lightweight Charts（K 线买卖点、水下回撤、月度热力图、实时 Agent 轨迹与模拟盘看板）。

## 3. 明确非目标（Out-of-Scope / Backlog）

> 以下能力明确不进入 Phase 1，统一延后至 Phase 2 / `.planning/backlog/`：

- **真实券商实盘自动下单（QMT/PTrade）**：需先在纯自动模拟盘完成长期样本外真实收益验证。
- **财搭子式多专家新闻/财报 RAG 投研 Agent**：Phase 1 先立稳确定性量化与模拟盘底座，Phase 2 叠基本面与舆情风控因子。
- **沪深 300 / 中证 500 全市场个股池与美股实装**：Phase 1 聚焦 15–30 只高流动性 A 股核心 ETF 跑通全链路，美股仅锁抽象契约。
- **分钟级/高频交易、做空与融资融券杠杆、多用户权限与飞书/邮件推送**：不在 Phase 1 范围。

## 4. 技术栈与运行环境约定

- **后端 / 核心运行时**：Python 3.11+（FastAPI + LangGraph 极薄编排 + pandas/numpy）
- **数据存储**：DuckDB（列式行情与因子数仓，单一写入口）+ SQLite WAL（业务状态、交易账本与 Checkpoint）
- **前端 / 交互端**：Vite + React + TypeScript + Tailwind + TradingView Lightweight Charts
- **时区与编码基准**：全链路时间戳统一 `UTC`（ISO-8601），交易日按市场自然日 `YYYY-MM-DD`（A 股 `Asia/Shanghai`），全仓文件统一无 BOM UTF-8。
