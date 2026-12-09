# 0002 — 个人量化投研与纯自动模拟盘 Agent（Phase 1 MVP）

## 1. 问题陈述（Problem Statement）

个人投资者在尝试量化投资与 AI 辅助决策时面临两类核心痛点：

1. **纯对话投研难以验证盈利**：通用财经大模型或“多角色研报助手”容易停留在定性观点与叙事层面，缺乏确定性的历史回测、交易成本核算与模拟盘净值跟踪，无法客观验证想法是否真的能跑赢基准。
2. **自由生成回测代码极易作弊与过拟合**：让大模型直接编写完整回测脚本时，高频出现未来函数（使用未来价格生成当日信号）、忽略 A 股 T+1 / 涨跌停 / 100 股一手 / 费用滑点，或在全量历史数据上反复调参导致样本外失效。

本规格面向**个人量化投资者 / Agent 开发者**，在 Phase 1 构建端到端可验证的**量化研究 + 样本外门禁 + 纯自动模拟盘**闭环，以 A 股高流动性核心 ETF 池为首个验证标的池，同时为 Phase 2 扩展个股池、多专家投研 RAG 与美股市场预留统一契约。

## 2. 解决方案（Solution）

构建由 **专业量化 Web 工作台（Vite + React + TradingView Lightweight Charts）+ 后端服务（FastAPI）+ LangGraph 极薄状态编排 + 确定性量化与模拟盘引擎 + DuckDB（列式行情数仓）+ SQLite WAL（交易账本）** 组成的个人量化 Agent 系统：

1. **统一市场适配、数据质量门禁与本地列式数仓**：通过 `MarketAdapter` 隔离外部数据源与市场规则；Phase 1 接入免费开源 A 股数据源（AKShare 主 + Baostock 交叉校验/兜底），入库前强制执行**数据质量门禁**（交易日缺口、非正价格、复权跳变异常校验），通过后经单一写入口持久化至 DuckDB（支撑向量化宽表扫描与横截面因子计算），脏数据直接阻断回测与模拟盘。
2. **确定性引擎与受控信号沙箱分离**：撮合、A 股 T+1 冻结、涨跌停拒单、停牌拒单、100 股一手取整、佣金/滑点与资金账本由**固定确定性引擎**全权掌控；Agent 仅通过 `SandboxRunner` 接口在受控沙箱中运行纯信号函数（仅接收截至 `t` 日的历史切片），从结构上杜绝未来函数与账本篡改。
3. **LangGraph 研发与反思闭环**：用户输入自然语言策略想法后，状态机按 `Strategist -> SandboxValidator -> BacktestEvaluator -> Reflector` 流转（最多自动反思迭代 3 轮），记录策略族累计试错次数（防多重检验过拟合），并通过 SSE 向前端实时推送节点状态、工具调用轨迹与 Token/成本统计。
4. **高标准防过拟合晋升门禁**：所有策略必须通过**滚动向前验证（Walk-Forward）+ 参数稳健性检验（±10% 微调不崩塌）+ 分市况/水下回撤体检**并满足硬性风控门槛，才允许从 `DRAFT` / `VERIFIED` 晋升为 `PAPER_ACTIVE`。
5. **纯自动模拟盘闭环**：策略上架后，每日收盘触发幂等日终批处理（`as_of_date`），严格按次日开盘/收盘约定价格自动撮合记账，输出每日净值、水下回撤曲线、月度收益热力图、相对基准（沪深 300 ETF）超额收益与逐笔归因。

## 3. 用户故事列表（User Stories）

