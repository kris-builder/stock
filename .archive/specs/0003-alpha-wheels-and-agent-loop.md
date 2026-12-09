# 0003 — Phase 2：经典因子库、自进化记忆与多专家风控闭环

## 1. 问题陈述（Problem Statement）

Phase 1 已建成“数据质量门禁 → 受控信号沙箱 → Walk-Forward 与参数稳健性门禁 → 纯自动 `Decimal` 模拟盘 → 专业量化工作台”的确定性底座，但在个人实战持续迭代赚取超额收益时仍存在四项明显瓶颈：

1. **策略编写重复造轮子且受沙箱语法掣肘**：大模型每次撰写信号函数都需要从零手写均线、波动率、相关性与量价指标，不仅浪费上下文与试错次数，还容易在局部指标计算中引入边界缺陷或数值溢出。
2. **跨会话研发缺乏长期记忆沉淀**：每次新的策略研发会话各自孤立，系统无法把历史试错中总结出的市场规律、常见过拟合陷阱与当前最优（SOTA）基线带入下一轮假设，导致反复撞入同类高回撤或低稳健性坑。
3. **非结构化市场风险缺乏约束与防幻觉机制**：纯量价策略面对宏观突发性冲击、政策变化或公告异动时反应滞后；而直接让大模型做主观交易决策又极易产生数据幻觉或绕过防过拟合门禁。
4. **回测与模拟盘推进未完全同源且缺乏主动复盘**：历史回测外层循环与模拟盘日终结算仍存在各自调度入口；同时盘后缺少自动异动捕捉与通俗人话归因复盘，难以形成类似“财搭子”的“假设 → 模拟 → 复盘”个人投研闭环。

本规格面向**个人量化投资者 / Agent 开发者**，在严格保留 Phase 1 确定性撮合与防过拟合门禁的前提下，通过吸收成熟开源轮子设计（Qlib Alpha158、RD-Agent Co-STEER、TradingAgents 与 `ai-hedge-fund` 单步引擎）与财搭子交互体验，完成 Phase 2 的赚钱核心闭环升级。

## 2. 解决方案（Solution）

在不引入重型外部运行时的前提下，围绕四项核心能力完成增量架构升级，所有新能力均以可向后兼容 Phase 1 策略与契约的方式接入：

1. **Qlib 风格无量纲安全因子库与统一单步推进引擎（Factor Library & Unified Stepper）**：
   - 内置经过验证的无量纲化因子算子族（涵盖 K 线形态几何因子、多窗口动量/趋势拟合优度、波动率与分位支撑阻力、量价协同相关性等），全部采用严格截断至信号日 `t` 的历史切片与三步防泄漏预处理（无穷值清洗 → 窗口内/横截面标准化 → 缺失填补），并以只读安全工具暴露给受控信号沙箱。
   - 抽取回测循环与模拟盘日终结算共享的**统一单步推进器（`step_session`）**，支持可选风险叠加层（`RiskOverlay`）对目标权重做约束缩放，确保同一策略在历史重放与实盘日终模拟下产生字节级一致的委托、成交与净值结果。
2. **RD-Agent 风格跨运行假设与成败记忆池（Research Knowledge Memory）**：
   - 将每次策略研发迭代中的结构化假设（市场假设、经济学依据、实验观察、核心认知沉淀 `concise_knowledge`）及多维量化评估向量持久化入库，支持按 SOTA 表现标记与检索。
   - 下次启动策略研发时，按可控字符/Token 预算向 `Strategist` 与 `Reflector` 注入精炼的三元上下文：**历史失败/教训摘要 + 最近同类试错反馈 + 当前 SOTA 基线参考**。
