# 项目热记忆（STATE）

> 所有新开 Thread 启动时必须与 `AGENTS.md` 一并读取本页；**严格控制在 100 行以内**（CI 自动校验），只写当前态、硬约束与待决债，禁止写入流水账。

## 当前进度

- **当前里程碑**：**V2 个人投资搭子 Agent（Phase 4 P0）**推进中——Lesson 0/1 与 Wave 1（PR #18，PG16 pgvector + 双 Redis 物理隔离 + 任意 A 股/ETF 自选）已合入 `main`；Wave 2（财报确定性计算与混合 RAG `002_copilot_p4_financials_rag.sql` + 前端大瘦身 2 页工作台）与 Wave 3（5 工具只读 MCP + `LangGraph` SSE 事件流 + 确定性/合规双层护栏 + `GET /api/copilot/brief/eod` 盘后异动简报）已完成编码与本地验证，待独立审查与合入。
- **历史基线与剥离状态**：V1（Phase 1–3）量化引擎已归档至 `.archive/` 并剥离至 `E:\stocknode\python-quant-lab\`；CI 启用 `ci.yml`（真实 PG16 + 双 Redis 容器）与 `docs-check.yml`。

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

- **V2 行情、财报与混合 RAG（Phase 4）**：自选/公告入库与幂等回执同事务提交；日线默认 BaoStock 优先、AKShare 回退；财报指标 100% 由 `Decimal` 确定性计算，公告采用 **Markdown 整表保留分片 (`chunk_index`) + 阿里云百炼 `1024` 维混合 RRF + 云端 `qwen3-rerank` 精排（无 Key/异常降级 RRF）+ Small-to-Big 邻块窗口扩展去重拼接**。
- **Wave 3 已实现边界（Phase 4）**：`FastMCP` 只读 5 工具（`<= 20KB` 留头留尾截断）与 `ToolCallGuardrail`（`fail_closed=True` + 配对 `tool_call_id` 回执）+ `StreamingComplianceGuardrail`（24 字符留尾窗口 + `replace` 覆写事件）+ `EodBriefService`（`brief:eod:{trade_date}` Redis 缓存与自选/公告写时失效）已接入 `POST /api/copilot/chat/stream` 与 `GET /api/copilot/brief/eod`；无外部 LLM Key 时自动走确定性编排降级路径。
