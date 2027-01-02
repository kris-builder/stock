# Spec 0006 · Personal Agent 与个股深度研究（单人极简瘦身基线）

- **Status**：`Active`（2027-01-02 已随 Phase 5.5 Wave 1–4 全部落地完成校准，替代旧版重型多租户/强审计契约；下一阶段泛化深研 Skill 与 Checkpointer 演进见 `docs/specs/0007-phase6-generalized-research-and-checkpointer.md`）
- **Owner**：Orchestrator / Product Owner
- **Scope**：**本地单人、永远只有一个主对话（类似 Muse）** + 独立页面与主对话双入口共用的轻量个股深度研究；以极简、泛化、丝滑可用为核心目标。

---

## 1. 核心架构与能力边界

1. **泛化能力优先，严禁点对点补丁**：
   - **本地极简高频原语**：行情日线（BaoStock 主 / AKShare 备）、确定性 `Decimal` 财报、法定公告目录、财经快讯（不再为单个长尾指标如 ETF 持仓、股东、可转债等不断手写专用适配器与缓存类）。
   - **泛化能力与可插拔扩展**：独立 AI 联网搜索 API + 独立子进程本地 PDF 按目录/关键词翻页读 + 后续可插拔外部 **MCP Client**（统一套用 `deadline.py` 超时与截断保护，实时查各类长尾数据）+ 大模型推理。
   - **通用 RAG 组件实际定位**：`embeddings.py`、`reranker.py`、`announcement_chunks.py` 保留代码；其中 `embeddings.py` + `reranker.py` 已在 Wave 4 接入聊天历史 `Episode` 混合回忆（无 Key 自动回退 PG FTS）；公告默认入库向量化保持关闭。
   - 禁止再写单公司选择器、单行财务表格像素提取、中文关键词硬路由或为单个场景新增审计/修订/游标表。
2. **基础设施极简化**：
   - **单一 PostgreSQL 16 + 本地持久化文件目录（彻底 0 Redis）**：砍掉 `redis` 与 `redis-lock` 容器及 Lua 锁脚本；单飞锁与会话防重用进程内 `Lock`，热缓存/退避用 `TTLCache`（需跨重启保留的轻缓存按需落 PG `kv_cache`）。
   - **1 份轻量 Pydantic 工具注册表**：替代 `FastMCP` 壳与 `guardrails.py` 重复手写参数校验，自动导出 OpenAI Schema 并校验入参（Wave 4 收敛至 18 个工具；未来需要对外提供 MCP 服务再包薄壳）。
   - **3 档集中超时**：全链路复用 `deadline.py`（整轮总预算 / 常规外部调用 10–15s / 大 PDF 60s），放宽主聊 2000 字符输入硬限。

---

## 2. 四大核心模块瘦身契约

### 2.1 单一主对话（LangGraph 1.x 现代重构 · Wave 3）
- **静态编译 `async` 2 节点主图（`agent ↔ tools`）**：启动时编译一次，运行态依赖通过 `config` 注入，彻底删除每轮动态建图、`nonlocal` 闭包状态与多余 `synthesize` 节点；过渡期同步 DB 操作通过 `asyncio.to_thread` 桥接。
- **恢复真流式直出**：主图 `astream()` 实时透传 token 与工具事件，彻底砍掉 `evidence.py` 展示前憋整段重写与 `UNSAFE` 禁词正则；硬数字与来源链接通过独立结构化数据卡片呈现，与 AI 文字解读视觉分离。
- **上下文与护栏**：保留 `chat_entry` 单一真相源、预算驱动 `Handoff v2` 与历史按需检索、大输出分级 `ArtifactStore`；`guardrails.py` 缩减至 ~50 行（单轮调用次数上限 + 同参数死循环熔断 + 长输出截断）。