3. **TradingAgents 多专家风控辩论与 `EvidenceStore` 强制引证（Multi-Expert Risk Overlay）**：
   - 建立**量化因子官、宏观情绪官、公告排雷官、首席风控官**四角色轻量化辩论工作流，通过防腐接口（`EvidenceProvider`）抓取并持久化可追溯的证据条目（`EvidenceRecord`）。
   - 多专家辩论的唯一合法产出是受硬约束的**风险叠加指令（`RiskOverlay`）**（包含全局风险敞口缩放因子 `exposure_scale ∈ [0.0, 1.0]`、分标的权重上限 `symbol_caps`、自然语言依据与强制绑定的 `evidence_ids`）；**任何专家观点都严禁直接越过 Walk-Forward 门禁或确定性撮合引擎生成无约束买卖指令**。
4. **财搭子式异动雷达与自然语言归因复盘（Anomaly Radar & Explainable Review）**：
   - 提供自选/持仓 ETF 异动雷达扫描，自动识别单日涨跌幅异常、成交量突增放量及账户回撤预警。
   - 每次通过/失败的 Walk-Forward 报告或模拟盘日终结算（`run-eod`）后，自动生成简明可读的中文归因复盘摘要（拆解收益主要贡献标的、拖累标的、风控叠加触发效果、交易费用损耗及下一步建议提示词），联动前端工作台呈现。

## 3. 用户故事列表（User Stories）

- **US-1（预置因子安全调用）**：As a 个人量化投资者, I want AI 策略或手工策略直接在受控沙箱中调用无未来函数的经典量价/趋势/波动率因子库, so that 策略不再从零重复编写易错指标，且保持 100% 真实无泄漏。
- **US-2（跨轮研发越跑越聪明）**：As a 个人量化投资者, I want 新一轮策略研发自动读取历史积累的假设成败教训与最优策略基线, so that 系统减少重复踩中同类高回撤或过拟合坑，用更少 Token 迭代出通过门禁的策略。
- **US-3（多专家风控降仓与强制引证）**：As a 个人量化投资者, I want 多专家顾问团在宏观冲击或重大公告风险时经过结构化辩论输出仓位缩放指令且每条依据必须附带可核验来源, so that 我既能利用基本面与舆情排雷保护净值，又不会被大模型编造消息误导。
- **US-4（统一引擎与可重放一致）**：As a 系统运维与策略开发者, I want 回测引擎与纯自动模拟盘共享同一单步推进与风险叠加逻辑, so that 我对模拟盘执行历史重放时能得到与回测完全一致的成交与 `Decimal` 净值结果。
- **US-5（自选/持仓异动感知）**：As a 个人投资者, I want 在工作台与接口一眼看到当前持有或自选 ETF 的涨跌幅、放量或回撤异动提示, so that 我能及时察觉市场风格切换并触发风控辩论或参数复检。
- **US-6（财搭子式人话复盘）**：As a 个人投资者, I want 每次模拟盘日终结算后自动获得包含盈亏归因、手续费损耗与下一步研究建议的中文复盘卡片, so that 我无需人工拆表即可理解当天赚在哪里、亏在哪里。

## 4. 实现决策（Implementation Decisions）

### 4.1 模块职责边界

| 模块 | 新增/扩展职责 | 明确不负责 |
| --- | --- | --- |
| **Quant Factor Library & Stepper** | 提供 `Alpha158` 风格无量纲安全因子目录与截至 `t` 日计算引擎；提供回测与模拟盘共用的 `step_session` 单步撮合与 `RiskOverlay` 权重钳制 | 不调用 LLM、不访问外部网络 |
| **Agent Memory & Multi-Expert Risk** | 持久化跨运行 `research_memory` 与 SOTA 检索注入；编排四角色风控辩论、`EvidenceStore` 引证校验与预算限位 | 不绕过确定性账本直接写订单/成交，不弱化 Walk-Forward 门禁 |
| **Evidence & Anomaly Provider** | 封装外部公告/资讯检索的防腐接口（`EvidenceProvider`）与 Fail-Loud 异常语义；计算自选/持仓量价及回撤异动 | 不直接决定交易仓位，不修改历史行情 |
| **Paper Ledger & Attribution Review** | 在幂等 `run-eod` 中支持可选应用最新有效 `RiskOverlay`；结算事务完成后持久化单日与回测人话归因复盘 | 不对接真实券商实盘报盘接口 |
| **API & Web Workbench** | 暴露因子目录、研发记忆、风控辩论 SSE、最新风控叠加、异动雷达与复盘归因接口；升级工作台展示（零前端资金计算） | 不在前端执行金融账本运算或直接调用第三方大模型 |

