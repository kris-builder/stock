# StockQuant Personal Investment Copilot — 里程碑与学习排期

> 主仓聚焦 **「高个人持仓定制 × 多空辩论与决策复盘」个人投资搭子 Agent**（遵循“每阶段停顿讲透 + `Pi Agent` / 字节 `DeerFlow` 源码对照 + 大厂面试实战闭环”）。
> 原 Phase 1–3 量化回测与滚动机器学习实验引擎已全部归档至 `.archive/`，纯 Python 引擎独立存放在 `E:\stocknode\python-quant-lab\`。

## 活跃路线图（V2：个人投研搭子，P0 → P2）

| 阶段 | 阶段目录 | 业务目标与面试核心技能映射 | 状态 |
| --- | --- | --- | --- |
| **`Lesson 0 & 1`** | `reference/repos/` | **源码共研前置课**：已吃透 `Pi Agent`（Code Mode / Durable Park / 事件驱动主循环 / MCP 截断）与 `DeerFlow`（Sandbox 隔离 / HITL 防篡改 / `GuardrailMiddleware`） | `done` |
| **`Phase 4`（P0）** | `.planning/phases/04-copilot-slim-and-p0/` | **产品瘦身 + PG/Redis 底座 + 任意 A 股/ETF 异动日报与财报人话拆解**：Wave 1 (`01` PG/Redis 底座与自选) → Wave 2 (`02` 财报计算与混合 RAG `∥` `03` 前端 2 页大瘦身) → Wave 3 (`04` 5 工具 MCP + SSE 对话 + 护栏与异动日报) | `in_progress` |
| **`Phase 5`（P1）** | `.planning/phases/05-debate-and-memory/` | **多空辩论冷静器 + 三表记忆与持仓诊断**：先完成 Lesson 2，随后落地 `LangGraph` 并行扇出与 `max_rounds=2` 循环辩论、轻/重模型分层路由（<=15s）、`user_portfolio`/`trade_journal`/`user_profile` 动态拼装系统提示词、确定性仓位集中度与纪律提醒 | `pending` |
| **`Phase 6`（P2）** | `.planning/phases/06-eval-review-and-cloud/` | **复盘闭环 + `FinS-Pilot` 评测集 + 2C2G 云端上线**：先完成 Lesson 3，随后落地买入逻辑对照复盘、50–100 题金融防幻觉自动化评测与 Trace 成本观测面板、2 核 2G 云服务器容器部署与飞书/邮件日报推送 | `pending` |

## Phase 4 Dependency Wave 映射

| Wave | 票据 | 依赖 | 并行策略 |
| --- | --- | --- | --- |
| Wave 1 | `01-pg-redis-infra-and-a-share-watchlist` | `None` | 底座先行（独立 Worktree） |
| Wave 2 | `02-financial-metrics-and-hybrid-rag` `∥` `03-two-page-copilot-workbench` | `01` | 前后端物理目录零重叠双路并行 |
| Wave 3 | `04-mcp-5tools-copilot-sse-and-eod-brief` | `01`, `02` | 大脑收口 + 全栈真实联调 |

---

## 后续专项升级：金融投资方向模型优化路线（全功能 Agent 开发完成后推进）

> **阶段原则**：先在 Phase 4–6 完成完整个人投资搭子 Agent 的工程闭环（工具、多空辩论、三表记忆、复盘），再集中做金融垂直方向的效果升级；工具层始终保持“参数交由大模型 + Schema 描述清晰 + 如实返回证据”，不用僵硬 Prompt 微操锁死模型规划。

| 层次 | 优化方向 | 核心做法与验收目标 | 计划落点 |
| --- | --- | --- | --- |
| **L1** | **轻/重推理模型分层路由** | 简单查价/单点核对走快模型，深度归因/产业链自主发散/多空推演路由至原生推理模型（如 `deepseek-reasoner`），依靠原生 `<think>` 推理完成多跳联想而非硬编码流程 | Phase 5 |
| **L2** | **金融领域 Context Engineering** | 将投研方法论拆为按需挂载的轻量金融 Skill（如 ETF 穿透、财务排雷、宏观/产业链传导），叠加 `user_portfolio` / `trade_journal` / `user_profile` 三表记忆，以金融视角而非机械步骤赋能模型 | Phase 5 |
| **L3** | **评测驱动闭环（`FinS-Pilot`）** | 构建 50–100 题真实 A 股/ETF 金融评测集（确定性校验 + LLM-as-Judge），量化工具选参准确度、数值零幻觉、产业链发散深度、出处时效与合规边界，用数据指导迭代 | Phase 6 |
| **L4** | **金融权重级优化（SFT + GRPO）** | 参考 `Fin-R1` 两阶段范式，沉淀本系统高分多跳工具调用与投研思维链轨迹，做 LoRA SFT 蒸馏与可验证奖励 GRPO 强化学习实验，在 `FinS-Pilot` 上与旗舰推理模型跑 AB 对比 | Phase 6+ |

---

## 已归档历史里程碑（V1 量化引擎阶段，已冻结移出）

| 阶段 | 归档位置 | 说明 | 状态 |
| --- | --- | --- | --- |
| `Phase 01–03` | `.archive/phases/` & `.archive/specs/` | A 股 5-ETF 沙箱回测、因子库、模拟盘账本及 `Ridge`/`LightGBM` 滚动训练与门禁（已验证收官，核心 Python 代码独立备份于 `E:\stocknode\python-quant-lab\`） | `archived` |
