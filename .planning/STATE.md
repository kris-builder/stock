# 项目热记忆（STATE）

> 所有新开 Thread 启动时必须与 `AGENTS.md` 一并读取本页；**严格控制在 100 行以内**（CI 自动校验），只写当前态、硬约束与待决债，禁止写入流水账。

## 当前进度

- **当前里程碑**：**产品定位与 Phase 5 路线已按 R2 定稿**——以 **Personal Agent 为主体**（参考 Meta Muse + Hermes + OpenClaw + Letta），专业投研能力作为可调用子任务，优先建完 6 票主干（`01R 上下文底座 → 02 Artifact/历史检索 → 03 Personal Memory MVP → 04 Goals/后台任务 → 05 投研 Sub-Agent → 06 主动服务/工作台 UI`）再做 Phase 5.5 自用加固。**Ticket 01R**（PR #23）与 **Ticket 02**（PR #24）已合入 `main`；**Ticket 03**（`feat/05-03-personal-memory-mvp`）已完成 `006_personal_memory.sql` 四张 `UUIDv7` 表、低风险白名单与敏感 `candidate` 隔离、Profile 合并预览与双版本确认、读写工具并行/串行分层、遗忘全通道防再污染与缓存优先净化、Epoch 冻结快照+HTTP 变更主动送达、以及 Redis 单飞 + PG CAS 无长事务 Dreaming，已通过 `gemini-helium` 独立审查与全量回归，待合入 `main`。
- **历史基线与剥离状态**：V1（Phase 1–3）量化引擎已归档至 `.archive/` 并剥离至 `E:\stocknode\python-quant-lab\`；Phase 4（PR #18–#22）已合入 `main` 并归位为专业投研数据能力底座；CI 启用 `ci.yml`（真实 PG16 + 双 Redis 容器）与 `docs-check.yml`。

## 已生效的长期决策与隐性约束

> 常规避坑、基础设施与红线优先沉淀至此表；严禁写入历史流水账。

| 维度 | 强制约束（一票否决边界） |
| --- | --- |
| 人机共研与双模型把关 | 重大方案选型与实施策略遵循「Orchestrator 出初版 → 外部 GPT 交叉挑刺 → 修正 Spec 后派 T3 执行 → 异构独立审查」；每阶段交付后停顿讲透并获确认再推进，小修与推进严格解耦。 |
| 选型先扒真实源码（三硬机制） | 凡核心算法与外部框架对标：① 写代码前先贴原版源码并区分“照抄 vs 自加”获批再写；② 交付必附「原版源码 vs 咱们实现差异自查表」；③ 必配端到端边界单测。严禁凭印象自造变体或魔数。 |
| 上下文与交接 | 仅传指针（文件 + 行号）与简短指令；大段审查/返修以无 BOM UTF-8 写入阶段文档；高输出命令重定向至 `logs/`。 |
| 合规红线（零容忍） | 严禁输出确定性荐股/目标价词句，严禁接入自动代客下单；所有结论必须附来源标题/链接与时间，无证据显式拒答。 |
| 语言归LLM算术归代码 | 财务同比/环比、ROE、估值分位、仓位集中度、回撤 100% 由 `Pandas/Python` 计算，绝不允许大模型心算；行情监控由确定性 Python 程序触发，严禁 LLM 常驻轮询盯盘。 |
| 存储、主键与缓存边界 | PostgreSQL 16 (`pgvector`) 持久化，**新表主键一律使用时间有序 `UUIDv7`（`copilot_uuidv7()`），禁止新增无序 `UUIDv4` 或暴露自增 ID**；独立 `redis-cache`（`allkeys-lru`）与 `redis-lock`（`noeviction`）；日常主对话以单表 `chat_entry` 为唯一真相源 + 无状态 LangGraph 主图，不挂 `PostgresSaver`（仅跨天审批长任务独立编译顶层持久化工作流按需启用）。 |
| Personal Agent 记忆与上下文 | 单一永久主聊天窗 + 后台预算驱动逻辑 Epoch 翻页；新 Epoch 冻结注入 `User Profile` + `Core Memory` + 活跃 `Goals` 索引 + 轻量通用 `Handoff v2`（普通背景数据，绝不注入第二条 `system`）；`Daily Memory` 与全量历史按需检索；同段内保留 DeepSeek `reasoning_content` 协议字段与冻结单轮时间戳；实际持仓/资金判断必须实时查库，严禁依赖冻结旧仓位；敏感画像变更走 `candidate` 确认并支持编辑与遗忘。 |
| 自主性与子 Agent 隔离 | 自主性严格分 L1–L4（L4 需显式授权），主动通知受价值过滤、免打扰与日频上限约束；专业研究/多空辩论由隔离上下文 Sub-Agent 执行，仅回传结构化结论与 `report_id`，禁止子 Agent 直接改写核心用户画像。 |
| 推理模型与评测 | DeepSeek 等推理模型配置 `max_tokens >= 4096` 并观测 5 核心指标（单任务成本、调用次数、缓存未命中 Token、TTFT P95、跨段连续性）；重点建设 `FinS-Pilot` 50–100 题自动化评测集。 |
| 独立审查与 PR 纪律 | 所有 PR 必须 `--base main`；审查严格只读（核对 Spec 与 `git diff`），行为/表结构变更未同步 `STATE.md`/`docs/` 判阻塞打回。 |

## 已知技术债与待决事项

- **Phase 4 投研能力底座（已合入 `main`）**：`FastMCP` 6 只读工具（日线 BaoStock 优先/AKShare 回退、确定性 `Decimal` 财报、ETF 重仓/行业、财联社/东财快讯、父子块公告混合 RAG + `qwen3-rerank`）；`LangGraph 1.3.x` 真流式 SSE，已移除冗余流式正则护栏。
- **Phase 5 主干（R2 6 票）**：① `01R` 单表 `chat_entry` 与通用 `Handoff v2` 上下文底座（已合入 `main`）→ ② `02` 分级 Artifact、历史检索与工具截断/坏 JSON/孤儿双修/紧急掩码（已合入 `main`）→ ③ `03` Personal Memory MVP（Profile/Core/Daily/Dreaming，已通过独立审查待合入）→ ④ `04` Goals、后台任务与主聊天停止取消/`409` 写锁 → ⑤ `05` 投研 Sub-Agent 与多空辩论 → ⑥ `06` 确定性触发主动服务与工作台 UI。
- **Phase 5.5 延后自用加固池（与 Phase 5 零重叠）**：① 运行中交互双队列增强（Pi `steer` 插话纠偏 / `follow-up` 排队续问）；② ¥0 资讯供给与 RAG 纠偏（公告目录 SQL 与正文 RAG 解耦、东财短新闻剥离、L1→L3 渐进加载、SimHash 18h 去重、`T1–T4` 权威分级、IBM Docling 真长文解析、`halfvec(1024)`、K 线 `raw+adjust_factor` / ETF 持仓 / EOD 快照落 PG）。
