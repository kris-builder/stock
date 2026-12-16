# Phase 5 新对话交接单（HANDOFF）

> 本文件用于开启干净新对话无缝进入 **Phase 5（P1）**。请新对话启动时按顺序读取：`AGENTS.md` → `.planning/STATE.md` → `.planning/ROADMAP.md` → 本文件。

## 1. 当前基线与环境真态

- **主干基线**：`main` 已包含 Phase 4 全部交付（PR #18 / #19 / #20）、实盘数据缺陷修复（PR #21）以及冗余 24 字流式正则护栏清理 + 新版渐进路线图。
- **本地服务**：Docker Compose `postgres`（`127.0.0.1:5432`, PG16 pgvector）、`redis`（`127.0.0.1:6379`, `allkeys-lru`）、`redis-lock`（`127.0.0.1:6380`, `noeviction`）；`.env.local` 含 DeepSeek 与阿里云百炼 Key（已 gitignore，严禁打印或入库）。
- **本地参考源码仓**（已克隆在 `reference/repos/`）：
  - `reference/repos/pi/packages/agent/src/agent-loop.ts` & `agent.ts`
  - `reference/repos/deer-flow/backend/docs/summarization.md`、`LOOP_DETECTION.md`、`GUARDRAILS.md` 及 `reference/repos/deer-flow/backend/packages/harness/deerflow/agents/` 中间件实现

## 2. 本阶段已锁定的架构与预算底线

1. **¥0 免费数据与资讯方案（个人自用 MVP）**：不接付费机构数据终端，不引入 GraphRAG（规避单跳百倍 Token 税）；保留 `BaoStock` + `AKShare` 免费接口 + 巨潮/东财公开披露 + 开源 `IBM Docling`（按需解真实长 PDF）+ 免费全网搜索可选熔断开关。
2. **工具边界铁律**：参数全权交由大模型决策、Schema 描述清晰、工具如实返回 `as_of` 与 `NO_EVIDENCE`；不在工具层硬编码业务规则，不在 `SYSTEM_PROMPT` 写死机械步骤微操。
3. **合规边界**：已删除冗余的 24 字流式正则护栏，合规红线由 `SYSTEM_PROMPT` + 显式免责声明承担，保持 0 延迟真流式体验。
4. **先建完整 Agent，后做金融模型效果升级**：四层金融投资方向模型优化（推理分层路由 → 金融 Skill → `FinS-Pilot` 多 Seed 评测 → `Fin-R1` 路线 SFT+GRPO）已登记至 `.planning/ROADMAP.md` Phase 6+，暂不提前插队。

## 3. 新对话第一步：启动 Lesson 2 + Phase 5 Wave 1（Agent Runtime 三件套）

> **先讲透源码再动手**：遵循人机共研与 4 行签字卡铁律，先不要写业务代码，按以下顺序推进：

1. **Lesson 2 源码共研（必先完成）**：对照读取并带人类讲透三份真实源码/机制——
   - `Pi Agent` `agent-loop.ts` / `agent.ts` 的双层事件循环（`steer` 运行中插话纠偏、`followUp` 排队续问）与 `AbortSignal` 中断取消机制；
   - `DeerFlow` `summarization` + `dangling_tool_call_middleware`（断流后孤儿 `tool_calls` 自动修补）；
   - `LangGraph PostgresSaver` 多轮会话持久化 + **KV-Cache 经济学**（静态前缀锁定禁止放动态时间戳、短程 ≤20 轮 Append-Only、长程每 ~10 轮或达水位阈值触发块级可恢复掩码 Block Masking、`redis-cache` + `read_cached_output` 分页回读）。
2. **锁定 Wave 1 Spec 与 4 行签字卡**：产出 `.planning/phases/05-debate-and-memory/` Spec 与切片票据，明确 `session_id` / `run_id` / `cancel/{run_id}` / 并发互斥 / `steer` & `followUp` API 契约与测试接缝，获人类拍板后再切新分支编码。
3. **后续 Wave 衔接（均已在 `.planning/ROADMAP.md` 逐项锁死，不漏项）**：
   - **Wave 2（Lesson 3）**：¥0 免费资讯供给与 RAG 边界重构（公告目录 SQL vs 正文 RAG 解耦、东财新闻剥离出 PG、L1 索引卡 → L3 精读渐进加载、SimHash 18h 去重 + `T1–T4` 权威分级 + 双时态 `as_of`、异步/按需真长文 Docling 唤醒父子块 RAG、补个股单季环比/净现比与五元组溯源）。
   - **Wave 3（Lesson 4）**：三表记忆（`user_portfolio`/`trade_journal`/`user_profile`）动态注入用户侧 + 确定性仓位诊断、`research_note` PG 表与 `.md`/`.csv` 导出、Sub-Agent 上下文隔离版多空辩论冷静器（`max_rounds=2`）。

## 4. 新对话操作红线提醒

- **先查证再开口**：任何代码、依赖或接口结论必须先读源码或跑命令核实。
- **4 行签字卡门禁**：动代码前先交 4 行签字卡（对标来源、是否真实现与妥协点、参数可配性、照抄 vs 自加边界）获批再写。
- **真数据端到端冒烟门禁**：凡改外部数据/RAG/SSE/Runtime/前端，除单测外必须用真实标的（如 `515880` / `600519`）实测并核对日期、条数、耗时与流式中断/多轮恢复行为。
- **单会话控长度**：聚焦当前单个 Lesson/Wave（约 15–20 轮内），切 Wave 时及时写交接单开新对话。
