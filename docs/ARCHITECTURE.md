# 架构设计（ARCHITECTURE）

> 本文档为系统级静态架构真相源，默认只读。读取前先看前 30 行目录再按行号切片；修改后必须运行 `node scripts/sync-doc-toc.mjs`。
> 2027-01-02 已随 Phase 5.5 Wave 1–4 全部落地完成校准（14 张核心表、0 Redis、18 个统一工具、前端按需拆包主包 36.3 kB）。

## 快速定位目录

- 系统边界与技术栈：L14–L20
- 泛化能力分层与标杆对照：L21–L31
- 五层解耦架构与依赖方向：L32–L41
- 事务与并发边界：L42–L47
- 外部依赖与部署约束：L48–L54

## 系统边界与技术栈

- **产品定位**：面向**本地单人投资者**的个人投研搭子（类似 Muse，永远只有一个永久主对话）+ 支持独立页面与主对话双入口的个股深度研究，覆盖**任意 A 股个股与 ETF**；严守不荐股、不自动下单底线。
- **核心运行时与框架**：Python 3.11+（`FastAPI` + `LangGraph 1.x` 静态编译 `async` 图 + 官方 `openai` SDK + `Pydantic` 单一工具注册表 + `httpx` + `Pandas/Decimal` + `PyMuPDF`）+ TypeScript（`Vite` + `React 19` + `TradingView Lightweight Charts`）。
- **持久化与缓存（0 Redis 目标态）**：单一 `PostgreSQL 16`（新表主键统一使用 RFC 9562 `UUIDv7` `copilot_uuidv7()`）+ 本地持久化文件目录（公告 PDF 原件与大工具输出 Artifact）。Wave 1 彻底移除 `redis` 与 `redis-lock` 双容器，单飞锁改用进程内 `Lock`，热缓存/退避用进程内存 `TTLCache`（需跨重启保留的轻缓存按需落 PG 极简 `kv_cache` 表）。
- **编排与任务边界**：日常主对话为静态编译 `async` 2 节点 LangGraph（`agent ↔ tools`，真流式 `astream()`，以 `chat_entry` 为唯一真相源）；个股研究为 3 节点真 LLM 反思闭环（`gather → reflect → report`）+ 进程内极简异步任务管理器（限并发 1–2）；行情/公告关注检查由轻定时 Python 触发，严禁 LLM 常驻轮询盯盘。

## 泛化能力分层与标杆对照

- **泛化优先铁律**：本地仅保留极简高频刚需原语（行情日线、核心财报、公告目录、财经快讯）守住页面与硬数字基线；一切长尾指标（如 ETF 持仓、股东、龙虎榜、可转债等）与开放式投研问题，统一交给 **「独立 AI 联网搜索 API + 通用翻页读 PDF/长文 + 可插拔外部 MCP Client + 大模型推理」** 泛化解决。严禁再为单个缺口手写专用适配器、单公司 CSS 特判或乱建表。

| 维度 | 参考思路 | 明确吸收 | 明确舍弃（本地单人不做） |
| --- | --- | --- | --- |
| **交互与主对话** | Meta Muse / Pi Agent | 单一永久主对话、极简工具注册表、单表 Append-Only `chat_entry`、UTF-8 安全截断、轻量进程内异步任务 | 多租户零信任鉴权、双 Redis 分布式锁、多机租约心跳与消息箱回执 |
| **记忆与轻提醒** | ChatGPT Memory / Letta / 个人备忘录 | 1 张 2+1 备忘录记忆表（`profile`/`core` 常驻前缀 + `episode` 带 `seq_ranges` 混合回忆 + Dreaming v2）、关注清单 + LLM 2 句快评轻提醒（附“一键深研”） | 敏感词黑名单、候选审批与双版本合并预览、全网遗忘子串打码、L1–L4 授权与 4 指标规则引擎 |
| **深度研究与研报** | Google Deep Research（借思路、不绑重框架） | 一键直跑、3 节点「检索 → 反思缺口 → 收敛」短循环、面向人眼熵减的 4–5 板块结构化研报 | 强制两段式草稿乐观锁、6 步无模型直线流水线、全字段复用与前端单元格规则 Diff |
| **工具与护栏** | DeerFlow（极简子集） | 原子落盘 `ArtifactStore`、单轮工具上限 + 同参数死循环熔断、3 档集中超时（`deadline.py`） | 446 行三遍重复参数校验、主聊展示前憋整段模板重写、`UNSAFE` 禁词正则 |

