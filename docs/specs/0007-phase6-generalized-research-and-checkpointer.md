# Spec 0007 · Phase 6 主聊插话、双图 Checkpointer 与泛化研究 Skill 底座

- **Status**：`Proposed`（2027-01-02 用户拍板定稿，作为 Phase 5.5 收官后的 Phase 6 实施规格真相源）
- **Owner**：Orchestrator / Product Owner
- **Scope**：在不新增容器、不重复造第二套编排引擎的前提下，完成主聊交互与状态边界加固、记忆双时间戳软失效、以及“1 套泛化深研底座 + 3 个可插拔 Skill”的能力升级。

---

## 1. 设计底线（延续 Phase 5.5 红线）

1. **单一基础设施**：继续仅保留单一 `PostgreSQL 16` + 本地 `.data/` 目录（0 Redis、0 Neo4j 图库）。
2. **绝不另造多套编排**：规范个股研报、泛化行业/主题深研、行业方向标的筛选 **100% 共用同一套 LangGraph 研究底座**，差异全部通过轻量 `ResearchSkill` 配置（Plan 指南 + 可用工具子集 + 输出模板/校验）注入。
3. **合规与确定性底线**：行业筛选仅输出“候选标的清单 + 确定性财务/估值指标对比 + 催化与风险”，**严禁输出确定性荐股、买卖指令或目标价**；所有硬财务/估值指标由确定性 Python/`Decimal` 或结构化接口拉取，严禁仅靠搜索摘要编造股票名单。

---

## 2. Phase 6A · 主聊交互、状态重构、双图 Checkpointer 与记忆双时间戳

### 2.1 主聊前端支持“回答中插话”
- **排队发送（Queue）**：AI 回答中（`busy === true`）允许用户继续输入并提交到待发队列，上一轮流式结束后前端自动发送下一条。
- **打断并发送（Interrupt & Steer）**：提供一键“打断并发送”，先调用现有 `cancelChat` 停止当前流，再立即发出新消息，无需手动先点停止再重发。

### 2.2 清理主聊半废弃的 `evidence` 尾巴（仅留 `citations`）
- **删除**：`AgentState.evidence`、`agent.py` 中 `_collect_evidence` 硬拼中文事实句子的逻辑、`evidence.py` 中仅服务于主聊的 `public_facts` 与 `report_facts`、以及前端 `copilot-contract.ts` 中从未渲染的 `card.facts` / `card.headline` 强制校验。
- **保留与修复**：仅保留前端真实渲染的 `citations`（出处链接、标题、来源与披露时间）与 `disclaimer`/`research` 字段；修复 `_extract_symbol_from_text` 仅抽首只股票导致多股对比时漏掉第二只股票引用的缺陷。
- **保留研究侧工具函数**：`evidence.py` 中深度研究仍使用的 `session_window`、`decimal_match`、`render_metrics`、`period_matches` 保留或内联至研究模块。

### 2.3 主聊与研究双图接入 PostgreSQL Checkpointer
- **组件选型**：引入官方 `langgraph-checkpoint-postgres` 复用现有单一 `PostgreSQL 16`（零新容器）。
- **严格区分 `State` 与 `config`（断电重启测试法）**：
  - **迁入 `State`（必须可 `json.dumps` 序列化）**：`messages`、`pending_tool_calls`、`citations`、`step`、`tool_calls_count`、`call_fingerprints`、`remaining_tool_budget`、`turn_usage`、`consecutive_bad_batches`、`applied_mask_seq` 等一切重启后丢失会导致业务失忆的状态；
  - **保留在 `config["configurable"]["runtime"]`**：仅放不可序列化或进程级句柄（`llm`、`tool_schemas`、`execution_context`、`control`、`expires_at`、`run_sync`）。
- **单一真相源边界（防双写打架）**：
  - `chat_entry` 继续作为面向 UI 展示、Dreaming 整理与历史检索的业务日志；
  - Checkpointer 专职图执行态快照与断点恢复（研究图支持崩溃后从上一节点续跑；主聊以 `thread_id = turn_id` 或明确按单轮/单 Epoch 生命周期隔离清理，避免与 `chat_entry` 长期双写漂移）。

