# 项目热记忆（STATE）

> 所有新开 Thread 启动时必须与 `AGENTS.md` 一并读取本页；**严格控制在 100 行以内**（CI 自动校验），只写当前态、硬约束与待决债，禁止写入流水账。

## 当前进度

- **当前里程碑**：Phase 5.5 **Wave 0–4（PR #36–#39）全部已合入 `main`**；**Phase 6A（主聊排队/一键打断插话 + 删主聊 `evidence` 只留 `citations` + 双图接入官方 `langgraph-checkpoint-postgres` 同步 `PostgresSaver`/独立 `*_ckpt` schema + `memory_document` 双时间戳软失效 `013`）已完成并待合入 PR**，下一步合入后进入 **Phase 6B（`plan→gather→reflect→report` 泛化底座 + 3 个内置 Skill）**，权威规格见 `docs/specs/0007-phase6-generalized-research-and-checkpointer.md`。
- **运行边界**：**本地单人使用，永远只有一个主对话（类似 Muse）**，不按多用户、多机微服务或强合规审计终端设计。早期量化/模拟盘/ML/旧前端死代码与双 Redis 均已在 PR #36 彻底移除。

## 已生效的长期决策与隐性约束

> 常规避坑、基础设施与红线优先沉淀至此表；严禁写入历史流水账。

| 维度 | 强制约束（一票否决边界） |
| --- | --- |
| 产品边界与合规底线 | 本地单人投研搭子，覆盖任意 A 股个股与 ETF；严禁输出确定性荐股/目标价或接入自动下单；所有结论须附真实来源与时间，无证据如实说明。主聊恢复自然流式直出，靠提示词 + 独立数据卡片核对，**禁止用硬正则禁词或模板重写破坏流式体验**。 |
| 语言归 LLM、算术归代码 | 财务同比/环比、ROE、估值分位、涨跌幅等硬指标由确定性 Python/`Decimal` 计算，严禁大模型心算；行情/公告检查由轻量定时 Python 触发，严禁 LLM 常驻轮询盯盘。 |
| 泛化优先、严禁点对点补丁 | 本地仅留极简高频刚需原语（行情日线、核心财报、公告目录、快讯）；一切长尾指标（如 ETF 持仓、股东、可转债等）与开放式投研问题，统一交给 **「AI 联网搜索 + 通用读 PDF/长文 + 后续可插拔外部 MCP Client + LLM」** 泛化解决。**严禁再为单个缺口手写专用适配器、CSS 特判、关键词路由或乱建表**。 |
| 存储与 0 Redis 目标态 | **仅保留 1 个 PostgreSQL 16**（新表主键统一 `UUIDv7` `copilot_uuidv7()`）；**彻底 0 Redis**（Wave 1 砍掉 `redis` 与 `redis-lock` 双容器及 Lua 锁，改进程内 `Lock` + `TTLCache` + PG `kv_cache`）。业务 schema 保持 **14 张核心表**（迁移演进至 `013_phase6a_memory_bitemporal.sql`，0 新表）；LangGraph 检查点 4 张内部表通过官方 `PostgresSaver` 隔离在同库独立 `*_ckpt` schema（`asyncio.to_thread` 桥接免疫 Windows `ProactorEventLoop`）。 |
| 公告与泛化 RAG 策略 | 高质量通用 RAG 组件（`embeddings.py`、`reranker.py`、`announcement_chunks.py`）保留代码；其中 `embeddings.py` + `reranker.py` 已接入 `Episode` 混合回忆（无 Key 自动回退 FTS），公告默认入库向量化保持关闭；日常公告按需直查 + 本地 PDF 按目录/关键词翻页读，不做全局冻结“历史复盘模式”。 |
| LangGraph 与工具层 | **保留 LangGraph 1.x + 官方 PG Checkpointer（Phase 6A 已落地）**：主聊静态编译 `async` 2 节点图（`agent ↔ tools`，真流式直出，主聊前端支持回答中排队与一键打断，卡片仅留 `citations` 无 `facts`/`headline`，多股对比全保留引用）；研究为静态编译 `async` 3 节点真 LLM 反思闭环（`gather → reflect → report`，支持 PG Checkpointer 断点续跑且不重复发布）。双图严格按断电重启法则将可变执行态迁回可 JSON 序列化 `State`，`config` 仅留句柄；`chat_entry` 为唯一 UI/Dreaming 真相源，主聊临时检查点单轮结束自动清理。本地工具经 `tool_registry.py` 收敛为 **18 个**。 |
| 记忆、研究与轻提醒 | **研究与单进程任务（Wave 3–4 / Phase 6A）**：`POST /research/start` 一键直跑（`quick` 3 步/180s、`deep` 6 步/420s，上海日上限 20 次），同标的在途复用（深研不复用快研）；单进程并发槽（默认 2）、内存 `runs.py` 与按需 AI 对比上一版。**记忆与提醒**：1 张 2+1 备忘录表（`profile`/`core`/`episode`，零黑名单/无审批/单步撤销）+ `valid_at`/`invalid_at` 双时间戳软失效（默认过滤 `invalid_at IS NULL`，`include_historical=True` 展示演变时间线）+ Dreaming v2 + Episode 混合回忆；`watchlist_item` 合一关注清单 + 首次扫描建基线 + LLM 2 句快评轻提醒（附“一键展开深研”）。 |
| 统一超时与轻量护栏 | 复用 `deadline.py` 集中配置 3 档超时（整轮总预算 / 常规外部调用 10–15s / 大 PDF 60s），禁止各适配器散落写死魔法数；`guardrails.py` 瘦身至 ~50 行（仅保留单轮工具上限 + 同参数死循环熔断 + 长输出截断）。 |
| 协作、查证与 PR 纪律 | 先查证源码再结论；动代码前交 4 行签字卡；高输出日志重定向 `logs/`；所有 PR `--base main`；独立 Reviewer 严格只读，行为/约束变更未同步 `STATE.md`/`docs/` 判阻塞打回。 |