### 4.2 核心领域规则与硬约束

1. **因子计算与防未来函数铁律**：
   - 所有预置因子（`kbar` 形态族与 `rolling` 多窗口动量/趋势/波动/量价族）的任意 `t` 日特征值，**只能由 `<= t` 日的前复权日线计算**；截断末尾未来日期重新计算，已存在历史日期的因子值必须逐位完全相等。
   - 标准化与缺失填补严格按 `ProcessInf -> 窗口内或当日横截面标准化 -> Fillna` 顺序执行，严禁引入全局未来均值或未来极值。
   - Phase 1 原有纯函数签名 `generate_target_weights(history_df, current_positions, params)` 保持 100% 向后兼容；因子库同时支持直接传参注入或作为受控白名单只读模块供沙箱调用。
2. **统一单步推进器与 `Decimal` 守恒**：
   - 抽取统一推进函数 `step_session`，封装“信号获取 → 可选 `RiskOverlay` 缩放 → 与前日持仓对比生成买卖目标 → T+1/涨跌停/停牌/100 股一手/`Decimal` 撮合结算”完整逻辑。
   - 缩放规则：若启用 `RiskOverlay`，先将原始目标权重乘以 `exposure_scale`，再对指定标的截断至 `min(weight, symbol_caps[symbol])`，确保缩放后总权重仍在 `[0.0, 1.0]` 且不出现负权重。
3. **跨运行研发记忆与预算约束**：
   - 每次策略研发结束（无论 `run_completed` 或 `run_failed`）均落库结构化记忆项：市场假设、经济学理由、失败/成功核心观察（`concise_observation`）、可复用规律（`concise_knowledge`）、OOS 关键指标与 SOTA 标记。
   - 注入新会话的记忆上下文受最大条数与字符预算上限约束，只注入精炼摘要、近期相关反馈与 SOTA 基准，防止上下文膨胀与同质化重复试错。
4. **多专家风控辩论与 `EvidenceStore` 强制引证防幻觉**：
   - 辩论固定经由防腐接口 `EvidenceProvider` 获取外部证据；**若上游检索源失败，必须以 `502 EVIDENCE_SOURCE_ERROR` 显式报错（Fail-Loud）**，禁止在接口失败时伪造“未发现利空”或降级跳过并签发满仓许可。
   - 任何专家结论若引用外部事件/公告或主张收紧仓位（`exposure_scale < 1.0` 或设置 `symbol_caps`），必须附带至少一条已持久化的真实 `evidence_ids`；缺失有效引证时拒绝落库并返回 `422 EVIDENCE_REQUIRED`。
   - `RiskOverlay` 字段硬校验：`0.0 <= exposure_scale <= 1.0`、`symbol_caps` 每项满足 `0.0 <= cap <= 1.0`、失效时间 `expires_at` 必须晚于创建时间（UTC）；越界返回 `422 INVALID_RISK_OVERLAY`。
5. **异动雷达与自然语言复盘归因规则**：
   - 默认异动检测阈值（可查询时覆盖）：单日绝对涨跌幅 `>= 2.0%`（`PRICE_SPIKE` / `PRICE_DROP`）、当日成交量相对近 20 个交易日均量比 `>= 1.8x`（`VOLUME_SURGE`）、模拟账户累计回撤 `>= 10.0%`（`DRAWDOWN_ALERT`）。
   - 归因复盘内容必须严格依据账本真实数值生成（当日盈亏、主要收益贡献/拖累标的、风控缩放生效前后的目标权重差、佣金滑点合计、下一步可点击建议问题），核心指标数字与账本/报告保持一致，且按同日幂等重放只返回已记录复盘，不重复生成。

