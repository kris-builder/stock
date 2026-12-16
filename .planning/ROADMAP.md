# StockQuant Personal Investment Copilot — 里程碑与学习排期

> 主仓聚焦 **「高个人持仓定制 × 多空辩论与决策复盘」个人投资搭子 Agent**（遵循“每阶段停顿讲透 + `Pi Agent` / 字节 `DeerFlow` 源码对照 + 大厂面试实战闭环”）。
> 原 Phase 1–3 量化回测与滚动机器学习实验引擎已全部归档至 `.archive/`，纯 Python 引擎独立存放在 `E:\stocknode\python-quant-lab\`。

## 活跃路线图（V2：个人投研搭子，循序渐进 P0 → P2+）

> **预算与工程底线**：个人自用阶段数据/资讯源**全面锁定 ¥0 免费方案**（BaoStock + AKShare 免费接口 + 巨潮/东财公开披露 + 开源 IBM Docling + 免费全网搜索额度开关），不引入付费机构终端，不引入高 Token 税的 GraphRAG。每 Wave 遵循「源码共研（Lesson）→ 4 行签字卡 → 编码与边界单测 → 独立审查 → 真数据端到端冒烟 → 复盘确认」闭环。

| 阶段 | 阶段目录 | 业务目标与学习进阶路线（零遗漏） | 状态 |
| --- | --- | --- | --- |
| **`Lesson 0 & 1`** | `reference/repos/` | **源码共研前置课**：已吃透 `Pi Agent`（极简工具 / 事件循环 / UTF-8 截断）与 `DeerFlow`（前置护栏 / 指纹防死循环） | `done` |
| **`Phase 4`（P0）** | `.planning/phases/04-copilot-slim-and-p0/` | **单轮投研工作台闭环**：PG16 + 双 Redis 物理隔离 + 任意 A 股/ETF 行情与确定性财报 + 6 只读 FastMCP 工具 + LangGraph 真流式 SSE + 盘后异动简报（含 PR #20/#21 实盘数据修复与删冗余正则护栏） | `done` |
| **`Phase 5`（P1）** | `.planning/phases/05-debate-and-memory/` | **从“单轮 Demo”升级为“生产级有状态投研 Agent”**（按下方 3 个渐进 Wave 依次攻克：Runtime 底座 → 资讯供给与 RAG 重构 → 记忆/产物/多空辩论） | `next` |
| **`Phase 6`（P2）** | `.planning/phases/06-eval-review-and-cloud/` | **复盘闭环 + 生产级容错与观测 + 2C2G 云端上线**（Lesson 5）：买入逻辑双时态复盘、全链路 Trace 成本观测面板、四层容错降级、2C2G 容器部署与飞书/邮件日报推送 | `pending` |
| **`Phase 6+`（专项）** | `.planning/phases/06-eval-review-and-cloud/` | **金融投资方向四层模型效果升级**（全功能 Agent 建成后集中推进）：L1 推理模型分层路由 → L2 金融投研 Skill → L3 `FinS-Pilot` 多 Seed 评测 → L4 SFT+GRPO 轨迹微调 | `pending` |

## Phase 5 渐进式学习与交付排期（Wave 1 → Wave 3）

| 顺序 | 对应课程（源码共研） | 核心工程交付（逐项清单，不漏项） | 面试/架构进阶重点 |
| --- | --- | --- | --- |
| **Wave 1** | **Lesson 2**：`Pi` `agent-loop.ts`/`agent.ts` + `DeerFlow` `summarization`/`dangling_tool_call` + `LangGraph PostgresSaver` | **Agent Runtime 运行时三件套**：① **上下文管理**（`PostgresSaver` 按 `session_id` 多轮持久化、`dangling_tool_call` 断流孤儿消息修复、静态前缀锁 KV-Cache 禁止放动态时间戳、短程 ≤20 轮 Append-Only、长程块级可恢复掩码 Block Masking、超长截断存 `redis-cache` + `read_cached_output` 分页回读）；② **消息队列**（`steer` 运行中插话纠偏 + `followUp` 排队续问）；③ **运行控制**（活跃 Run 注册表、`cancel/{run_id}` 优雅中断、同会话并发互斥锁） | 有状态 Agent 生命周期、KV-Cache 经济学、中断恢复与并发控制 |
| **Wave 2** | **Lesson 3**：金融 AI Agent 三区边界 + Progressive Disclosure + 双时态/四级信源治理 | **¥0 免费资讯供给与 RAG 边界重构**：① **目录 SQL 与正文 RAG 彻底解耦**（东财短新闻剥离出 PG 公告表；公告目录走结构化 SQL `ORDER BY published_at DESC` + 报告期/类型硬过滤，停止对 1 行标题做 RAG）；② **三层渐进加载**（工具默认 `response_format="index"` 返回 50–70 tokens L1 索引卡，按需调 `read_document_detail(doc_id)` 精读 L3）；③ **新闻供给治理**（URL/标题/64-bit SimHash ≤18h 去重折叠 + `T1–T4` 权威分级 + 双时态 `as_of` 与查询感知衰减 + 免费全网搜索可选每日硬熔断开关）；④ **唤醒真长文 RAG**（入库移出对话关键路径异步化，支持重点公告真实正文 + 手动上传 PDF 研报经开源 IBM Docling 解析入库，让既有父子块 + 整表保护真正生效；禁 GraphRAG）；⑤ **补齐小缺口**（个股 `get_financial_metrics` 附单季净利润环比/净现比 + 五元组数值溯源绑定） | Agentic RAG 落位、Token 成本压降 85%+、防“数对账错”与信源冲突消解 |
| **Wave 3** | **Lesson 4**：`DeerFlow 2.0` / `TradingAgents` Sub-Agent 上下文隔离与循环收敛 | **三表记忆 + 持仓诊断 + 投研产物 + 多空辩论冷静器**：① `user_portfolio` / `trade_journal` / `user_profile` 三表落库，动态注入用户侧（保护静态前缀缓存）+ 确定性仓位集中度/回撤诊断与纪律提醒；② PG `research_note` 表 + 无路径工具 `save_research_note`（长笔记可进父子块 RAG）+ 前端 `.md`/`.csv` 一键导出；③ **多空辩论冷静器**（`LangGraph` 并行扇出多头/空头隔离 Sub-Agent，仅回传 ≤1,000 tokens 结论与 `doc_id`，`max_rounds=2` 收敛 + 冲突观点并列呈现） | 多 Agent 上下文隔离、结构化状态记忆、循环图收敛控制 |

## Phase 4 Dependency Wave 映射（已收官）

| Wave | 票据 | 依赖 | 状态 |
| --- | --- | --- | --- |
| Wave 1 | `01-pg-redis-infra-and-a-share-watchlist` | `None` | `done` (PR #18) |
| Wave 2 | `02-financial-metrics-and-hybrid-rag` `∥` `03-two-page-copilot-workbench` | `01` | `done` (PR #19) |
| Wave 3 | `04-mcp-5tools-copilot-sse-and-eod-brief` + 实盘修复/去正则 | `01`, `02` | `done` (PR #20/#21) |

---

## 后续专项升级：金融投资方向模型优化路线（Phase 6+，完整 Agent 建成后集中推进）

> **阶段原则**：先在 Phase 5–6 完成完整个人投资搭子 Agent 的工程闭环，再集中做金融垂直方向的效果升级；工具层始终保持“参数交由大模型 + Schema 描述清晰 + 如实返回证据”，不用僵硬 Prompt 微操锁死模型规划。

| 层次 | 优化方向 | 核心做法与验收目标 | 计划落点 |
| --- | --- | --- | --- |
| **L1** | **轻/重推理模型分层路由** | 简单查价/目录走快模型，深度归因/产业链自主发散/多空推演路由至原生推理模型（如 `deepseek-reasoner`），兼顾 `<=15s` 体感与原生 `<think>` 多跳推理 | Phase 6+ |
| **L2** | **金融领域 Context Engineering** | 将投研方法论拆为按需挂载的轻量金融 Skill（ETF 穿透、财务排雷、宏观/产业链传导、红利股息覆盖），叠加三表记忆以金融视角赋能模型 | Phase 6+ |
| **L3** | **评测驱动闭环（`FinS-Pilot`）** | 构建 50–100 题冻结黄金金融评测集 + 多 Seed（3–5 次）漂移回归评测（确定性五元组核验 + LLM-as-Judge），量化工具选参、数值零幻觉、发散深度与合规边界 | Phase 6+ |
| **L4** | **金融权重级优化（SFT + GRPO）** | 参考 `Fin-R1` 两阶段范式，沉淀本系统高分多跳工具调用与投研思维链轨迹，做 LoRA SFT 蒸馏与可验证奖励 GRPO 强化学习实验，在 `FinS-Pilot` 上跑 AB 量化对比 | Phase 6+ |

---

## 已归档历史里程碑（V1 量化引擎阶段，已冻结移出）

| 阶段 | 归档位置 | 说明 | 状态 |
| --- | --- | --- | --- |
| `Phase 01–03` | `.archive/phases/` & `.archive/specs/` | A 股 5-ETF 沙箱回测、因子库、模拟盘账本及 `Ridge`/`LightGBM` 滚动训练与门禁（已验证收官，核心 Python 代码独立备份于 `E:\stocknode\python-quant-lab\`） | `archived` |
