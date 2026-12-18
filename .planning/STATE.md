# 项目热记忆（STATE）

> 所有新开 Thread 启动时必须与 `AGENTS.md` 一并读取本页；**严格控制在 100 行以内**（CI 自动校验），只写当前态、硬约束与待决债，禁止写入流水账。

## 当前进度

- **当前里程碑**：**Phase 5 Wave 1 · Ticket 01R**（`feat/05-01r-chat-entry-runtime`）已通过独立异构审查（`PASS WITH MERGE CHECKLIST`）与全量 226 项后端回归 + 真实 DeepSeek 冒烟——落地单权威表 `chat_entry`（`seq` 事务锁 + `request_id` 幂等）、无状态 `LangGraph 1.3.x` 主图、`psycopg-pool` 单例连接池、冻结单轮时间戳、DeepSeek `reasoning_content` 协议保真、预算驱动翻页（`>=60K` 或 `idle>=4h & >=20K`）与 `usage_json` 5 指标观测；待人类确认共研后合入 `main` 并推进 Ticket 02。
- **历史基线与剥离状态**：V1（Phase 1–3）量化引擎已归档至 `.archive/` 并剥离至 `E:\stocknode\python-quant-lab\`；CI 启用 `ci.yml`（真实 PG16 + 双 Redis 容器）与 `docs-check.yml`。

## 已生效的长期决策与隐性约束

> 常规避坑、基础设施与红线优先沉淀至此表；严禁写入历史流水账。

| 维度 | 强制约束（一票否决边界） |
| --- | --- |
| 人机共研与求职导向 | 禁止甩手掌柜式连跑：每阶段/Wave 交付后必须暂停，带人类讲透设计、`Pi Agent`/`DeerFlow` 对照及面试考点并获确认，方可继续派工；小优化与合并/开下一 Wave 严格解耦。 |
| 选型先扒真实源码（三硬机制） | 凡技术选型或核心算法（双维调研 + 架构流「Orchestrator 出初版 → 外部 GPT 交叉挑刺 → 修正 Spec 后派 T3 执行」）：① 写代码前先贴原版源码并区分“照抄 vs 自加”获批再写；② 交付必附「原版源码 vs 咱们实现差异自查表」；③ 必配端到端边界单测。严禁凭印象自造变体或魔数。 |
| 上下文与交接 | 仅传指针（文件 + 行号）与简短指令；大段审查/返修以无 BOM UTF-8 写入阶段文档；高输出命令重定向至 `logs/`。 |
| 合规红线（零容忍） | 严禁输出确定性荐股/目标价词句，严禁接入自动代客下单；所有结论必须附来源标题/链接与时间，无证据显式拒答。 |
| 语言归LLM算术归代码 | 财务同比/环比、ROE、估值分位、仓位集中度、回撤 100% 由 `Pandas/Python` 计算，绝不允许大模型心算；结构化财报走 API，不用字符切片硬读报表。 |
| 存储与缓存边界 | 以本地生产级 Compose 为主，2C2G 仅作为 Phase 6 可选轻量部署档。PostgreSQL 16 (pgvector) 持久化，独立 Redis 实例分别承载行情与报告缓存（`redis-cache`，`allkeys-lru`）和单飞锁（`redis-lock`，`noeviction`），行情写入由 PostgreSQL `pg_advisory_lock` 兜底。对话严禁直连外部财经门户，统一读缓存；云端禁止本地跑 Embedding/Rerank 权重，一律走 API。 |
| 编排与防死循环 | `LangGraph` 吸收 `Pi Agent` 极简工具哲学与 `DeerFlow` 并行扇出；多空辩论硬编码 `max_rounds = 2` 并采用轻/重模型分层路由。 |
| 三表记忆隔离 | `user_portfolio` / `trade_journal` / `user_profile` 结构化落库，每次会话动态注入用户侧上下文（保护静态前缀 KV-Cache），严禁靠聊天历史记持仓。 |
| 推理模型与评测 | DeepSeek 等推理模型配置 `max_tokens >= 4096` 并兼容 JSON 围栏；核心测试接缝为 FastAPI HTTP+SSE 与 MCP 契约；重点建设 `FinS-Pilot` 50–100 题自动化评测集。 |
| 独立审查与 PR 纪律 | 所有 PR 必须 `--base main`；审查严格只读（核对 Spec 与 `git diff`），行为/表结构变更未同步 `STATE.md`/`docs/` 判阻塞打回。 |

## 已知技术债与待决事项

- **V2 行情、财报与混合 RAG（Phase 4）**：自选/公告入库与幂等回执同事务提交；日线默认 BaoStock 优先、AKShare 回退；财报指标 100% 由 `Decimal` 确定性计算；公告采用 **官方 `langchain-text-splitters`（`MarkdownHeaderTextSplitter` + `RecursiveCharacterTextSplitter`）+ 20 行整表保护 + `announcement_parent`/`announcement_chunk` 双层父子块 + 批量 Embedding（每批 10 条）+ 阿里云百炼 `1024` 维混合 RRF + 云端 `qwen3-rerank` + `parent_id` 去重回表**；`search_announcements` 开放 `start_date`/`end_date` 由大模型实时决定查最新或历史公告。
- **Wave 3 最新边界（Phase 4，PR #20/#21 已合入 `main`）**：`FastMCP` 单一真相源 6 只读工具——`get_financial_metrics` 开放可选 `year` 参数供模型查询任意年份 ETF 重仓与行业分布；`get_market_news` 电报按时间降序、传 `query` 时走东财财经关键词搜索（Redis 短 TTL 缓存 + 单飞锁）且零命中显式返回 `NO_EVIDENCE`；`search_announcements` 公告与个股/ETF新闻独立配额互不截断。`LangGraph` 编排采用官方 `openai.OpenAI` SDK 真流式、并行查工具与实时推送，已移除冗余的 24 字流式正则护栏（合规交由 `SYSTEM_PROMPT` + 显式免责声明）。
- **Phase 5–6+ 渐进式规划总览（详见 `.planning/ROADMAP.md`，¥0 免费数据方案）**：① **Phase 5 Wave 1（Runtime 底座，P3 单表定稿）**：Ticket 01R 已完成单权威表 `chat_entry` + 无状态 `LangGraph 1.x` + 冻结单轮时间戳 + DeepSeek `reasoning_content` 保真 + 预算驱动翻页与 5 指标埋点；后续 Ticket 02–04 推进分级外置 Artifact（`>20KB` 外置 + `1KB–20KB` 靠 `entry_id` 回读）、坏 JSON/截断拦截、孤儿双修、预算紧急掩码（取消固定 10 轮掩码）、`steer`/`followUp` 双队列与 `run_id` 取消/互斥；② **Phase 5 Wave 2（资讯供给与 RAG 归位）**：公告目录 SQL 与正文 RAG 彻底解耦、东财短新闻剥离出 PG、三层渐进加载（`L1 index → L3 detail`）、SimHash 18h 去重 + `T1–T4` 权威分级 + 双时态 `as_of`、开源 Docling 离线/按需真长文解析唤醒父子块 RAG（禁 GraphRAG）、补个股单季环比/净现比；③ **Phase 5 Wave 3（记忆/产物/辩论）**：三表记忆与实时持仓诊断、`research_note` PG 笔记与 `.md`/`.csv` 导出、无状态多空辩论子图（`max_rounds=2`），跨天审批长任务按需编译独立顶层持久化工作流；④ **Phase 6 & 6+**：复盘 + 四层容错 + 2C2G 上线，全功能建成后集中做四层金融模型效果升级（推理路由 → 金融 Skill → `FinS-Pilot` 多 Seed 评测 → SFT+GRPO）。