### 4.3 对外接口契约（FastAPI HTTP + SSE，向后兼容 Phase 1）

| 接口 | 方法 | 核心输入 | 核心输出 / 关键错误码 |
| --- | --- | --- | --- |
| `/api/v1/factors/catalog` | `GET` | 可选 `family`（`kbar` / `rolling`） | 预置安全因子列表（因子名、分类、默认窗口、公式说明、最小预热天数） |
| `/api/v1/research/memory` | `GET` | 可选 `sota_only`、`limit` | 跨运行结构化假设记忆条目列表（含 `concise_knowledge`、8 维评估分与是否 SOTA） |
| `/api/v1/risk/debates` | `POST` | `symbols`、`as_of_date`、`portfolio_id?`、`horizon_days?`、`Idempotency-Key` | `debate_id`、`status`（`PENDING`/`RUNNING`）；`400 MISSING_IDEMPOTENCY_KEY`、`422 VALIDATION_ERROR` |
| `/api/v1/risk/debates/{debate_id}/stream` | `GET (SSE)` | 路径参数 `debate_id`、可选 `Last-Event-ID` | 专家辩论事件流（各专家发言、引用的 `evidence_ids`、最终 `RiskOverlay` 决议、Token/USD 成本）；`404 DEBATE_NOT_FOUND`、`502 EVIDENCE_SOURCE_ERROR`、`422 EVIDENCE_REQUIRED` |
| `/api/v1/risk/overlays/latest` | `GET` | 可选 `symbol`、`as_of_date` | 当前未过期有效 `RiskOverlay` 与关联 `EvidenceRecord` 详情列表（若无则返回空叠加态） |
| `/api/v1/market/anomalies` | `GET` | 可选 `symbols`、`as_of_date`、`portfolio_id` | 触发异动告警清单（标的代码、异动类型、实测幅值、触发阈值、建议动作提示词） |
| `/api/v1/paper/portfolios/{portfolio_id}/run-eod` | `POST` | 原有参数 + 可选 `apply_risk_overlay`（默认 `false` 保持向后兼容）、`Idempotency-Key` | 原有成交与净值快照 + `applied_overlay` + `attribution_summary`（含同日幂等重放） |
| `/api/v1/paper/portfolios/{portfolio_id}/reviews` | `GET` | 路径参数 `portfolio_id`、可选 `limit` | 该账户历史自然语言归因复盘列表（按交易日倒序） |

### 4.4 存储与迁移约束

- **只增不改原则**：Phase 1 已合入的 Migrations `001`–`005` 保持不可变；Phase 2 新增表结构统一自 `006+` 按 Wave 顺序分配迁移号。
- **新增 SQLite WAL 持久化表**：
  - `research_memory`：存储跨运行策略假设、可复用规律摘要、多维评估分、关联 `strategy_id`/`version_id` 与 SOTA 标记。
  - `evidence_record`：存储外部检索证据原文摘要、来源名称、发布日期（UTC）、关联标的与只读快照哈希。
  - `risk_debate`：存储多专家风控辩论会话状态、参与专家轨迹与累计 Token/USD 成本。
  - `risk_overlay`：存储结构化风险叠加参数（`exposure_scale`、`symbol_caps_json`、绑定 `evidence_ids_json`、`expires_at`）。
  - `attribution_review`：存储模拟盘日终/回测自然语言归因复盘正文、关联交易日与核心统计快照。
- **时区与精度不变**：所有时间戳 `UTC` ISO-8601，交易日 `YYYY-MM-DD`，资金与撮合全链路仍为精确 `Decimal`。

## 5. 测试决策（Testing Decisions）

