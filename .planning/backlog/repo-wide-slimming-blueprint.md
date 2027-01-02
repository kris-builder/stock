# 全仓扫雷与原地做减法瘦身总蓝图（已拍板）

- **来源**：2026-12-31 全仓只读扫雷复盘（注：复盘时 `main` 为 `534674e`，含 PR #31–#35；本蓝图整合 04 / 03 / 05B / 05C / 05D / 06 与全仓扫雷全部已拍板决策，仅记入延后池，不改正式代码与文档）
- **核心前提**：本地单人使用、永远只有一个主对话（类似 Muse），不按多用户、多机微服务、强合规审计终端设计；总路线为 **先补完盘点 → 汇总全仓瘦身蓝图 → 分波次原地做减法**。

---

## 一、已拍板的 5 条全局架构原则

1. **泛化能力优先，严禁点对点打补丁与乱建表**：
   - **本地极简高频刚需原语**：行情 K 线、核心三大财报、法定公告目录、财经快讯（不再为 ETF 持仓、股东、可转债等长尾缺口不断手写专用适配器与缓存类）。
   - **长尾与开放式投研统一走泛化能力**：统一交给 **「独立 AI 联网搜索 API + 通用翻页读 PDF/长文 + 后续可插拔外部 MCP Client（受超时与截断保护）+ 大模型推理」** 解决。严禁再写单公司 CSS 选择器、单行表格提取、写死中文关键词路由或固定追问常量。
   - **通用 RAG 组件保留代码、暂不启用**：经核实 `embeddings.py`（80 行）、`reranker.py`（109 行）、`announcement_chunks.py`（175 行）无业务强耦合且质量高，保留代码备用，但**先不用于当前任何数据**，具体泛化知识库用法留待后续专题讨论。
   - **收敛目标**：数据库表从当前 **36 张压回 ~8–10 张**；本地内置工具从 **23 个零碎工具压回 ~8–10 个高泛化原语**。
2. **保留 LangGraph，按标准现代架构重构（方案 2）**：
   - **主聊图**：静态编译 1 次的极简 `async` 2 节点图（`agent ↔ tools`），`astream()` 真流式透传 token 与工具事件；运行态依赖通过 `config` 注入，彻底删除每次对话重建图、`nonlocal` 闭包状态、冗余 `synthesize` 节点及正则特判分支。
   - **后台研究图**：改为标准 **3 节点真 Deep Research 条件边闭环**（`gather → reflect(LLM 反思缺口) → report(生成高熵减结构化研报)`），彻底删除现行 6 步无模型直线流水线、外层 `while` 循环与硬编码模板拼接。
   - **平滑过渡**：图内 `async`，过渡期同步 DB / 数据源用 `asyncio.to_thread` 桥接，无需一次性全改异步数据库驱动。
3. **彻底 0 Redis（选 C），仅留 1 个 PostgreSQL**：
   - 砍掉 `redis` 与 `redis-lock` 两个容器、`redis` Python 依赖及所有 Lua 续租脚本。
   - 单飞锁与会话并发锁改用进程内 `Lock`（`threading.Lock` / `asyncio.Lock`）；短缓存与失败退避用进程内存 `TTLCache`（如 `cachetools`）；少数希望跨重启留存的轻量缓存（如 ETF 持仓/简报）按需落 PostgreSQL 1 张极简 `kv_cache` 表。
4. **工具层去重：先收敛内部通用工具，未来按需外挂 MCP 壳**：
   - 去掉 `FastMCP` 壳与 `guardrails.py` 重复手写参数校验（消灭“实现 + FastMCP + guardrails + label”四处重复维护），收敛为 **1 份轻量 Pydantic 参数模型 + 函数注册表**，自动生成 OpenAI JSON Schema 并完成入参校验。
   - 未来若真需对外开放给 Cursor / Claude Desktop 等外部客户端，再基于同一注册表在最外层包 20 行 MCP Server 薄壳即可。
