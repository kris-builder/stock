# 02 — 经典因子库与自进化多 Agent 架构参考

> 源码实证来源：
> - `microsoft/qlib`（`qlib/contrib/data/handler.py`、`qlib/contrib/data/loader.py`）
> - `microsoft/RD-Agent`（`rdagent/scenarios/qlib/proposal/quant_proposal.py`、`bandit.py`）
> - `TauricResearch/TradingAgents`（`src/engine/engine.ts`）

---

## 1. `microsoft/qlib`：`Alpha158` 因子分类与预处理铁律

从 `qlib/contrib/data/loader.py`（`Alpha158DL`）与 `handler.py`（`DataHandlerLP`）源码中，可直接提取出经过大规模 A 股检验的 **4 大类无量纲因子体系** 与 **3 步标准化流程**：

### 1.1 `Alpha158` 四大因子家族（全部无量纲化，消除绝对价格量纲偏差）
1. **K 线形态几何特征（`kbar`，9 个核心指标）**：
   - `KMID = (close - open) / open`（实体涨跌幅）
   - `KLEN = (high - low) / open`（日内振幅）
   - `KMID2 = (close - open) / (high - low + 1e-12)`（实体占振幅比，衡量多空主导度）
   - `KUP = (high - max(open, close)) / open`、`KUP2`（上影线比例，抛压）
   - `KLOW = (min(open, close) - low) / open`、`KLOW2`（下影线比例，承接力）
   - `KSFT = (2*close - high - low) / open`、`KSFT2`（收盘重心偏移）
2. **多窗口滚动统计特征（`rolling`，默认窗口 `[5, 10, 20, 30, 60]`）**：
   - **动量与趋势强度**：`ROC(d)`（d 日收益率）、`MA(d)/close`（均线偏离）、`BETA(d)`（线性回归斜率/现价）、`RSQR(d)`（趋势拟合优度 $R^2$，区分真趋势与乱震荡）、`RESI(d)`（趋势残差）。
   - **波动与支撑阻力分位**：`STD(d)/close`（波动率）、`MAX(d)/close`、`MIN(d)/close`、`QTLU(d)`（80% 分位）、`QTLD(d)`（20% 分位）、`RANK(d)`（当前价在过去 d 日百分位）、`RSV(d)`（未成熟随机值 `(close - min_low) / (max_high - min_low)`）、`IMAX/IMIN/IMXD`（Aroon 创新高/新低距今天数差）。
   - **量价协同与强弱指标**：`CORR(d)`（收盘价与对数成交量相关性）、`CORD(d)`（收益率与放量率相关性）、`CNTP/CNTN/CNTD(d)`（涨/跌天数占比差）、`SUMP/SUMN/SUMD(d)`（类 RSI 涨跌幅比）、`VMA(d)`/`VSTD(d)`/`WVMA(d)`（成交额加权波动率）、`VSUMP/VSUMN/VSUMD(d)`（量能 RSI）。

### 1.2 数据预处理三步纪律（防泄漏与防极值炸裂）
`DataHandlerLP` 严格区分 **训练期拟合（`fit_start_time` / `fit_end_time`）** 与 **推理期变换**：
1. `ProcessInf`：先清洗除零造成的 `inf`/`-inf`；
2. `ZScoreNorm` / `CSZScoreNorm`（横截面 Z-Score）：按训练窗口统计量或当日横截面做标准化，绝不使用未来窗口均值方差；
3. `Fillna`：标准化之后再填补缺失值，避免先填 0 拉偏均值。

---

## 2. `microsoft/RD-Agent`：跨运行自进化架构（`QuantTrace` + Bandit）

审阅 `quant_proposal.py` 与 `bandit.py` 源码后，可以看到成熟研发 Agent **绝对不是盲目重试**，而是具备三项关键机制：

1. **8 维量化实验评价向量（`Metrics.as_vector()`）**：
   `[IC, ICIR, RankIC, RankICIR, ARR, IR, -MDD, Sharpe]`，通过可配权重映射为标量奖励 $r$，驱动 `LinearThompsonTwoArm` Bandit 动态决策下一轮探索方向（探索新因子 vs 优化组合/模型）。
2. **结构化假设契约（`QlibQuantHypothesis`）**：
   强制 Agent 每次提出策略时输出 6 个结构化字段：`hypothesis`（市场假设）、`reason`（经济学依据）、`concise_reason`、`concise_observation`（对上轮实验的观察）、`concise_justification`、`concise_knowledge`（**沉淀下来的可复用市场规律**）。
3. **SOTA 过滤的历史上下文注入**：
   `prepare_context` 不把全部冗余试错历史塞给大模型，而是只注入：**① 所有历史尝试的精炼摘要 + ② 最近一次同类尝试与反馈 + ③ 当前最优（SOTA）记录**，并用 RAG 引导前几轮先试快因子、后期避开与 SOTA 同质化的低效重复。

---

## 3. `TauricResearch/TradingAgents`：可控事件引擎与证据防幻觉

审阅 `src/engine/engine.ts` 源码提炼出 4 个高质量工程模式：
1. **标准事件信封（`EventEnvelope`）**：所有轮次事件带单调递增序号、结构化类型与唯一终态事件（`AsyncIterable<EventEnvelope>`），支持断点恢复与前端稳定渲染。
2. **`EvidenceStore` 强制引证**：研究/风控 Agent 产生的每个结论必须挂接外部工具检索到的 `EvidenceRecord` 引用，压制金融幻觉。
3. **跨会话 `Memory` + 上下文压缩（`compactionPlan`）**：会话结束提炼经验教训写入 `Memory`，长对话触发自动摘要替换历史消息（`HistoryChange.replaced`）避免 Token 滚雪球。
4. **预算硬限位（`Limits` / `requestChars`）**：在调用模型前计算字符/Token 预算与最大委派深度。

---

## 4. 对本项目 Phase 2 的直接设计指导

1. **内置 `backend/quant/factors.py`**：直接按 `Qlib Alpha158` 子集（`kbar` + `ROC/MA/STD/RSQR/RSV/CORR/SUMD`）实现纯向量化、严格截至 `t` 日切片的安全因子库并暴露给 `SandboxRunner`，彻底解放 `Strategist` 不再手写底层统计且不受 `.append`/`.sort` 限制。
2. **升级 `backend/agent/` 为跨运行自进化闭环**：给 `research_run` 加上类似 `RD-Agent` 的 `concise_knowledge` 持久化表与 SOTA 检索注入，让第 10 次研究自动避开前 9 次踩过的过拟合或高回撤坑。
3. **引入多专家投研与 `EvidenceStore`**：借鉴 `TradingAgents` 建基本面/新闻/宏观/风控辩论节点，但其输出仅作为 **风险评分 / 仓位缩放开关（`0.0 ~ 1.0`）** 传入确定性组合引擎。