- **US-1（行情同步）**：As a 个人投资者, I want 一键或定时同步 A 股核心 ETF 池的日线历史行情到本地数仓, so that 后续回测与模拟盘可在离线、可复现、毫秒级环境下运行。
- **US-2（自然语言生成与迭代策略）**：As a 个人投资者, I want 在 Web 工作台用自然语言描述交易想法（如“动量+低波动 ETF 轮动”）并实时看到 Agent 的思考、写代码、报错修复与回测轨迹, so that 我无需手工编写样板回测代码即可快速验证量化假设。
- **US-3（防作弊与安全沙箱）**：As a 个人投资者, I want 系统自动拦截策略代码中的非法导入、文件/网络访问、超时死循环与未来函数, so that 任何回测结果都是真实可信且安全的。
- **US-4（样本外严格评估与晋升门禁）**：As a 个人投资者, I want 系统将回测强制拆分为样本内（IS）与样本外（OOS），并按 A 股真实交易规则扣减费用和滑点，只有通过 OOS 门槛的策略才允许上架模拟盘, so that 我不会被过拟合曲线误导。
- **US-5（纯自动模拟盘运行与幂等重跑）**：As a 个人投资者, I want 上架后的策略在每个交易日盘后自动执行调仓并更新模拟盘净值与持仓, 且同一交易日重复触发不会产生重复成交, so that 我能零情绪干扰地长期观察真实模拟收益。
- **US-6（策略复盘与模型成本透明）**：As a 个人投资者与开发者, I want 在工作台查看策略回测曲线、模拟盘相对基准的超额收益/回撤归因，以及每次 Agent 运行的节点耗时、Token 用量与估算成本, so that 我能客观评估策略表现并控制大模型调用开销。

## 4. 实现决策（Implementation Decisions）

### 4.1 模块职责边界

| 模块 | 核心职责 | 明确不负责 |
| --- | --- | --- |
| **Market Data & Adapter** | 定义 `MarketAdapter` 抽象接口（A 股 ETF 实现 + 美股占位契约）、AKShare 主 + Baostock 兜底同步、数据质量门禁校验与 DuckDB 单写口入库 | 不含策略逻辑或下单决策 |
| **Quant Execution & Backtest Engine** | 确定性日频撮合（T+1、涨跌停、停牌、100 股一手、费用/滑点）、滚动 Walk-Forward 验证、参数稳健性检验、分市况与水下回撤归因 | 不调用 LLM、不执行不受控外部代码 |
| **Signal Sandbox** | `SandboxRunner` 抽象接口（Phase 1 为 AST 白名单 + 隔离进程 + 超时/内存限制，预留容器/WASM 替换点）与逐日历史窗口切片防未来函数 | 不管理资金账本或持久化 |
| **Agent Orchestrator（LangGraph）** | 极薄多节点状态机、Checkpointer 断点持久化、OpenAI 兼容多模型路由、试错次数/Token/成本计量、SSE 事件流发射 | 不绕过确定性引擎直接写成交记录 |
| **Paper Trading Ledger** | 维护活跃策略模拟账户（现金、持仓、冻结股数、订单、成交、每日净值快照），支持按 `as_of_date` 幂等执行 | 不对接真实券商实盘下单 |
| **API & Web Workbench** | FastAPI HTTP + SSE 契约暴露；Vite + React + TradingView Lightweight Charts 专业量化工作台（K 线买卖点、水下回撤、月度热力图、Agent 轨迹） | 前端不计算资金/净值，仅消费后端口径 |

### 4.2 核心领域规则与硬约束

1. **A 股 ETF 撮合规则（确定性锁定）**：
   - **交易单位**：买入数量必须为 `100` 股整数倍（向下取整）；卖出允许清仓全部可用持仓。
   - **T+1 约束**：当日买入成交的份额计入 `frozen_qty`，当日不可卖出，下一交易日开盘前自动解冻转入 `available_qty`（Phase 1 统一按保守 T+1 建模，后续可按标的元数据细化跨境/债券 ETF 的 T+0 标记）。
   - **涨跌停与停牌**：若次日撮合价触及涨停（涨停板买单拒单）或跌停（跌停板卖单拒单）或标的停牌，订单状态记为 `REJECTED` 并记录明确 `reject_reason`，不得强制成交。
   - **费用与滑点**：默认 ETF 免印花税，双边佣金按可配费率（默认 `0.0003`，最低 `5.00` 元/笔）+ 可配单边滑点（默认 `5 bps`）。
   - **数值精度**：所有资金、价格、持仓份额与费用在账本层严禁使用裸浮点数累加，统一使用精确十进制（`Decimal`）存储与结算。
2. **受控信号沙箱契约**：
   - 策略代码必须实现标准签名 `generate_target_weights(history_df, current_positions, params) -> dict[str, float]`。
   - `history_df` 仅包含截至信号生成日 `t` 收盘的历史行；目标权重之和必须满足 `0.0 <= sum(weights) <= 1.0` 且单项权重非负（Phase 1 仅支持多头现货，禁止做空与杠杆）。
   - 静态 AST 检查禁止 `os`、`sys`、`subprocess`、`socket`、`open`、`eval`、`exec`、`__import__` 等高危节点，仅白名单放行 `math`、`numpy`、`pandas` 及框架预置技术指标库；单次沙箱执行超时默认 `5s`。