5. **彻底清理早期死代码与无用重依赖（选 B）**：
   - 抽出 `copilot` 实际用到的 3 个极小基础件后，直接删除早期遗留目录与死文件（Git 历史随时可追溯）。

---

## 二、全仓扫雷 4 张清理清单

### 清单 1：早期死代码与遗留模块（直接删除）
- **后端遗留 4 目录（~3,900 行 + 11 个旧测试 + 10 份 DuckDB/SQLite 迁移）**：`backend/paper/`、`backend/quant/`、`backend/agent/`、`backend/market/`、`backend/migrations/`，以及 `backend/app.py` 中对应的全部初始化与路由挂载。
  - **清理前仅需抽入 `copilot` 的 3 个最小件**：`MarketError`/`Adjustment`/`Bar` 基础模型、`BaostockSource`、`OpenAICompatibleProvider`（或直接统一改用官方 `openai` SDK）。
- **无用重依赖（`pyproject.toml`）**：移除 `duckdb`、`lightgbm`、`scikit-learn`、`langgraph-checkpoint-sqlite`（Wave 1A 已删）、`redis`（Wave 1B）、`mcp`（Wave 2）；**保留 `pypdf`**（核实 `pdf_worker.py` 在 PyMuPDF 异常时实际回退调用）。
- **前端 9 个零引用死文件（~2,400 行 + 旧工作台测试）**：`demo.ts`、`contract.ts`、`ml.tsx`、`paper.tsx`、`diagnostics.tsx`、`risk.tsx`、`research.tsx`、`market.tsx`、`universe.ts`、`workbench.test.tsx`。
- **Copilot 内部一次性/假文件**：`memory_recovery.py`、`research_eval.py` + `evals/golden_05b.json`（1457 行假评测集），并将 5 个阶段性冒烟脚本 `scripts/smoke_p5_*.py` 收敛为 1 个真数据冒烟入口。

### 清单 2：过度安全防护（大幅瘦身）
- **`guardrails.py`（446 行 → ~50 行）**：删除近 200 行重复手写的 `_validate_tool_args`、空字节/NaN 重复校验与工具权限集合；仅保留「单轮工具调用次数上限 + 同参数死循环熔断 + 长输出截断」。
- **彻底移除正则禁词与敏感词黑名单**：
  - 砍掉 `evidence.py` 的 `UNSAFE` 正则（同步修复 `research_graph.py` 入库真实公告/网页时误杀含“导致/致使/因此/买入/卖出/翻倍”文本的隐蔽 Bug）与主聊展示前憋整段重写；
  - 砍掉 `memory_store.py` 的 `SENSITIVE` 敏感词黑名单与全网遗忘子串打码。
- **删除自写反 SSRF 抓页栈**：`public_web.py` 逐跳禁重定向、手写 DNS 校验、改 Host/SNI、禁 gzip/br、外挂 Google DoH 随改接独立 AI 搜索 API 一并删除。
- **去除伪多租户与分布式回执胶水**：清理 `~owner~<hash>:` 会话名改写、全仓 `owner_id` 咨询锁嵌套、`operation_receipt` / `research_receipt` 幂等回执表、PG/Redis 聊天租约心跳（`chat_run_lease`）。

### 清单 3：重复造轮子与重框架替换
- 工具定义 4 处重复 → 1 份轻量 Pydantic 工具注册表；
- 4 套后台线程 + 双 Redis + PG 租约/消息箱 → 单进程 `asyncio` 后台任务（限并发 1–2）+ 1 个轻量定时循环（或 `APScheduler`）；
- 自写必应 HTML 爬虫 + 裸 `requests` 调巨潮 → 极薄独立 AI 搜索 API + 全仓 HTTP 统一收口 `httpx`；
- 同步 LangGraph 闭包 + 手写重试 + `socket.shutdown` 强杀 → 静态编译 `async` LangGraph + 官方 `openai` SDK 原生重试与取消；
- 前端 3 套轮询（2s/5s/30s）+ 延迟补拉（1.2s/4s/10s）+ 手写版本树/规则 Diff → 单通道 SSE 或唯一按需轮询 + 高熵减研报与 AI 对比上一版。