### 2.2 个人记忆（2+1 备忘录模式 + Dreaming v2 · Wave 4）
- **1 张极简记忆表（`memory_document` 瘦身）**：采用 `profile / core / episode` 2+1 结构（`Episode` 存高价值决策摘要 + 紧凑 `seq_ranges` + 可选向量混合回忆，辅以 `kv_cache` 存 Dreaming 水位与完整重写草稿，支持 `prev_content` 单步撤销）；砍掉 `memory_revision`、`memory_consolidation_cursor`、`epoch_memory_snapshot` 与 `memory_recovery.py`。
- **零审批、零黑名单**：**彻底删除 `SENSITIVE` 敏感词黑名单**、候选审批流、双版本乐观锁、合并预览及全网遗忘子串打码；用户说“记住/忘掉”或后台空闲 Dreaming 直接增删改生效，个人中心像备忘录一样自由编辑删除；`read_chat_history` 支持闭区间，`search_chat_history` 返回 `seq` 打通二级原文回溯。

### 2.3 个股深度研究（一键直跑 + 真 LLM 反思闭环 · Wave 2–4）
- **3 层极简数据底座（Wave 2）**：PDF 原件按哈希存本地磁盘（移出 PG `raw_bytes`）；暂停公告默认向量 RAG 与父子表重复抄写；砍掉 `financial_metric_revision` 表及“全局历史复盘硬锁”，修复冷启动新股查不到财报 Bug（AI 可按需传起止日期）；接入独立 AI 搜索 API。
- **3 节点真 Deep Research 图（Wave 3）**：在保留 LangGraph 的前提下，将 6 步无模型直线流水线替换为 **`gather → reflect(LLM 反思信息缺口) → report(生成结构化研报)`** 条件边闭环，去掉外层 `while` 循环与 `UNSAFE` 证据静默丢弃。
- **极简发起、后台执行与研报阅读（Wave 3–4）**：
  - 一键直跑 + 极简档位（快查 / 标准 / 深度），砍掉强制两段式草稿编辑与乐观锁冲突 UI；
  - 进程内极简异步任务管理器（限并发 1–2）+ 轻量任务状态记录，砍掉多机租约/心跳/消息箱与 5 维日预算双账本（改简单每日次数上限）；
  - **主聊极简 3 工具**：`start_research`（同标的在途复用，直接启动）、`get_research_status`、`read_report`，砍掉 7+ 条中文正则意图保安与机器人回执模板；
  - **方案 B 高熵减结构化研报**：首屏聚焦「一句话核心判断 + 关键硬指标卡 + 3–4 条核心论点（带引用角标）+ 关键风险/待核对点 + 编号来源清单」，统一开放本地归档 PDF 预览/下载，砍掉版本树与前端规则 Diff（改历史时间列表 + 一键 AI 对比上一版）。

### 2.4 关注清单与轻提醒（Wave 4）
- **极简关注 + LLM 轻提醒流**：砍掉 L1–L4 授权分级、改条件重置授权、8 级数据库串行写锁、`proactive_event_log` 队列与 4 指标硬编码假设引擎。
- 后台轻量定时检查关注标的新公告与收盘异动，有真实变化时由大模型生成 2 句人话快评 + 原始链接推送站内轻提醒（附“一键展开深研”按钮）；仅在重大定期报告或用户手动点击时启动后台深研。
- 前端收敛为单通道状态同步（消除 2s/5s/30s 三套轮询），按需拆包懒加载消除 Vite 500KB 大包告警。

---

## 3. Testing Seams（测试接缝与门禁）

- **主测试接缝**：FastAPI HTTP + SSE 路由与 Pydantic 工具注册表，运行在**单一真实 PostgreSQL 16**（无 Redis）与真实 LangGraph 状态机上，仅对外部行情/AI 搜索/LLM 接口提供测试替身。
- **真数据端到端冒烟**：除自动化单测外，改动外部数据源、流式对话或深度研究后，必须用真实 A 股/ETF 标的跑 1 次端到端冒烟，核对真实日期、条数、耗时与流式输出体验。