3. **高标准防过拟合晋升门禁（Walk-Forward + 稳健性）**：
   - **滚动向前验证（Walk-Forward）**：强制按时间顺序切分至少 3 段连续滚动样本外（OOS）窗口（每段不少于 90 个交易日），汇总全样本外拼接曲线，避免单段牛市掩盖策略失效。
   - **参数稳健性检验**：对策略声明的关键数值参数执行 `±10%` 扰动复测，若扰动后 OOS 夏普比率相对基线断崖下跌超过 `40%` 或收益由正转大幅亏损，判定为“针尖过拟合”并拒审。
   - **多重检验透明化**：同一策略族累计回测/反思尝试次数（`trials_count`）强制落库展示；晋升 `PAPER_ACTIVE` 的默认硬门槛（可配置但不可跳过）：汇总 OOS 夏普 `>= 0.8` 或 OOS 相对基准（`510300.SH`）超额年化 `> 0`，且 OOS 最大回撤 `<= 15%`，且参数稳健性检验通过，且 OOS 有效成交笔数 `>= 6`。
4. **数据质量门禁（Data Hygiene）**：
   - 行情入库前必须通过连续性校验（对照交易日历缺失天数检测）、价格合法性（OHLC `> 0` 且 `high >= max(open, close) >= min(open, close) >= low`）与复权异常跳变检测；校验失败返回 `422 DATA_QUALITY_VIOLATION` 并阻断覆盖污染本地数仓。
5. **策略生命周期状态机**：
   - `DRAFT` -> `BACKTESTING` -> `GATE_FAILED`（可触发反思迭代生成新版本）或 `VERIFIED` -> `PAPER_ACTIVE` -> `PAUSED` / `ARCHIVED`。
   - 仅 `VERIFIED` 状态允许上架至 `PAPER_ACTIVE`；策略代码不可原地修改，任何迭代生成新 `strategy_version`。

### 4.3 对外接口契约（FastAPI HTTP + SSE）

| 接口 | 方法 | 核心输入 | 核心输出 / 关键错误码 |
| --- | --- | --- | --- |
| `/api/v1/market/sync` | `POST` | `market`（默认 `CN_ETF`）、`symbols?`、`start_date`、`end_date`、`Idempotency-Key` | 同步结果摘要（新增/更新行数、最新交易日）；`400 INVALID_DATE_RANGE`、`502 UPSTREAM_DATA_ERROR` |
| `/api/v1/market/bars` | `GET` | `symbol`、`start_date`、`end_date`、`adjust`（默认 `qfq`） | 日线 OHLCV 与复权元数据；`404 SYMBOL_NOT_FOUND` |
| `/api/v1/research/runs` | `POST` | `prompt`、`universe_id`、`model_profile?`、`max_iterations?`（上限 3） | `run_id`、`status`；`422 VALIDATION_ERROR` |
| `/api/v1/research/runs/{run_id}/stream` | `GET (SSE)` | 路径参数 `run_id` | 实时事件流：`node_started`、`tool_called`、`sandbox_result`、`backtest_completed`、`reflection_triggered`、`run_completed`、`run_failed`（均附带 `token_usage` 与 `estimated_cost_usd`） |
| `/api/v1/strategies/{strategy_id}/backtest` | `POST` | `version_id`、`start_date`、`end_date`、`initial_cash` | 完整 IS/OOS 指标、净值曲线、交易明细、门禁判定结果；`400 SANDBOX_VIOLATION`、`408 SANDBOX_TIMEOUT` |
| `/api/v1/strategies/{strategy_id}/promote` | `POST` | `version_id`、`initial_cash`、`Idempotency-Key` | 模拟盘账户 `portfolio_id` 与状态 `PAPER_ACTIVE`；`409 GATE_NOT_PASSED`、`409 ALREADY_ACTIVE` |
| `/api/v1/paper/portfolios/{portfolio_id}/run-eod` | `POST` | `as_of_date`、`Idempotency-Key` | 当日生成信号、成交/拒单记录、更新后净值与回撤快照；`409 NOT_TRADING_DAY`、`409 ALREADY_SETTLED`（同日幂等返回原快照） |
| `/api/v1/paper/portfolios/{portfolio_id}/dashboard` | `GET` | 路径参数 `portfolio_id` | 当前现金、持仓（含可用/冻结）、累计净值曲线 vs 基准曲线、最大回撤、成交历史 |

