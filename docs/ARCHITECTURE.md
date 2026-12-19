# 架构设计（ARCHITECTURE）

> 本文档为系统级静态架构真相源，默认只读。读取前先看前 30 行目录再按行号切片；修改后必须运行 `node scripts/sync-doc-toc.mjs`。

## 快速定位目录

- 系统边界与技术栈：L13–L19
- 双维标杆对照矩阵（取其精华 / 去其糟粕）：L20–L33
- 五层解耦架构与依赖方向：L34–L43
- 事务与并发边界：L44–L49
- 外部依赖与部署约束：L50–L56

## 系统边界与技术栈

- **产品定位**：以 **Personal Agent（个人投研管家）为主体**、**个股深度研究支持独立页面和主 Agent 工具双入口** 的长期陪伴型个人投资助手，支持**任意 A 股个股与 ETF**。核心资产是“对用户的长期理解、共同经历、长期委托目标与可控主动性”；严守不荐股、不自动下单合规边界。
- **核心运行时与框架**：Python 3.11+（`FastAPI` + 无状态 `LangGraph 1.x` 主图 + `MCP` 只读工具协议 + `Pandas/NumPy` 确定性计算）+ TypeScript（`Vite` + `React` + `TradingView Lightweight Charts` 单主窗工作台）。
- **持久化与缓存**：`PostgreSQL 16`（启用 `vector` 扩展与全文索引，单权威表 `chat_entry` 承载日常对话与事件日志，全部新表主键统一使用 RFC 9562 `UUIDv7`）+ 两套物理隔离的 `Redis 7` 实例（`redis-cache` 为 `allkeys-lru` 缓存行情/目录/报告，`redis-lock` 为 `noeviction` 承载单飞与会话写锁）。
- **状态与任务边界**：日常主聊天采用无状态 LangGraph + `chat_entry` 唯一真相源（不挂 `PostgresSaver`）；行情盯盘由确定性 Python 程序触发（严禁 LLM 常驻轮询）；仅跨天人工审批等长时中断任务独立编译顶层持久化工作流按需启用 `PostgresSaver`。

## 双维标杆对照矩阵（取其精华 / 去其糟粕）

> 本项目并非照搬单一框架，而是按“Personal Agent 产品与记忆层 + Agent Harness 工程底座 + 金融投研垂直能力”三层融合，明确区分吸收项与拒绝项：

| 维度 | 对标项目 | 取其精华（明确吸收） | 去其糟粕（明确不照搬） | 本项目落点 |
| --- | --- | --- | --- | --- |
| **Personal Agent 产品与交互** | **Meta Muse** | 永久单一主聊天窗口、可随时打断与并行后台任务、显式拆离 `Chat / Memory / Goals / Ideas / Artifacts`、记忆用户可见可编辑可遗忘、后台完成后的可控主动性（L1–L4 通知价值判断） | 完整个人电脑桌面环境接管与重生态 | Phase 5 `01R–06` 主窗与任务交互，05C 独立研究页 |
| **上下文工程与子任务隔离** | **Hermes Agent** | `USER.md` / `MEMORY.md` 严格容量上限、会话开局冻结记忆快照保 Prefix Cache、实时数据走工具不改前缀、`session_search` 历史按需检索、Sub-Agent 独立上下文仅回传精简摘要 | 需要用户手动重置会话（改为预算驱动自动逻辑 Epoch 翻页） | `01R` 翻页、`02` 历史检索、`03` 冻结快照、`05` Sub-Agent |
| **分层记忆演进** | **OpenClaw** | 日常经历（`Daily Memory`）与持久认知（`Core Memory`）分离，允许信息先作经历留存再择机沉淀；压缩前后台抢救有价值信息不污染主对话；子 Agent 结果私下回传父 Agent 裁决 | 完整本地 Markdown 文件工作区体系（改用 PostgreSQL 统一事务、索引与检索） | `03` Personal Memory MVP、`05` 子 Agent 回调 |
| **后台记忆整理** | **Letta** | 异步 `Dreaming` 后台回顾增量对话、整理日常经历与长期记忆变更、支持敏感记忆修改二次审核（`candidate` 机制） | 当前阶段直接引入整套重型记忆管理框架 | `03` 异步增量 Dreaming 与 `Handoff Draft` |
| **极简 Harness 底座** | **Pi Agent** | 极简高内聚工具哲学、单数据源 Append-Only 事件日志与只读投影、UTF-8 字节安全截断、服务端强制绑定 `conversation_id` 与历史摘录非指令包装 | 单机 JSONL 文件树（`parent_id` 分叉树对当前单主窗属过早复杂化）与固定覆盖摘要 | `01R` `chat_entry`、`02` 历史检索与截断、Phase 5.5 双队列 |
| **LangGraph 工程护栏** | **字节 DeerFlow** | 原子落盘 `ArtifactStore`（`newline=""` + `os.replace`）、只读投影断流孤儿双修（`deque` 配对 + 500 字错误截短 + 坏 JSON 回放消毒）、`finish_reason="length"` 截断拦截、并行取证子图与结构化引证 | 日常对话强绑 Checkpointer + `REMOVE_ALL_MESSAGES` 漏清非消息状态字段 | `02` Artifact 与孤儿/截断护栏、`05A–05B` 研究与核验 |
| **金融投研与合规** | **财搭子 / TradingAgents / FinS-Pilot** | 陪伴式投研认知闭环（判断→验证→复盘）、2 轮多空辩论魔鬼代言人与反证假设、每条结论必附来源与 `as_of` 时间、确定性 Python 算术与离线防幻觉评测集 | 30+ 独立多聊天窗来回切换的割裂感、黑盒荐股信号、付费机构终端依赖 | Phase 4 数据底座、`05A–05D` 个股深度研究（多空辩论后排）、Phase 6+ `FinS-Pilot` |

