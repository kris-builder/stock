# Personal Investment Agent — 里程碑与学习排期（R2 路线定稿）

> 产品定位已于 2026-12-18 升级为 **「Personal Agent 为主体 × 专业投研能力为可调用子任务」**（产品参考 **Meta Muse**、上下文工程参考 **Hermes Agent**、记忆分层参考 **OpenClaw**、后台整理参考 **Letta Dreaming**）。
> 遵循“先完整建成 Personal Agent 端到端主干 → 再真实自用并按体验迭代加固”，并保持「初版架构 → 外部 GPT 交叉找漏洞 → 修正 Spec 后派 T3 执行 → 异构审查」的工程闭环。
> 原 Phase 1–3 量化回测与滚动机器学习实验引擎已全部归档至 `.archive/`，纯 Python 引擎独立存放在 `E:\stocknode\python-quant-lab\`。

## 活跃路线图（V2：Personal Agent 主干优先 → 自用加固 → 效果升级）

> **预算与工程底线**：个人自用阶段数据/资讯源**全面锁定 ¥0 免费方案**（BaoStock + AKShare 免费接口 + 巨潮/东财公开披露 + 开源 IBM Docling），不引入付费机构终端与高 Token 税 GraphRAG。

| 阶段 | 阶段目录 | 业务目标与核心交付 | 状态 |
| --- | --- | --- | --- |
| **`Lesson 0 & 1`** | `reference/repos/` | **源码共研前置课**：已吃透 `Pi Agent`（极简工具 / 事件循环 / UTF-8 截断）与 `DeerFlow`（前置护栏 / 指纹防死循环） | `done` |
| **`Phase 4`（P0）** | `.planning/phases/04-copilot-slim-and-p0/` | **专业投研数据能力底座**：PG16 + 双 Redis 物理隔离 + 任意 A 股/ETF 行情与确定性财报 + 6 只读 FastMCP 工具 + LangGraph 真流式 SSE + 盘后异动简报（归位为主 Agent 与研究子 Agent 的工具层） | `done` |
| **`Phase 5`（P1 · 主干优先）** | `.planning/phases/05-debate-and-memory/` | **Personal Agent 完整 6 票主干（R2 路线）**：单主窗上下文底座（`01R`）→ Artifact 与历史检索（`02`）→ Personal Memory MVP 提前落地（`03`）→ Goals 与后台任务（`04`）→ 专业投研 Sub-Agent 与多空辩论（`05`）→ 主动服务与完整工作台 UI 闭环（`06`） | `in_progress` |
| **`Phase 5.5`（P1.5 · 自用加固）** | `.planning/phases/05-debate-and-memory/` | **按自用体验集中做交互双队列与资讯 RAG 纠偏**：① 运行中交互双队列增强（Pi `steer` 插话纠偏与 `follow-up` 排队续问）；② ¥0 免费资讯与 RAG 归位（公告目录 SQL 与正文 RAG 解耦、东财短新闻剥离、L1→L3 渐进加载、SimHash 18h 去重、`T1–T4` 权威分级、IBM Docling 真长文解析、`halfvec(1024)`、K 线/ETF 持仓/EOD 快照加固） | `pending` |
| **`Phase 6`（P2）** | `.planning/phases/06-eval-review-and-cloud/` | **实盘自用复盘 + 生产观测 + 2C2G 云端上线**：持仓实时查询与纪律提醒、买入逻辑双时态复盘、5 项成本/延迟观测面板、四层容错降级、2C2G 容器部署与飞书/邮件推送 | `pending` |
| **`Phase 6+`（专项）** | `.planning/phases/06-eval-review-and-cloud/` | **金融投资方向四层模型效果升级**（全功能建成后集中推进）：L1 推理模型分层路由 → L2 金融投研 Skill → L3 `FinS-Pilot` 多 Seed 评测 → L4 SFT+GRPO 轨迹微调 | `pending` |

## Phase 5 · Personal Agent 6 票主干排期（R2 严格串行：`01R → 02 → 03 → 04 → 05 → 06`）

> 优先验证核心主链路：**自然交流 → 沉淀记忆 → 无感翻页 → 隔天继续交流 → 主动关联此前想法**，再挂载专业研究子 Agent 与主动服务。

| 顺序 | 票据 | 依赖 | 核心交付范围 | 状态 |
| --- | --- | --- | --- | --- |
| Wave 5.1 | `01-chat-entry-and-epoch-runtime`（`01R`） | `None` | 单表 `chat_entry`（`UUIDv7` + `seq` 事务锁 + `request_id` 幂等）、无状态 `LangGraph 1.x`、单主窗无限流、冻结单轮时间戳、DeepSeek `reasoning_content` 保真、预算驱动翻页 + 通用 `Handoff v2`（去金融标签与 `prior` 继承）+ `usage_json` 5 指标埋点 | `done`（待合入 PR） |
| Wave 5.2 | `02-artifact-and-history-retrieval` | `01R` | 分级外置 `ArtifactStore`（`>20KB` 本地持久卷原子写 + `1KB–20KB` 靠 `entry_id` 稳定回读）、`read_cached_output`、`search_chat_history`、`read_chat_history`、工具 Token 预算 + 截断/坏 JSON 硬拦截、读侧孤儿双修与预算紧急掩码 | `ready-for-agent` |
| Wave 5.3 | `03-personal-memory-mvp` | `02` | **Personal Memory 提前落地**：自然语言可编辑 `User Profile` + 精选 `Core Memory` + `Daily Memory` 日常经历、主 Agent 记忆工具（`memory_search`/`write`/`update`/`forget`）、用户查看/修改/遗忘接口、敏感画像 `candidate` 审核机制、新 Epoch 冻结记忆快照、后台异步 Dreaming 整理与 `Handoff Draft` | `planned` |
| Wave 5.4 | `04-goals-and-background-tasks` | `03` | `Goals` 长期委托管理（`goal_create`/`update`/`list`）、一次性/定时/事件后台任务（幂等/重试/超时熔断/取消查询）、主聊天基础运行控制（`RunRegistry` 停止取消 + `redis-lock` `409` 会话互斥，主聊天永不被后台任务阻塞） | `planned` |
| Wave 5.5 | `05-research-subagents-and-debate` | `04` | 专业投研 Sub-Agent（单标的深度研究、行业/宏观研究、财报与公告分析、2 轮无状态多空辩论）、独立研究上下文隔离（仅回传结构化结论与 `report_id`）、研究报告归档，子 Agent 禁止直接修改核心用户画像 | `planned` |
| Wave 5.6 | `06-proactive-service-and-workbench-ui` | `05` | 确定性 Python 监控程序触发（非 LLM 常驻盯盘）→ 历史观点与新事件关联 → 主 Agent L1–L4 分级通知价值判断 + 免打扰/日频限额/去重 + 单主窗前端工作台（无限滚动、记忆/目标/Artifacts 视图）+ 真实标的与 DeepSeek 端到端冒烟 | `planned` |

## Phase 4 Dependency Wave 映射（已收官，归位为投研能力底座）

| Wave | 票据 | 依赖 | 状态 |
| --- | --- | --- | --- |
| Wave 1 | `01-pg-redis-infra-and-a-share-watchlist` | `None` | `done` (PR #18) |
| Wave 2 | `02-financial-metrics-and-hybrid-rag` `∥` `03-two-page-copilot-workbench` | `01` | `done` (PR #19) |
| Wave 3 | `04-mcp-5tools-copilot-sse-and-eod-brief` + 实盘修复/去正则 | `01`, `02` | `done` (PR #20/#21) |

---

## 后续专项升级：金融投资方向模型优化路线（Phase 6+）

| 层次 | 优化方向 | 核心做法与验收目标 | 计划落点 |
| --- | --- | --- | --- |
| **L1** | **轻/重推理模型分层路由** | 简单查数/日常对话走快模型，深度归因/产业链发散/多空推演路由至推理模型 | Phase 6+ |
| **L2** | **金融领域 Context Engineering** | 将投研方法论拆为按需挂载的轻量金融 Skill，叠加实时持仓与个人记忆 | Phase 6+ |
| **L3** | **评测驱动闭环（`FinS-Pilot`）** | 构建 50–100 题冻结黄金评测集 + 多 Seed 回归评测（五元组核验 + LLM-as-Judge） | Phase 6+ |
| **L4** | **金融权重级优化（SFT + GRPO）** | 沉淀高分多跳工具调用与投研思维链轨迹，做 LoRA SFT + GRPO 实验并做 AB 对比 | Phase 6+ |

---

## 已归档历史里程碑（V1 量化引擎阶段，已冻结移出）

| 阶段 | 归档位置 | 说明 | 状态 |
| --- | --- | --- | --- |
| `Phase 01–03` | `.archive/phases/` & `.archive/specs/` | A 股 5-ETF 沙箱回测、因子库、模拟盘账本及 `Ridge`/`LightGBM` 滚动训练与门禁（独立备份于 `E:\stocknode\python-quant-lab\`） | `archived` |
