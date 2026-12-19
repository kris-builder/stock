# Personal Investment Agent — 里程碑与学习排期

个人主窗负责长期上下文和委派。个股深度研究可独立使用，研究报告也能回到主窗继续追问。历史量化实验不属于本阶段研究功能，默认应用中的旧路由尚待分离。

## 活跃路线图

> **预算与工程底线**：个人自用阶段数据/资讯源**全面锁定 ¥0 免费方案**（BaoStock + AKShare 免费接口 + 巨潮/东财公开披露 + 开源 IBM Docling），不引入付费机构终端与高 Token 税 GraphRAG。

| 阶段 | 阶段目录 | 业务目标与核心交付 | 状态 |
| --- | --- | --- | --- |
| **`Lesson 0 & 1`** | `reference/repos/` | **源码共研前置课**：已吃透 `Pi Agent`（极简工具 / 事件循环 / UTF-8 截断）与 `DeerFlow`（前置护栏 / 指纹防死循环） | `done` |
| **`Phase 4`（P0）** | `.planning/phases/04-copilot-slim-and-p0/` | **专业投研数据能力底座**：PG16 + 双 Redis 物理隔离 + 任意 A 股/ETF 行情与确定性财报 + 6 只读 FastMCP 工具 + LangGraph 真流式 SSE + 盘后异动简报（归位为主 Agent 与研究子 Agent 的工具层） | `done` |
| **Phase 5** | `.planning/phases/05-debate-and-memory/` | 个人主窗、后台任务、双入口个股深度研究与自愿持续跟踪 | `in_progress` |
| **Phase 5.5** | `.planning/phases/05-debate-and-memory/` | 运行中插话与续问、资讯去重与分级、复杂表格、存储及行情快照加固。行业、跨公司与多空辩论另行排期 | `pending` |
| **`Phase 6`（P2）** | `.planning/phases/06-eval-review-and-cloud/` | **实盘自用复盘 + 生产观测 + 2C2G 云端上线**：持仓实时查询与纪律提醒、买入逻辑双时态复盘、5 项成本/延迟观测面板、四层容错降级、2C2G 容器部署与飞书/邮件推送 | `pending` |
| **`Phase 6+`（专项）** | `.planning/phases/06-eval-review-and-cloud/` | **金融投资方向四层模型效果升级**（全功能建成后集中推进）：L1 推理模型分层路由 → L2 金融投研 Skill → L3 `FinS-Pilot` 多 Seed 评测 → L4 SFT+GRPO 轨迹微调 | `pending` |

## Phase 5 · Dependency Wave

按依赖顺序推进。ready-for-agent 表示票据已具备执行条件，开发前仍需核对前置交付。已完成票不重复派发。

| Wave | 票据 | 依赖 | 新迁移 | 状态 |
| --- | --- | --- | --- | --- |
| 1 | 01R 主窗与上下文 | 无 | 005 | `done` |
| 2 | 02 Artifact 与历史检索 | 01R | 无 | `done` |
| 3 | 03 个人记忆与 Dreaming | 02 | 006 | `done` |
| 4 | [04 目标、后台任务与中断恢复](phases/05-debate-and-memory/tickets/04-goals-and-background-tasks.md) | `03` | `007_goals_and_tasks.sql` | `ready-for-agent` |
| 5 | [05A 个股研究计划、执行与报告](phases/05-debate-and-memory/tickets/05A-stock-research-engine.md) | `04` | `008_research_reports.sql` | `ready-for-agent` |
| 6 | [05B 公告全文、公开搜索与金融证据核验](phases/05-debate-and-memory/tickets/05B-research-evidence.md) | `05A` | `009_research_sources.sql` | `ready-for-agent` |
| 7 | [05C 独立研究入口、进度与报告阅读](phases/05-debate-and-memory/tickets/05C-stock-research-workbench.md) | `05B` | 无 | `ready-for-agent` |
| 8 | [05D 主 Agent 自主委派与报告复用](phases/05-debate-and-memory/tickets/05D-main-agent-research-tools.md) | `05C` | 无 | `ready-for-agent` |
| 9 | [06 从研究报告到持续跟踪与完整工作台](phases/05-debate-and-memory/tickets/06-proactive-service-and-workbench-ui.md) | `05D` | `010_proactive_notifications.sql` | `ready-for-agent` |

第一条验收路径为独立页选股、编辑计划、后台调研、查证报告和追加问题。第二条为主 Agent 判断复杂度、发起或复用研究、返回任务卡、按章节追问。两条路径共享同一任务、预算和报告。长期跟踪须另行授权。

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
