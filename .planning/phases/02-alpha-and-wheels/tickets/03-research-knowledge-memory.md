# 03-research-knowledge-memory — RD-Agent 跨运行假设与成败记忆池

- **所属阶段**：`.planning/phases/02-alpha-and-wheels/`
- **关联 Spec**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`None`

## 必读文档指针

- **Spec 章节**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`（`L20–L23`、`L35–L36`、`L60–L62`、`L74–L75`、`L82–L87`）
- **工程与架构**：`docs/DATABASE.md`（`L13–L47`）
- **锁定契约**：`.planning/phases/02-alpha-and-wheels/CONTEXT.md`（`DEC-01`）、`.planning/phases/02-alpha-and-wheels/API_CONTRACT.md`（`L52–L81`）

## 并行隔离边界

- **工作树 / 分支**：从 `phase/02-alpha-and-wheels` 检出独立工作树与分支 `feat/p2-03-research-knowledge-memory`
- **独占 / 共享文件**：独占 `backend/migrations/006_research_memory.sqlite.sql`、记忆存储与研发图注入逻辑（在 `backend/agent/` 挂载路由到现有 `create_research_router` 或独立研究路由，**严禁修改 `backend/app.py` 避免与 `01`/`02` 冲突**，严禁动用 `007`/`008` 迁移号）
- **端口 / 测试库隔离**：独立 `18008` 与隔离临时 SQLite/DuckDB 测试目录

## What to build

1. 新增 SQLite 迁移 `006_research_memory.sqlite.sql` 创建 `research_memory` 表（遵循空库全量初始化与从 `005` 增量升级双验证）。
2. 在 `backend/agent/` 实现跨运行记忆读写与 SOTA 维护：
   - 研发会话（`research_run`）在结束前自动提取并持久化结构化知识条目（`hypothesis`、`reason`、`concise_observation`、`concise_knowledge`、8 维 `metrics_vector`、`is_sota`）；通过门禁且综合分超越历史记录时切换当前唯一或同类最优 `is_sota = true`；
   - 在启动新一轮研发生成上下文时，读取记忆库组装三元提示上下文（精炼历史教训摘要 + 最近相关失败/成功反馈 + 当前 SOTA 基线），严格控制最大注入条数与字符预算上限避免上下文膨胀。
3. 提供 `GET /api/v1/research/memory` 查询接口（支持 `sota_only` 与 `limit` 参数，挂载至现有 `backend/agent/` 路由体系下不触碰 `backend/app.py`）。

## Acceptance criteria

- [ ] **场景 1（跨运行记忆沉淀与复用）**：完成第一轮研发（无论通过或门禁失败）后，`GET /api/v1/research/memory` 可查到新记录与 `metrics_vector`；启动第二轮 `/research/runs` 时，注入给 LLM Stub 的 Prompt 实测包含上一轮 `concise_knowledge` 或 SOTA 摘要。
- [ ] **场景 2（预算限位与迁移增量）**：存在超过预算条数的记忆时自动裁剪至上限内不超预算；同时验证空库全新建表与从 Phase 1 `005` 基线升级至 `006` 均无报错且原有研究流程测试全绿。
