# Mature Quant & AI Trading Reference Library (`reference/`)

> 本目录沉淀了对 **7 个成熟量化与 AI 交易项目**（6 个开源项目一手源码审阅 + 「财搭子」成功商业产品拆解）的实证结论，并与本项目 Phase 1 现状逐项对标，用于指导**立即可做的 UI/图表/精度修复**与 **Phase 2 核心引擎与自进化 Agent 升级**。

## 1. 已审阅对标项目与核心路径

| 项目 | 仓库地址 | 本次实证审阅的核心源码路径 | 最值得吸收的长板 | 对应参考文档 |
| --- | --- | --- | --- | --- |
| **`virattt/ai-hedge-fund` (v2)** | https://github.com/virattt/ai-hedge-fund | `hedge_fund/README.md` (`pipeline/`, `paper/`, `brokers/`, `signals/`, `portfolio/`, `risk/`) | `FUND -> STRATEGY -> MODEL` 三层架构；回测与模拟盘共用单一 `advance()` 动词；只追加哈希链账本与对账熔断 | [01-quant-architecture-and-ledger.md](01-quant-architecture-and-ledger.md) |
| **`HKUDS/AI-Trader`** | https://github.com/HKUDS/AI-Trader | `README_ZH.md`, `service/frontend/src/` | FastAPI Web 服务与后台价格/结算/情报 Worker 解耦；多变体实验对比与实盘无污染评测 | [01-quant-architecture-and-ledger.md](01-quant-architecture-and-ledger.md) |
| **`microsoft/qlib`** | https://github.com/microsoft/qlib | `qlib/contrib/data/handler.py`, `qlib/contrib/data/loader.py` | `Alpha158DL` / `Alpha360DL` 无量纲因子体系与 `ProcessInf -> ZScoreNorm -> Fillna` 标准化流水线 | [02-factors-and-self-evolving-agent.md](02-factors-and-self-evolving-agent.md) |
| **`microsoft/RD-Agent`** | https://github.com/microsoft/RD-Agent | `rdagent/scenarios/qlib/proposal/quant_proposal.py`, `bandit.py` | 8 维实验指标 + 汤普森采样 Bandit（`factor` vs `model`）+ 结构化 SOTA 过滤进化记忆 | [02-factors-and-self-evolving-agent.md](02-factors-and-self-evolving-agent.md) |
| **`TauricResearch/TradingAgents`** | https://github.com/TauricResearch/TradingAgents | `src/engine/engine.ts` | 有序 `EventEnvelope` 事件信封、`EvidenceStore` 证据溯源、跨会话 `Memory`、上下文压缩与调用预算硬限制 | [02-factors-and-self-evolving-agent.md](02-factors-and-self-evolving-agent.md) |
| **`freqtrade/frequi`** | https://github.com/freqtrade/frequi | `src/components/charts/CandleChart.vue` | 专业多子图 K 线设计（主图 + 成交量子图 + 初始可视蜡烛数 + 右侧留白 + 紧凑信号标记 + `formatDecimal`） | [03-trading-charts-and-ui-standards.md](03-trading-charts-and-ui-standards.md) |
| **「财搭子」（智策领航）** | https://facaidazi.com | 商业产品拆解（多智能体卡片流、动态提示词、认知复盘闭环） | “卡片摘要 + 对话 + 看板”混合交互、工具优先防幻觉、每日动态提示词、持仓异动雷达与复盘归因 | [04-caidazi-product-and-agent-ux.md](04-caidazi-product-and-agent-ux.md) |

## 2. 跨项目提炼的 5 条工程共性铁律

1. **严格 Point-in-Time 与 T -> T+1 隔离**：所有严肃量化核心都把“信号日只能看到截至当日已公布的数据”和“T 日收盘决策、T+1 日开盘/收盘成交”做成结构性不可绕过约束（`ai-hedge-fund` 的 `filing date` 过滤与 `advance()`、`qlib` 的 `fit_start_time`/`fit_end_time` 切分）。
2. **LLM 只产出观点与假设，确定性代码掌管仓位、风控与账本**：`ai-hedge-fund` 明确写出 *"The LLM never touches the trade"*；`RD-Agent` 只生成因子/模型假设，评估由 Qlib 确定性执行；`TradingAgents` 用 `EvidenceStore` 强制观点有据可依。
3. **回测与模拟盘必须共享同一撮合核心**：`ai-hedge-fund` 让回测和模拟盘调用同一个 `advance()` 推进单期状态，确保历史回测与每日模拟盘结果字节级一致。
4. **实验轨迹、证据与记忆决定 Agent 能否自进化**：`RD-Agent` 的 `QuantTrace` + `EnvController`（Bandit）与 `TradingAgents` 的 `Memory` + `EvidenceStore`，让系统在连续试错后越跑越准，而不是每次从零盲猜。
5. **交易员级图表与严格金融数值格式化**：`frequi` 在 `CandleChart.vue` 中强制区分主图/成交量子图、默认仅缩放展示最近 N 根 K 线、保留右侧呼吸空间（`scrollPastLength`）、紧凑提示框及 `formatDecimal` 显示裁剪，避免长小数刷屏或 400+ 根蜡烛被压成一根线。

## 3. 本项目现状与成熟项目差距对照矩阵

| 维度 | 我们 Phase 1 现状 | 成熟项目标准 | 行动优先级 |
| --- | --- | --- | --- |
| **K 线与量化图表** | 单栏裸蜡烛图、`fitContent()` 挤压 485 根 K 线、无成交量、无均线、745 个重叠买卖文字标签、水下回撤向上画正值 | 主图 + 成交量副图 + 可开关 MA5/10/20/60 + 默认展示最近 ~100 根 + 范围切换 + 负向水下回撤 + 紧凑买卖标记 | **P0（立即修复）** |
| **前端数字展示精度** | 直接渲染后端 16~80 位 `Decimal` 原文，导致 KPI 卡片换行、表格出现横向滚动条 | 展示层严格格式化（净值/金额 `2` 位千分位、ETF 价格 `3` 位、收益率/回撤百分比 `2` 位、夏普 `2` 位），鼠标悬浮显示完整精确值 | **P0（立即修复）** |
| **对话与每日体验（对标财搭子）** | 空白输入框无引导、745 行流水账平铺、缺少持仓异动与人话复盘卡片 | 增加每日动态提示词胶囊、摘要卡片+下钻设计、持仓异动提示与盘后人话归因 | **P0/P1（UI 顺手升级 + Phase 2 深化）** |
| **Console 规范性** | 诊断页偶发 React `key` 重复告警 | 零控制台报错与警告 | **P0（立即修复）** |
| **因子武器库** | 由 Agent 手写原生 pandas（且受 AST 白名单限制不能用 `.append`/`.sort`） | 预置 `Qlib Alpha158` 风格标准化量价/动量/波动率/量价相关性因子库与 `ZScore` 处理 | **P1（Phase 2 核心）** |
| **自进化记忆与多专家** | 单次 `research_run` 内最多 3 轮反思，跨运行无记忆、无新闻/公告基本面风控 | `RD-Agent` 跨运行假设记忆 + 指标向量反馈 + `TradingAgents` 证据溯源与风险开关 | **P1（Phase 2 核心）** |
| **模拟/回测统一与 Worker 拆分** | 回测 `matching.py` 与模拟盘 `paper/service.py` 复用 `Portfolio`，但日终刷新仍与 Web 同进程 | 单一 `advance()` 推进契约 + 哈希链防篡改审计 + 独立后台定时结算 Worker | **P2（Phase 2 演进）** |