### 4.4 存储与时区约束

- **双库分工**：行情时序表（`market_bars_daily`、`trading_calendar`）存 **DuckDB** 以支撑毫秒级向量化读取；业务状态与审计账本（`strategy`、`strategy_version`、`research_run`、`backtest_report`、`paper_portfolio`、`paper_order`、`paper_fill`、`paper_nav_snapshot`、`operation_receipt`）存 **SQLite**（ACID 事务）。
- **时区与主键**：全链路时间戳统一 `UTC` 存储（ISO-8601），交易日字段统一使用业务自然日 `YYYY-MM-DD`（A 股按 `Asia/Shanghai` 市场日历对齐）；所有对外标识采用 UUIDv7 / ULID，不暴露自增整数主键。

## 5. 测试决策（Testing Decisions）

- **唯一主测试接缝**：**FastAPI HTTP + SSE 应用入口**（进程内直接驱动真实 FastAPI 应用、LangGraph 状态机、受控沙箱、确定性回测/模拟盘引擎与独立临时 DuckDB/SQLite 数据库）。
- **外部依赖替身（仅两处边界）**：
  1. `MarketDataSource` Stub：注入确定性本地 A 股 ETF 历史行情夹具（覆盖正常行情、涨停板、跌停板、停牌、跨日 T+1）。
  2. `LLMProvider` Stub：注入脚本化模型响应（覆盖首次生成即通过、首次触发沙箱安全/语法报错后自动反思修复、样本外不达标触发迭代直至达标或超限终止）。
- **必须覆盖的外部可观测行为**：
  1. **行情同步与幂等**：同步接口正确落库，重复同步同一区间不产生重复行。
  2. **沙箱安全与防未来函数**：策略尝试导入 `os`/读文件/访问未来日期索引或返回非法权重（负值、总和 > 1）时，返回 `400 SANDBOX_VIOLATION`；死循环触发 `408 SANDBOX_TIMEOUT`。
  3. **A 股撮合真实性**：验证 T+1 当日不可卖、涨停买单被拒、跌停卖单被拒、停牌被拒、100 股一手向下取整、佣金最低 5 元与滑点扣减后现金账本精确守恒。
  4. **IS/OOS 门禁与反思流转**：OOS 不达标策略调用 `/promote` 被 `409 GATE_NOT_PASSED` 拦截；SSE 流按序输出节点事件与非零 Token 统计。
  5. **纯自动模拟盘幂等与连续性**：对同一 `as_of_date` 重复调用 `/run-eod` 不会重复下单扣款；连续多交易日推进后，净值曲线、回撤与基准超额计算准确。

## 6. 范围之外（Out of Scope）

以下能力明确归入 Phase 2 或 `.planning/backlog/`，不在本规格交付范围内：

- 真实券商实盘下单接口对接（QMT / PTrade / 券商交易 API）。
- 财搭子式多专家新闻/财报/公告 RAG 投研 Agent 与舆情风控因子。
- A 股全市场个股（沪深 300 / 中证 500 成分股）基本面财务数据清洗与多因子选股。
- 美股 `MarketAdapter` 实际数据源接入与美股模拟盘（Phase 1 仅锁定抽象接口契约）。
- 飞书 / 微信 / Telegram / 邮件每日定时推送与多用户权限体系（Phase 1 面向单用户本地部署）。
- 分钟级/高频盘中交易与做空/融资融券杠杆交易。

## 7. 补充说明（Further Notes）

- **单用户本地部署前提**：Phase 1 默认运行在个人本机环境，不引入复杂多租户鉴权，但所有写入口仍保留 `Idempotency-Key` 规范，方便后续演进为云端多用户服务。
- **反过拟合纪律**：若未来在 Phase 1 模拟盘运行中发现策略连续失效，严禁放宽 OOS 门禁阈值“强行上架”，应通过新增因子/改进信号或进入 Phase 2 叠加基本面/舆情风控来解决。