### 清单 4：全仓不合理硬编码清理
- **中文关键词/正则词表**：清空 `research_sources.py` 的关键词路由与 `FOLLOW` 固定追问、`research.py` / `agent.py` / `research_tools.py` 的意图/取消/指代正则、`disclosures.py` / `pdf_worker.py` 的 8 词公告限定与单行现金流像素规则、`public_web.py` 的写死搜索词与宁德时代 CSS 特判。
- **拍脑子业务阈值**：取消字节估美元成本、5 维预算表、硬编码 4 指标假设判断；必要配置（如异动幅度、每日研究次数上限、静默时段）统一收进一份集中配置。
- **超时统一收敛**：把散落在 8+ 文件里的 `6s/8s/12s/20s/45s/60s/75s/120s/180s/420s` 统一收口到 `deadline.py` 的 3 档配置（总预算 / 单次外部调用 `10–15s` / 大 PDF `60s`）。
- **放宽不合理截断**：放宽聊天输入 2000 字符硬限（支持粘贴长研报/财报段落）、去掉主聊 `public_facts` 只取前 3 条与 100/120 字粗暴截断。

---

## 三、分波次原地做减法路线（供下一阶段拆票参考）

| 波次 | 主题 | 核心动作 | 预期收益 |
| --- | --- | --- | --- |
| **Wave 1** | **清死代码 + 去双 Redis** | 抽 3 个共享小件，删旧量化/模拟盘/ML/前端 9 死文件与 7 个重依赖；砍 `redis` / `redis-lock` 改内存锁 + `TTLCache`（+ 可选 PG `kv_cache`） | 代码量先砍 ~40%，本地环境收敛为“单 PG” |
| **Wave 2** | **工具层统一 + 3 层极简落库** | 1 份 Pydantic 工具注册表替代 FastMCP + 200 行 guardrails；落地 05B 3 层极简存储（PDF 迁磁盘、去公告默认向量 RAG、删财报修订表并修冷启动财报 Bug、接独立 AI 搜索 API、统一 3 档超时） | 数据底座彻底清爽，修复冷启动财报与误杀 Bug |
| **Wave 3** | **LangGraph 现代重构 + 主聊解绑** | 主聊重构为静态编译 `async` 2 节点图（恢复真流式直出，砍 `evidence.py` 禁词重写与 05D 正则保安/5 维账本）；研究重构为 3 节点真 LLM 反思闭环 + 05C 极简异步任务 | 聊天恢复丝滑流式，研究成为真正的 Deep Research 短循环 |
| **Wave 4** | **记忆、轻提醒、彻底压表与前端瘦身（已完成）** | `012` 迁移将全库压至 14 张核心表；落地 2+1 备忘录记忆 + Dreaming v2 + Episode 混合回忆；06 改为极简关注清单 + LLM 快评轻提醒；前端落地一键直跑、方案 B 高熵减研报、单通道状态同步、拆包懒加载（36.3 kB）与精简测试（后续双图 Checkpointer、砍主聊 `evidence`、主聊插话与泛化研究 Skill 化归入 **Phase 6**，见 `docs/specs/0007-phase6-generalized-research-and-checkpointer.md`） | 前后端交互完全对齐单人日常直觉，消除 3 套轮询、22 张退役表与大包告警 |

---

## 关联延后清单索引（全部在 `.planning/backlog/`）

- 记忆（03/03b）：`ticket03-memory-simplification.md`
- 目标授权（04）：`ticket04-auth-simplification.md`
- 数据/检索/存储/流式/超时（05B）：`ticket05b-*.md`（6 份）
- 研究发起/后台任务/研报阅读/前端测试（05C）：`ticket05c-*.md`（4 份）
- 主聊研究委派（05D）：`ticket05d-main-chat-research-simplification.md`
- 持续跟踪/提醒/个人中心（06）：`ticket06-proactive-and-personal-simplification.md`
- 全仓扫雷与分波次总蓝图：`repo-wide-slimming-blueprint.md`（本文件）