### 2.4 记忆表 `memory_document` 增加双时间戳软失效（0 新表、不上图谱）
- 新增前向迁移为 `memory_document` 增加 2 列：`valid_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`（观点/事件生效时间）与 `invalid_at TIMESTAMPTZ`（默认 `NULL` 表示现行有效；被后续新结论推翻或更新时写入失效时间而非物理删除）。
- **检索行为**：
  - `memory_search` 与 Dreaming 默认过滤 `WHERE invalid_at IS NULL`，杜绝“1 月看好红利、3 月转成长”新旧相反观点同时召回打架；
  - 返回每条 `Episode` 必须显式携带 `valid_at` / `invalid_at` 绝对日期；当用户显式追问“以前/年初怎么想的”时，支持 `include_historical=True` 按 `valid_at` 展示观点演变时间线。
- 明确拒绝引入 Neo4j / Graphiti 等重型时序知识图谱。

---

## 3. Phase 6B · 1 套泛化深研底座 + 3 个可插拔 Skill

### 3.1 泛化研究图底座：`plan → gather → reflect → report`
- **解除 `symbol` 强绑定**：`background_task` 与 `research_report` 的 `symbol` 改为可空（个股研报必填，行业/主题/筛选研究可空），同时新增 `skill_name` 字段标识研究技能类型。
- **新增轻量 `plan` 首节点（对标 Google Deep Research 思路，无审批阻塞）**：
  - 任务启动后由 LLM 在 ~2–3 秒内生成结构化研究方案（3–5 个子问题 + 每个子问题对应的数据源/工具），立即持久化并推送前端进度展示；
  - **砍掉“暂停等用户点确认”阻塞环节**：出完 Plan 自动流转进 `gather → reflect → report`；用户看到 Plan 若想补充方向，直接通过现有 `supplement_version` + `Command(goto="gather")` 机制中途插话折返即可。
- **主聊直接补充在途研究（可选顺手补齐）**：允许主聊对正在运行的同主题/同标的研究追加 `supplement`，消除“只能在研究详情页插话”的体验割裂。

### 3.2 3 个内置可插拔 Skill（共用同一套底座与前端任务通道）

| Skill ID | 定位与入口 | 核心特点与工具子集 | 输出结构 |
| --- | --- | --- | --- |
| `equity_report` | **个股标准研报**（独立研报板块，输入股号） | 强绑定 `symbol`；优先调用本地确定性行情、财报、公告 PDF、快讯 + 联网补充 | 卖方规范章节：核心判断 / 业务与竞争格局 / 财务质量与现金流核验 / 估值与催化 / 核心反证与风险 + 编号出处 |
| `deep_research` | **泛化深度研究**（行业 / 产业链 / 公司 / 宏观主题） | 不强制 `symbol`；`plan` 自由拆题，以 Tavily→博查联网搜索 + 财经快讯 + 必要时个股原语交叉核验 | 面向人眼熵减的主题研报：核心结论 / 产业链或逻辑拆解 / 多方证据对比 / 分歧与不确定性 + 编号出处 |
| `sector_screener` | **行业方向标的筛选**（按行业/主题筛选候选股） | 新增 1 个**确定性板块筛选工具**（如 AKShare 行业/概念板块成分 + 批量拉取 PE/PB/ROE/营收与净利增速排序），先用确定性代码筛出 Top N 候选，再由 `gather/reflect` 深挖基本面与催化 | 候选标的对比表（硬指标由 Python 确定性填充）+ 核心筛选逻辑 + 逐只风险提示（**严禁荐股/目标价**） |

---

## 4. Testing Seams（测试接缝与验证门禁）

- **单 PostgreSQL 16 集成验证**：覆盖 Checkpointer 断点恢复（模拟中断后从上一节点续跑且不重复发布）、`memory_document` `valid_at`/`invalid_at` 过滤与历史演变查询、以及 `plan → gather → reflect → report` 三种 Skill 路径。
- **真数据端到端冒烟**：
  1. 主聊回答中途“排队发送”与“打断并发送”实测，验证 `card` 仅含 `citations` 且多股对比两只股票引用齐全；
  2. 分别跑通 1 次 `equity_report`（真实 A 股）、1 次 `deep_research`（无 `symbol` 行业主题）、1 次 `sector_screener`（真实板块成分筛选），核对真实日期、指标来源与耗时。