## 当前瘦身待办（Wave 1–4 实施序列）

- **Wave 1（已合入 `main` · PR #36）**：删旧量化/前端 10 死文件与 4 旧依赖（保留 `pypdf`）；彻底 0 Redis 改进程内 `LocalCache` + `LocalLockManager`。
- **Wave 2（已合入 `main` · PR #37）**：`tool_registry.py` 统一 24 个工具（含新增 `web_search`）并移除 FastMCP 与假评测集；`011_wave2_storage_slimming.sql` 删 `financial_metric_revision`/`public_web_document`/`raw_bytes`、PDF 迁 `.data/disclosures/`、停公告默认向量化（通用 RAG 3 文件零改动保留备用）、修冷启动财报 Bug；接入 `Tavily 优先 -> 博查自动降级` 双搜索并统一 `httpx` 与 3 档超时。
- **Wave 3（已合入 `main` · PR #38）**：主聊改为静态编译 `async` 2 节点真流式（`AsyncOpenAI` 直出，删 `evidence.py` `UNSAFE`/重写、`socket.shutdown` 与 05D 正则保安，主聊研究工具 6→3、总工具 21 个）；研究改为静态编译 `async` 3 节点真 LLM 反思闭环（`gather → reflect → report` + `markdown_report`，解锁 Tavily 网页检索去 9 词过滤并兼容无日期 `retrieved_at`）；预算简化为上海日任务数上限 + 步数/时长（默认开启直跑、同标的在途直复），单进程取消取代逐轮/逐任务 DB 心跳。
- **Wave 4（已合入 `main` · PR #39 · 方案 B 终局收口）**：`012_wave4_schema_slimming.sql` 一次性清理 22 张旧表将全库从 35 张峰值压至 **14 张核心表**（含 `kv_cache`）；落地 2+1 备忘录记忆 + Dreaming v2 + Episode 混合回忆与历史闭区间修复（删 `memory_recovery.py`/敏感词黑名单/候选审批）；落地关注清单合一 + LLM 2 句快评轻提醒（删 `goals.py`/L1–L4/4 指标规则）；前端落地一键直跑、方案 B 高熵减研报、单通道同步、错误边界与 `React.lazy` 按需拆包（主业务包 642 KB→**36.3 kB**，零 >500 kB 告警）。
