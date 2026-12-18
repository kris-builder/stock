# 05-research-subagents-and-debate — 专业投研 Sub-Agent 与无状态多空辩论

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`planned`
- **Blocked by**：`04-goals-and-background-tasks`

## 必读文档指针

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L45–L48`）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L12–L34`）、`docs/DATABASE.md`（`L12–L44`）

## 并行隔离边界

- **工作树 / 分支**：基线已合入 `04` 的 `main`；新分支 `feat/05-05-research-subagents-debate`
- **独占 / 共享文件**：PG 迁移 `008_research_reports.sql`（`copilot_uuidv7()` 主键）、`backend/copilot/subagents.py`、`backend/copilot/debate.py`、研究报告归档与按需读取工具

## What to build

将专业投研能力封装为**独立上下文、严格隔离权限的专业子 Agent**，挂载到主 Agent 与后台任务框架之上：

1. **PG 迁移 `008_research_reports.sql`**：
   - `research_report`（`id UUID PRIMARY KEY DEFAULT copilot_uuidv7()`, `task_id`, `conversation_id`, `goal_id`, `report_type['stock'|'sector'|'financials'|'debate']`, `symbols TEXT[]`, `summary`, `key_findings_json`, `uncertainties_json`, `evidence_refs_json`, `full_markdown`, `as_of`, `created_at`, `fts_tsv`）。
2. **隔离上下文专业子 Agent（复刻 Hermes/OpenClaw 委派隔离）**：
   - 支持 4 类专业子任务：单标的深度研究、行业/宏观研究、财报与公告拆解、**2 轮无状态多空辩论（`max_rounds=2` 硬编码收敛 + 3 大反证假设）**；
   - **严格上下文与权限隔离**：子 Agent 仅获得任务相关的最小必要背景，共享现有只读 FastMCP 投研工具与确定性 `Decimal` 财务计算，**严格禁止子 Agent 直接写入或修改 `User Profile` / `Core Memory`**；
   - 仅向主 Agent 回传限长结构化精简契约：`{ task_id, summary, key_findings, uncertainties, evidence_refs, report_id, as_of }`，几十万字的原始工具调用与长报告全留存在独立任务与 `research_report` 中，主 Agent 可按需读取报告全文或继续追派。
3. **合规与防幻觉门禁**：
   - 严禁输出确定性荐股/目标价；所有结论附带来源标题、链接与 `as_of` 时间，无公开证据显式拒答；子 Agent 步数与 Token 预算硬封顶防止失控循环。

## Acceptance criteria

- [ ] **场景 1（上下文隔离与精简回传）**：主 Agent 派发单标的深度研究后，几十 KB 原始公告/财报观测不直接进入主对话上下文，主 Agent 仅收到结构化结论与 `report_id`，用户追问细节时可按 `report_id` 回读报告全文。
- [ ] **场景 2（2 轮无状态多空辩论收敛）**：触发多空辩论子图严格在 `max_rounds=2` 内收敛，输出多空并列观点、3 大反证假设与完整证据引用，零确定性荐股措辞。
- [ ] **场景 3（权限边界保护）**：验证子 Agent 工具集中不包含 `memory_write`/`memory_update`/`memory_forget` 写权限，无法篡改用户核心画像。
