# 项目热记忆（STATE）

> 所有新开 Thread 启动时必须与 `AGENTS.md` 一并读取本页；**严格控制在 100 行以内**（CI 自动校验），只写当前态、硬约束与待决债，禁止写入流水账。

## 当前进度

- **当前里程碑**：**V2 个人投资搭子 Agent（Phase 4 P0）**收官验收——Lesson 0/1、Wave 1（PR #18，PG16 pgvector + 双 Redis 物理隔离 + 任意 A 股/ETF 自选）、Wave 2（PR #19，财报确定性计算 + 混合 RAG/云端 Rerank/Small-to-Big + 前端大瘦身 2 页工作台）与 Wave 3（PR #20，6 工具只读 MCP + `LangGraph` SSE 事件流 + 确定性/合规护栏 + `GET /api/copilot/brief/eod` 盘后异动简报）均已合入 `main`；当前仅剩实盘数据修复 PR 合入后即可进入 Phase 5。
- **历史基线与剥离状态**：V1（Phase 1–3）量化引擎已归档至 `.archive/` 并剥离至 `E:\stocknode\python-quant-lab\`；CI 启用 `ci.yml`（真实 PG16 + 双 Redis 容器）与 `docs-check.yml`。

## 已生效的长期决策与隐性约束

> 常规避坑、基础设施与红线优先沉淀至此表；严禁写入历史流水账。

| 维度 | 强制约束（一票否决边界） |
| --- | --- |
| 人机共研与求职导向 | 禁止甩手掌柜式连跑：每阶段/Wave 交付后必须暂停，带人类讲透设计、`Pi Agent`/`DeerFlow` 对照及面试考点并获确认，方可继续派工；小优化与合并/开下一 Wave 严格解耦。 |
| 选型先扒真实源码（三硬机制） | 凡技术选型或核心算法（双维调研：**通用 Agent 底座** LangGraph/LangChain/LlamaIndex/Dify/Pi/DeerFlow + **金融投研同类标杆** Perplexity Finance/财搭子/支小宝/TradingAgents/FinRobot）：① 写代码前先贴原版源码并区分“照抄 vs 自加”获批再写；② 交付必附「原版源码 vs 咱们实现差异自查表」；③ 必配端到端边界单测。严禁凭印象自造变体或魔数。 |
| 上下文与交接 | 仅传指针（文件 + 行号）与简短指令；大段审查/返修以无 BOM UTF-8 写入阶段文档；高输出命令重定向至 `logs/`。 |
| 合规红线（零容忍） | 严禁输出确定性荐股/目标价词句，严禁接入自动代客下单；所有结论必须附来源标题/链接与时间，无证据显式拒答。 |
| 语言归LLM算术归代码 | 财务同比/环比、ROE、估值分位、仓位集中度、回撤 100% 由 `Pandas/Python` 计算，绝不允许大模型心算；结构化财报走 API，不用字符切片硬读报表。 |
| 存储与缓存边界 | 以本地生产级 Compose 为主，2C2G 仅作为 Phase 6 可选轻量部署档。PostgreSQL 16 (pgvector) 持久化，独立 Redis 实例分别承载行情与报告缓存（`redis-cache`，`allkeys-lru`）和单飞锁（`redis-lock`，`noeviction`），行情写入由 PostgreSQL `pg_advisory_lock` 兜底。对话严禁直连外部财经门户，统一读缓存；云端禁止本地跑 Embedding/Rerank 权重，一律走 API。 |
| 编排与防死循环 | `LangGraph` 吸收 `Pi Agent` 极简工具哲学与 `DeerFlow` 并行扇出；多空辩论硬编码 `max_rounds = 2` 并采用轻/重模型分层路由。 |
| 三表记忆隔离 | `user_portfolio` / `trade_journal` / `user_profile` 结构化落库，每次会话前动态拼装 System Prompt，严禁靠聊天历史记持仓。 |
| 推理模型与评测 | DeepSeek 等推理模型配置 `max_tokens >= 4096` 并兼容 JSON 围栏；核心测试接缝为 FastAPI HTTP+SSE 与 MCP 契约；重点建设 `FinS-Pilot` 50–100 题自动化评测集。 |
| 独立审查与 PR 纪律 | 所有 PR 必须 `--base main`；审查严格只读（核对 Spec 与 `git diff`），行为/表结构变更未同步 `STATE.md`/`docs/` 判阻塞打回。 |

## 已知技术债与待决事项

- **V2 行情、财报与混合 RAG（Phase 4）**：自选/公告入库与幂等回执同事务提交；日线默认 BaoStock 优先、AKShare 回退；财报指标 100% 由 `Decimal` 确定性计算；公告采用 **官方 `langchain-text-splitters`（`MarkdownHeaderTextSplitter` + `RecursiveCharacterTextSplitter`）+ 20 行整表保护 + `announcement_parent`/`announcement_chunk` 双层父子块 + 批量 Embedding（每批 10 条）+ 阿里云百炼 `1024` 维混合 RRF + 云端 `qwen3-rerank` + `parent_id` 去重回表**；`search_announcements` 开放 `start_date`/`end_date` 由大模型实时决定查最新或历史公告。
- **Wave 3 最新边界（Phase 4，PR #20 已合入 `main`，实测数据缺陷已修复）**：`FastMCP` 单一真相源 6 只读工具——`get_financial_metrics` 开放可选 `year` 参数供模型查询任意年份 ETF 重仓与行业分布（修复 AKShare 行业接口默认 `date='2023'`、脏日期行与 `as_of` 倒挂）；`get_market_news` 电报按时间降序、传 `query` 时走东财财经关键词搜索（Redis 短 TTL 缓存 + 单飞锁）且零命中显式返回 `NO_EVIDENCE`；`search_announcements` 公告与个股/ETF新闻独立配额互不截断。`LangGraph` 编排采用官方 `openai.OpenAI` SDK 真流式、并行查工具与实时推送、默认关闭 24 字输出正则憋字。
- **Phase 5–6+ 后续规划备忘**：① 无宿主机磁盘权限下投研笔记走 PG `research_note` + 受控工具 `save_research_note`、前端 `.md`/`.csv` 导出、超长截断走 `redis-cache` + `read_cached_output` 分页回读、`LangGraph PostgresSaver` 与 `dangling_tool_call_middleware`；② 完整 Agent 建成后，按 `.planning/ROADMAP.md` 推进四层金融方向模型优化（推理分层路由 → 金融投研 Skill/三表上下文 → `FinS-Pilot` 自动化评测 → SFT+GRPO 轨迹微调实验）。
