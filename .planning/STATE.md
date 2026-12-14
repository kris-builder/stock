# 项目热记忆（STATE）

> 所有新开 Thread 启动时必须与 `AGENTS.md` 一并读取本页；**严格控制在 100 行以内**（CI 自动校验），只写当前态、硬约束与待决债，禁止写入流水账。

## 当前进度

- **当前里程碑**：需求与技术栈重构对齐完成，切入 **V2 个人投资搭子 Agent**（基于 `docs/specs/0005-personal-investment-copilot.md`）。即将开启 **Lesson 0（源码对照共研 `Pi Agent` + `DeerFlow`）**，随后推进 Phase 4（P0 瘦身 + `PostgreSQL(pgvector)/Redis` + 异动日报 + 财报拆解）。
- **历史基线与剥离状态**：V1（Phase 1–3）量化引擎已收官归档至 `.archive/` 并剥离至 `E:\stocknode\python-quant-lab\`；当前后端 165/165、前端 46/46、CI 启用 `ci.yml` 与 `docs-check.yml`（随着 Phase 4 瘦身，旧量化路由/界面将按票下线替换）。

## 已生效的长期决策与隐性约束

> 常规避坑、基础设施与红线优先沉淀至此表；严禁写入历史流水账。

| 维度 | 强制约束（一票否决边界） |
| --- | --- |
| 人机共研与求职导向 | 禁止甩手掌柜式连跑：每阶段/Wave 交付后必须暂停，带人类讲透设计、`Pi Agent`/`DeerFlow` 对照及面试考点并获确认，方可继续派工。 |
| 上下文与交接 | 仅传指针（文件 + 行号）与简短指令；大段审查/返修以无 BOM UTF-8 写入阶段文档；高输出命令重定向至 `logs/`。 |
| 合规红线（零容忍） | 严禁输出确定性荐股/目标价词句，严禁接入自动代客下单；所有结论必须附来源标题/链接与时间，无证据显式拒答。 |
| 语言归LLM算术归代码 | 财务同比/环比、ROE、估值分位、仓位集中度、回撤 100% 由 `Pandas/Python` 计算，绝不允许大模型心算；结构化财报走 API，不用字符切片硬读报表。 |
| 存储与缓存边界 | 以本地生产级 Compose 为主，2C2G 仅作为 Phase 6 可选轻量部署档。PostgreSQL 16 (pgvector) 持久化，独立 Redis 实例分别承载行情与报告缓存（`redis-cache`，`allkeys-lru`）和单飞锁（`redis-lock`，`noeviction`），行情写入由 PostgreSQL `pg_advisory_lock` 兜底。对话严禁直连外部财经门户，统一读缓存；云端禁止本地跑 Embedding/Rerank 权重，一律走 API。 |
| 编排与防死循环 | `LangGraph` 吸收 `Pi Agent` 极简工具哲学与 `DeerFlow` 并行扇出；多空辩论硬编码 `max_rounds = 2` 并采用轻/重模型分层路由。 |
| 三表记忆隔离 | `user_portfolio` / `trade_journal` / `user_profile` 结构化落库，每次会话前动态拼装 System Prompt，严禁靠聊天历史记持仓。 |
| 推理模型与评测 | DeepSeek 等推理模型配置 `max_tokens >= 4096` 并兼容 JSON 围栏；核心测试接缝为 FastAPI HTTP+SSE 与 MCP 契约；重点建设 `FinS-Pilot` 50–100 题自动化评测集。 |
| 独立审查与 PR 纪律 | 所有 PR 必须 `--base main`；审查严格只读（核对 Spec 与 `git diff`），行为/表结构变更未同步 `STATE.md`/`docs/` 判阻塞打回。 |

## 已知技术债与待决事项

- **V2 行情与 RAG（Phase 4）**：自选写入和幂等回执同一 PostgreSQL 事务提交，行情按标的与复权方式隔离缓存，外部日线获取在事务之外，默认先用 BaoStock，失败回退 AKShare。巨潮公告/研报解析及云端 Embedding 由后续切片接入。
- **V2 重塑瘦身待执行（Phase 4）**：下线旧 4 个量化菜单与冗余后端训练路径，保留可复用的行情缓存、多专家风控与前端 Chart 组件，重塑为 2 页极简「投研搭子」工作台。
