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
| **Wave 1** | **Lesson 2**：`Pi` `agent-loop.ts`/`agent.ts` + `DeerFlow` `summarization`/`dangling_tool_call` + `LangGraph PostgresSaver` + `Hermes` 分层记忆 | **Agent Runtime 运行时三件套 + 连续多角色底座（`Spec 0006`）**：① **多轮持久化与免开新对话**（`PostgresSaver` + `psycopg-pool`、少而精轻多角色 `main`/`financial`/`radar`、按角色隔离 `conversation_id` 与跨日/闲置6h/满40轮后台静默换 `epoch_id`、`chat_turn_archive` 跨角色零延迟动态同步）；② **上下文投影与工具健壮性**（`finish_reason="length"` 整批禁执行 + 坏 JSON 禁静默降级 `{}`、静态前缀锁与冻结日期、`DanglingToolCall` 断流孤儿双修、短程 ≤20 轮 Append-Only + 长程块级可恢复掩码、本地持久化卷 `ArtifactStore` + `read_cached_output` 分页回读）；③ **Pi 双队列与运行控制**（`steer`/`follow-up`、`cancel/{run_id}` 源头零孤儿中断、`redis-lock` 同会话 `409` 互斥、前端最小联动） | 有状态 Agent 生命周期、KV-Cache 经济学、中断恢复、并发控制与跨角色共享记忆 |
| **Wave 2** | **Lesson 3**：金融 AI Agent 三区边界 + Progressive Disclosure + 双时态/四级信源治理 | **¥0 免费资讯供给与 RAG 边界重构**：① **目录 SQL 与正文 RAG 彻底解耦**（东财短新闻剥离出 PG 公告表；公告目录走结构化 SQL `ORDER BY published_at DESC` + 报告期/类型硬过滤，停止对 1 行标题做 RAG）；② **三层渐进加载**（工具默认 `response_format="index"` 返回 50–70 tokens L1 索引卡，按需调 `read_document_detail(doc_id)` 精读 L3）；③ **新闻供给治理**（URL/标题/64-bit SimHash ≤18h 去重折叠 + `T1–T4` 权威分级 + 双时态 `as_of` 与查询感知衰减 + 财联社 14–30 天无向量滚动 SQL 表 + 免费全网搜索可选每日硬熔断开关）；④ **唤醒真长文 RAG 与底层优化**（入库移出对话关键路径异步化，支持重点公告真实正文 + 手动上传 PDF 研报经开源 IBM Docling 解析入库，`halfvec(1024)` + 中文分词 `tsvector`；禁 GraphRAG）；⑤ **数据存储顺手加固**（ETF 持仓快照落 PG、盘后日报快照表 `eod_brief_snapshot`、K 线 `raw + adjust_factor` 与 15:35 交易日历窗口重构、补个股单季环比/净现比与五元组数值溯源） | Agentic RAG 落位、Token 成本压降 85%+、防“数对账错”与信源冲突消解 |
| **Wave 3** | **Lesson 4**：`DeerFlow 2.0` / `TradingAgents` Sub-Agent 上下文隔离 + `Hermes` 四层记忆与个人投研 Wiki | **Hermes 四层记忆 + 个人投研 Wiki + 多空辩论冷静器**：① `user_portfolio` / `trade_journal` / `user_profile` 三表落库，每个 Epoch 开头冻结注入用户侧（保护静态前缀缓存）+ 确定性仓位集中度/回撤诊断与纪律提醒；② `search_past_conversations` 跨角色历史冷检索 + 个人投研 Wiki（`wiki_page` 按标的/主题/复盘沉淀互联 Markdown 知识库并接入混合 RAG，支持 `.md`/`.csv` 导出）；③ **完整搭子矩阵与多空辩论冷静器**（启用 `debate` 与 `portfolio` 角色；`LangGraph` 并行扇出多头/空头隔离 Sub-Agent，仅回传 ≤1,000 tokens 结论与 `doc_id`，`max_rounds=2` 收敛 + 冲突观点并列呈现） | 多 Agent 上下文隔离、复利型个人知识库、循环图收敛控制 |

## Phase 5 Wave 1 Dependency Wave 映射（`Spec 0006`）

| 顺序 | 票据 | 依赖 | 状态 |
| --- | --- | --- | --- |
| Wave 1.1 | `01-postgres-saver-personas-and-silent-epoch` | `None` | `ready-for-agent` |
| Wave 1.2 | `02-projection-resilience-masking-and-artifacts` | `01` | `ready-for-agent` |
| Wave 1.3 | `03-run-control-cancel-mutex-and-dual-queues` | `02` | `ready-for-agent` |
| Wave 1.4 | `04-workbench-runtime-ui-and-e2e-smoke` | `03` | `ready-for-agent` |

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
