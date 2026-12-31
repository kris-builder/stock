# Personal Investment Copilot — 需求总表与验收基线

> 需求变更经确认后同步更新本表与对应 `docs/`；本表已按 2026-12-31 全仓瘦身蓝图校准，替代过时的 Phase 1 量化需求表。

## 1. 核心功能需求总表

| 需求 ID | 模块 | 需求描述 | 对应文档 | 状态 |
| --- | --- | --- | --- | --- |
| `REQ-101` | `market_data` | 任意 A 股个股与 ETF 日线行情（BaoStock 主 / AKShare 备）、确定性 `Decimal` 财报、ETF 重仓/行业分布、财经快讯与盘后异动简报 | `docs/ARCHITECTURE.md`、`docs/specs/0006-agent-runtime-resilience.md` | `active` |
| `REQ-102` | `retrieval` | 公告目录 SQL + 本地磁盘 PDF 独立子进程按需翻页读（暂缓默认向量 RAG）+ 独立 AI 联网搜索 API（替代自写爬虫） | `docs/specs/0006-agent-runtime-resilience.md` | `slimming (Wave 2)` |
| `REQ-103` | `main_chat` | 单一永久主对话：`chat_entry` 持久化 + 静态编译 `async` 2 节点 LangGraph 真流式直出 + 预算驱动 `Handoff v2` + 历史检索；数据与解读视觉分离 | `docs/specs/0006-agent-runtime-resilience.md` | `slimming (Wave 3)` |
| `REQ-104` | `stock_research` | 独立页 + 主聊 3 工具共用：一键直跑 + 极简档位 + 进程内异步任务 + 3 节点真 LLM 反思闭环 + 方案 B 高熵减结构化研报 | `docs/specs/0006-agent-runtime-resilience.md` | `slimming (Wave 3–4)` |
| `REQ-105` | `memory_watch` | 1 张备忘录式个人记忆表（无敏感词黑名单、无审批流）+ 极简关注清单与 LLM 2 句快评轻提醒（附“一键深研”按钮） | `docs/specs/0006-agent-runtime-resilience.md` | `slimming (Wave 4)` |
| `REQ-106` | `infra_slim` | 彻底删除早期量化/模拟盘/ML/旧前端死代码；彻底 0 Redis（仅留 PG 16）；Pydantic 单一工具注册表；3 档集中超时配置 | `.planning/backlog/repo-wide-slimming-blueprint.md` | `slimming (Wave 1–2)` |

## 2. 非功能与工程底线

- **合规与准确性**：不荐股、不自动下单；硬金融指标由 Python/`Decimal` 计算；引用结论带来源链接与真实披露时间。
- **泛化与防膨胀**：禁止点对点公司特判、硬编码关键词路由与无端新建审计/修订/游标表；数据库收敛至 ~8–10 张核心表。
- **轻量可维护**：本地仅依赖单一 PostgreSQL 16；前端按需拆包消除 500KB 大包告警，收敛为单通道状态同步。

## 3. 验收门禁清单

- [ ] `node scripts/sync-doc-toc.mjs --check`、`AGENTS.md <= 60` 行、`.planning/STATE.md <= 100` 行、无 BOM UTF-8 校验全绿
- [ ] 后端定向与全量 `pytest` 在单 PostgreSQL 16（无 Redis）下通过；前端 `typecheck`、`vitest`、`vite build`（无超大包告警）通过
- [ ] 真实 A 股/ETF 标的端到端冒烟通过（核对真实日期、条数、耗时与真流式首字延迟）