## 五层解耦架构与依赖方向

| 层级 / 模块 | 核心职责 | 依赖方向 | 对应 Spec |
| --- | --- | --- | --- |
| `market_data` | 任意 A 股/ETF 行情、财报指标与公告爬虫适配（`BaoStock/AKShare/巨潮`），异步落库 `PostgreSQL` 并写入 `Redis` 缓存 | 不依赖 Agent 或表现层 | `docs/specs/0005-personal-investment-copilot.md` |
| `quant_sandbox` | `Pandas` 确定性计算函数（财务同比环比、ROE、估值分位、持仓集中度、回撤、纪律阈值检查），绝对禁止 LLM 心算 | 仅读 `market_data` 与持仓结构 | `docs/specs/0005-personal-investment-copilot.md` |
| `rag_memory` | 保留表格结构的公告/财报切片混合检索（`pgvector` + FTS），以及 `User Profile` / `Core Memory` / `Daily Memory` / `Goals` 与 `user_portfolio` / `trade_journal` 业务持久化 | 仅依赖 `PostgreSQL` 与 `Redis` | `docs/specs/0005-personal-investment-copilot.md`、`docs/specs/0006-agent-runtime-resilience.md` |
| `copilot_agent` | 单主窗 Personal Agent（`chat_entry` 上下文投影、通用 `Handoff v2`、分级 `ArtifactStore`、记忆与目标工具、主动服务裁决）+ 隔离上下文研究服务（计划、取证、补查、反证、核验与版本报告） | 调用下三层与 LLM 路由 | `docs/specs/0006-agent-runtime-resilience.md` |
| `api / web` | `FastAPI` HTTP+SSE 路由与单主窗前端工作台（无限滚动主聊 + Memory / Goals / Reports 轻量视图 + 自选与持仓页 + 独立个股研究页，共用研究服务、权限与任务 ID），不含财务/风控数值计算 | 仅调用应用服务层 | `docs/specs/0005-personal-investment-copilot.md`、`docs/specs/0006-agent-runtime-resilience.md` |

## 事务与并发边界

- **短事务与跨库分离**：外部行情采集、PDF 解析与 LLM 推理一律置于数据库事务之外；写 `PostgreSQL` 仅覆盖状态校验与持久化落库。
- **缓存单飞防限流**：对话请求严禁直连外部财经网站，统一读取 `Redis` 与 `PostgreSQL`；缓存未命中时由 `redis-lock` 控制单飞，行情同步同时持有 PostgreSQL 会话级 `pg_advisory_lock`，防止分布式锁过期或服务重启时重复写入。
- **幂等与序号锁**：同步任务、持仓变更与复盘写入统一校验 `Idempotency-Key`；`chat_entry` 写入在事务内持会话级 `pg_advisory_xact_lock` 分配严格递增 `seq` 并以 `(conversation_id, request_id)` 部分唯一索引防重复提交。

## 外部依赖与部署约束

- **标准开发与部署底座**以本地生产级 Docker Compose 为主，运行 PostgreSQL (pgvector) 和两套物理隔离的 Redis。2C2G 是 Phase 6 的可选轻量部署档，资源预算按该档单独验证。
- **模型部署边界**要求向量化、重排与多模型推理走外部兼容 API。Phase 6 的 2C2G 轻量档另行验收常驻内存。
- **日线数据源**默认先用 BaoStock，失败回退 AKShare。
- **AKShare 能力边界**：明确 3–15 秒网页快照延迟，仅用于盘后复盘、基本面扫描与分钟级异动观察，禁止用于毫秒级盯盘承诺。