## 五层解耦架构与依赖方向

| 层级 / 模块 | 核心职责 | 依赖方向 | 对应 Spec |
| --- | --- | --- | --- |
| `market_data` | 任意 A 股/ETF 行情（BaoStock 主 / AKShare 备）、确定性 `Decimal` 财报、ETF 重仓、公告目录、独立子进程 PDF 解析与独立 AI 联网搜索 API | 不依赖 Agent 或表现层 | `docs/specs/0006-agent-runtime-resilience.md` |
| `tool_registry` | 1 份轻量 Pydantic 工具注册表（18 个通用原语），单一真相源导出 OpenAI Schema 并自动校验入参（未来对外开放再按需挂薄 MCP Server 壳） | 仅调用 `market_data` 与存储层 | `docs/specs/0006-agent-runtime-resilience.md` |
| `storage` | 3 层极简落库：轻量业务缓存（PG + 内存 `TTLCache`）、本地持久化文件目录（PDF 原件 + Artifact）、永久留档（`chat_entry`、备忘录记忆、研究报告与引用证据快照） | 单一 `PostgreSQL 16` + 本地磁盘 | `docs/DATABASE.md` |
| `copilot_agent` | 静态编译 `async` 2 节点主聊图（真流式直出 + 预算翻页 `Handoff v2`）+ 3 节点真 LLM 反思闭环研究图 + 进程内异步任务与轻提醒调度 | 调用 `tool_registry` 与官方 `openai` SDK | `docs/specs/0006-agent-runtime-resilience.md` |
| `api / web` | `FastAPI` HTTP+SSE 路由与单主窗前端工作台（主聊 / 自选与关注 / 个股深度研究 / 极简个人中心），单通道进度同步与按需拆包懒加载 | 仅调用应用服务层 | `docs/specs/0006-agent-runtime-resilience.md` |

## 事务与并发边界

- **短事务与外部调用分离**：外部行情、AI 搜索、PDF 解析与 LLM 推理一律置于数据库事务之外；写 `PostgreSQL` 仅覆盖轻量持久化。
- **进程内单飞与单进程取消边界**：同一标的行情/财报/公告同步使用进程内 `Lock` 控制单飞；过渡期同步 DB 操作通过 `asyncio.to_thread` 与异步图桥接并透传 `deadline_monotonic`。主聊与后台研究采用进程内即时取消信号 + 有限并发槽（默认 2），取消逐轮/逐任务 DB 心跳线程（仅服务单进程运行，保留重启恢复；同标的普通在途研究默认直接复用，默认一键直跑，日任务上限 20、`quick` 3 步/180s、`deep` 6 步/420s）。
- **统一 3 档超时**：全部外部调用与后台任务共用 `deadline.py` 倒计时上下文（整轮总预算 / 常规外部调用 10–15s / 大 PDF 60s），严禁各模块散落写死魔法数。

## 外部依赖与部署约束

- **本地单容器极简底座**：仅需 `PostgreSQL 16`（Docker Compose 或本机安装），彻底移除双 Redis 容器与早期 DuckDB/SQLite 依赖。
- **泛化 RAG 组件现状**：高质量通用组件（`embeddings.py`、`reranker.py`、`announcement_chunks.py`）保留代码；其中 `embeddings.py` + `reranker.py` 已接入 Wave 4 `Episode` 混合回忆（未配 `EMBEDDING_API_KEY` 自动回退 PG FTS）；公告默认入库向量化保持关闭（日常公告按需直查 + 本地 PDF 翻页读）。
- **日线数据源**：默认 BaoStock 优先，失败回退 AKShare；明确 AKShare 存在数秒网页快照延迟，仅用于复盘与日常观察。
- **公网检索**：接入极薄独立 AI 搜索 API 补足非公告公开线索（仅将最终被结论引用的少数条目存入报告证据快照），禁止手写搜索引擎 HTML 爬虫与个股官网 CSS 特判。
