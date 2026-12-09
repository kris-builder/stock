# 01 — 量化引擎与模拟盘账本架构参考

> 源码实证来源：
> - `virattt/ai-hedge-fund` v2（`hedge_fund/README.md` 及 `pipeline/`、`paper/`、`brokers/`、`signals/`、`portfolio/`、`risk/` 模块设计）
> - `HKUDS/AI-Trader`（`README_ZH.md` 及 `service/server/`、`service/frontend/` 架构拆分）

---

## 1. `ai-hedge-fund` v2 核心设计精粹

### 1.1 三层投研抽象：`FUND -> STRATEGY -> MODEL`
成熟系统不把策略代码和标的池死绑，而是拆成严格正交的三层：
- **`MODEL`（`AlphaModel`）**：唯一统一接口 `predict(ticker, date, data_client) -> Signal`，输出统一为 `value ∈ [-1.0, +1.0]` 置信度 + `reasoning` + `components` + `metadata`。
  - **主观多智能体（Discretionary）**（如巴菲特、芒格、格雷厄姆风格 LLM Persona）与 **系统化量化模型（Systematic）**（如财报漂移 PEAD、动量因子）实现完全相同的接口，**对上层组合引擎完全透明**。
- **`STRATEGY`（Pod）**：把多个 `AlphaModel` 按权重或融合策略组合成目标权重（`portfolio/` 支持多头偏置或市场中性，并通过 `risk/` 硬钳制单标的上限与总敞口上限）。
- **`FUND`（Desk）**：管理多个 `STRATEGY` 的资金切分与净敞口总风控，在运行回测或部署模拟盘时才传入具体标的池 `--universe`。

### 1.2 回测与模拟盘共用单一 `advance()` 引擎
`ai-hedge-fund` v2 最核心的工程纪律：
- **单一推进动词 `advance(fund, state, session, broker, data, universe)`**，在两个阶段执行：
  1. `assess_fund` -> 生成 `DecisionRecord`（基于截至 T 日收盘的数据，**T 日决策、T+1 日执行**）；
  2. `execute_decision` -> 通过 `Broker` 协议（`SimBroker` 内存撮合 / `PaperBroker` 持久化账本）生成 `CycleRecord`。
- **同代码路径保证真实性**：历史回测只是把 `advance()` 在历史交易日上循环一遍；实盘模拟盘每次收盘只调用一次 `advance()`，因此**模拟盘重放与历史回测结果字节级一致**，不会出现“回测一套逻辑、模拟盘另一套逻辑”的隐性偏差。

### 1.3 只追加哈希链账本与 Fail-Loud 对账熔断
- **哈希链只追加账本（Append-Only Hash-Chained Ledger）**：每个交易日一条 `SessionRecord`，记录前一记录哈希，重放时验证链完整性，拒绝任何篡改痕迹。
- **账本与券商状态严格对账**：`tick` 先把账本重放成内存状态，再与当前持仓/现金账簿比对；一旦发现不一致直接抛出 `BookMismatch` 并触发 `halt` 熔断开关（`control.json`），宁可停机也不在错账状态下继续自动交易。
- **Fail-Loud 数据原则**：基础设施/网络故障必须显式抛错，绝不静默返回空数组（静默空数组会伪装成“无交易信号”污染回测）。

---

## 2. `HKUDS/AI-Trader` 工程拆解与实验管理

### 2.1 Web API 与后台 Worker 进程解耦
`AI-Trader` 在演进到生产级后明确做了进程拆分：
- **FastAPI Web 服务**：只负责轻量化查询、触发提交与 SSE/健康检查，保证页面永远毫秒响应；
- **独立后台 Worker 进程**：行情刷新、收益历史重算、日终模拟结算（`run-eod`）、市场舆情抓取与定时巡检全部下沉至独立后台 Worker 并带限速保护。

### 2.2 实验变体追踪与实盘无污染基准
- 每个策略或 Agent 变体绑定独立实验键，统一对比 **参与率、交易笔数、实时浮盈/浮亏、最大回撤**，避免只看单日收益或事后挑最好的一条曲线展示。
- 外部价格源做多级降级（主源限流或无数据自动切换备用源，并记录曝光/来源审计）。

---

## 3. 对本项目的落地映射

| 借鉴点 | 对本项目当前代码的审计结论 | Phase 2 落地路径 |
| --- | --- | --- |
| **统一 `AlphaModel` 输出 `[-1, +1]`** | 目前 Phase 1 策略直接返回 `{symbol: weight}`，不利于把 Phase 2 基本面/舆情多空观点和量化因子信号融合 | 保留 Phase 1 沙箱兼容性，在 `backend/quant/` 新增 `AlphaSignal`（`[-1, +1]` 观点分数 + 置信度）与 `RiskOverlay` 仓位缩放接口，由组合层统一转目标权重 |
| **回测与模拟盘统一推进逻辑** | 目前 `backtest.py` 与 `paper/service.py` 已共享 `matching.Portfolio`，但外层日期推进循环仍是两套代码 | 抽出一层单步推进器 `step_session()`，让历史回测循环与 `paper` 单日结算调用同一单步逻辑 |
| **Web 与日终/同步 Worker 分离** | 目前 `backend/app.py` 用单线程 `ThreadPoolExecutor` 处理 DuckDB 写，长耗时同步仍阻塞 API 任务 | 在 Phase 2 引入轻量后台调度任务（盘后自动拉 AKShare/Baostock + 自动触发 `PAPER_ACTIVE` 账户 `run-eod`） |