- **唯一主测试接缝**：沿用 **FastAPI HTTP + SSE 应用入口**（进程内直接驱动真实 FastAPI 应用、因子计算器、统一 `step_session`、受控沙箱、跨运行记忆库、多专家风控编排、异动扫描器与隔离临时 DuckDB/SQLite 库）。
- **外部依赖替身（仅三处外缘边界）**：
  1. `MarketDataSource` Stub：提供确定性 A 股 ETF 日线夹具（含大涨/大跌与倍量放量序列以触发异动雷达）。
  2. `EvidenceProvider` Stub：返回脚本化公告/宏观新闻证据列表，以及显式模拟外部源不可用故障（触发 `502 EVIDENCE_SOURCE_ERROR`）。
  3. `LLMProvider` Stub：返回脚本化的策略生成代码、结构化反思记忆与四角色风控辩论结论（覆盖正常合法叠加、缺失 `evidence_ids` 的幻觉响应与越界缩放比例响应）。
- **前端补充验证接缝**：Vitest 契约与静态组件渲染测试（验证新增接口 DTO 类型、风控摘要卡片、证据来源列表、异动徽章与归因复盘渲染，严格保持零前端资金计算）。
- **必须覆盖的核心外部可观测行为**：
  1. **因子零未来函数验证**：缩短区间末尾窗口重新计算因子，历史交集日期特征值逐一严格相等；`ProcessInf -> ZScore -> Fillna` 对极端波动与停牌零成交不产生 `NaN/Inf`。
  2. **统一单步引擎同源等价性**：同一策略与同一 `RiskOverlay` 序列下，通过回测接口与连续多日调用 `/run-eod` 所得的订单、成交股数、现金与净值误差为零（`Decimal` 完全相等）。
  3. **跨运行记忆注入验证**：第一次研究沉淀 `concise_knowledge` 后，第二次 `/research/runs` 可见历史摘要/SOTA 被真实组装进模型上下文并受预算裁剪保护。
  4. **多专家风控引证与 Fail-Loud 边界**：无有效 `evidence_ids` 的风控缩仓指令被 `422 EVIDENCE_REQUIRED` 拦截；`exposure_scale` 超出 `[0, 1]` 被 `422 INVALID_RISK_OVERLAY` 拒绝；外部证据源超时/故障返回 `502 EVIDENCE_SOURCE_ERROR`；合法 `RiskOverlay` 在 `/run-eod` 开启 `apply_risk_overlay=true` 时按比例缩减目标买单且同日重放保持严格幂等。
  5. **异动雷达与复盘归因闭环**：涨跌超 2% 或放量超 1.8x 均能准确命中 `/market/anomalies`；`/run-eod` 结算后 `/reviews` 可立即查到当期结构化数字一致的自然语言复盘。
  6. **Phase 1 向后兼容性**：现有 Phase 1 策略未调用因子库、未开启 `apply_risk_overlay` 时，原有回测与模拟盘行为及 65 个回归用例 100% 保持通过。

## 6. 范围之外（Out of Scope）

以下能力已记录于 `.planning/backlog/`，明确不纳入本规格（拟归属后续 Phase 3 演进）：

- 美股 `MarketAdapter` 实装（Yahoo Finance / Alpaca / Polygon 数据清洗）与美股 T+0 模拟盘。
- A 股沪深 300 / 中证 500 宽基成分股池及财务报表（PE/ROE/现金流）清洗选股。
- 飞书 / 微信 / Telegram / 邮件每日定时盘后日报推送与自动化后台定时巡检调度器。
- 真实券商实盘自动报盘执行通道（QMT / PTrade / QuantConnect LEAN / Alpaca）。
- 分钟级/高频盘中撮合、做空与融资融券杠杆交易。

## 7. 补充说明（Further Notes）

- **成本可控原则**：多专家风控辩论仅在用户主动触发或检测到账户异动告警时按需执行，不默认绑定到每次普通回测，并通过字符预算上限与 `estimated_cost_usd` 落库防止单次运行 Token 失控。
- **收益真实性底线**：所有来自 `TradingAgents` 的宏观或舆情因子都仅作为**风险仓位调节层（只能收缩风险敞口 `[0.0, 1.0]`）**，绝不放松 Phase 1 已锁定的 OOS 夏普、回撤与参数稳健性晋升门禁。
