# Ticket 05A 独立复核报告（Gemini Neon High 只读审查）

- **审查模型**：`antigravity / gemini-4-neon`（`thought_level=high`，异构独立只读审查）
- **审查对象**：工作树 `E:\stockagent\stock-p5-05A`，分支 `feat/p5-05a-stock-research-engine`（`git diff main..HEAD`）
- **一审结论**：`PASS WITH MERGE CHECKLIST`（0 High / 1 Medium / 4 Low）
- **二审定向复核结论**：**`APPROVED`**（初审 1 项 Medium 与 3 项 Low 全部高质量修复并通过定向复核；余 1 项适配器超时透传按约定留给 05B）

## 初审发现与返修闭环

| 级别 | 位置 | 初审问题 | 返修验证结论 |
| --- | --- | --- | --- |
| Medium | `backend/copilot/research.py:275-283, 332-340` | `GET /research/tasks` 将 `research_run.id` 暴露为 `id`（与按 `task_id` 查详情冲突），且详情缺顶层 `task_id/symbol/as_of/plan_id/plan_version` | 已关闭：列表联表 `t.owner_id=r.owner_id` 投影 `t.id as id, r.id as run_id, r.task_id`；详情补齐顶层元数据，`test_plan` 覆盖 |
| Low | `backend/copilot/research_graph.py:115-126`、`research_sources.py:139-148` | `expand()` 对零增量化操作写全零账目，且在未确认搜索额度前消耗 `steps=1` | 已关闭：外部取证在 `engine.call` 原子合并预扣 `steps` + `searches=1`；本地路径跳过全零预扣，`test_no_search_no_step` / `test_no_empty_task_reservation` 覆盖 |
| Low | `backend/copilot/research_sources.py:103-116` | `financial()` 缺 `REPORT_TYPES` 非季末守卫，且 `operating_cashflow_yoy_pct` 用原始 `str(growth)` | 已关闭：补齐 `REPORT_TYPES` 过滤与 `quote(growth)` 格式化，`test_deny_and_cutoff` 覆盖 |
| Low | `backend/copilot/research.py:68-73, 305-350` | 纯 `GET` 详情与轮询误带 `FOR UPDATE` 排他行锁 | 已关闭：纯读路径传 `for_update=False`，全部写/领取/发布路径保留 `for_update=True` 与原锁序，`test_poll_read_only` 在 `SET TRANSACTION READ ONLY` 下验证通过 |
| Low（延后） | `backend/copilot/research_budget.py:153-163` | 同步外部适配器超时透传 | 按约定留给 `05B` 适配改造，已在 `05A-SUMMARY.md` 诚实声明 |

## 核心架构与契约核查结论

1. **严禁边界**：`001`–`007b` 历史迁移未改；未改动 `frontend/`；未提前引入 `05B` PDF/网页检索或主聊流式核验；未在主 Agent `FastMCP`/`CopilotToolbox` 注册研究工具（归属 `05D`）；无第二套调度器或 `PostgresSaver`。
2. **P0-1 入队、原子发布与产物分离**：通用 `POST /api/copilot/tasks` 拒绝任意 `stock_research`；`POST /plans/{id}/start` 同事务锁计划、冻结版本、入队并由 `research_run_initial_start_uidx` 防重复初次启动且不阻断手动 `retry`；原子发布锁序为 `background_task → research_run`，复核租约/截止/取消/`supplement_version` 后同事务落库报告、章节、`succeeded`、事件与 Outbox；`Tasks.read(action="artifact")` 对仅含 `report_id` 的任务返回 `404 ARTIFACT_NOT_AVAILABLE` 无 `KeyError`。
3. **P0-2 时限与预算账本**：`total_deadline_at` 首次领取持久化且重领/手动重试不重置，`execution_deadline_at` 支持 420s 深度档；`research_budget_ledger` 落唯一 `reservation_id`、单次结算 CAS、超时/崩溃保留 `unknown_held`、纳入 `embed`/`rerank` 计量、规划与执行分开记账并防重复 `POST /plans` 双扣。
4. **P0-3 `as_of` 时点隔离**：四类时间戳独立保存；`visible()` 排除未来时刻、`unknown` 精度与同日上海零点；财报逐期校验 `published_at` 与历史 `updated_at <= as_of` 且不复用最新期出处；行情按 `raw` 不复权先滤 `trade_date <= as_of` 再聚合；公告/快讯先按时点过滤再 Top-K 截断。
5. **P0-4 步骤断点、补充竞态与非重试终态**：`step_key` 区分正反阶段与输入版本，步骤与证据落库均复核运行权；补充与发布同锁序仲裁，补充先提交绝不静默丢弃、发布先提交返 `409`；确定性终态（`zero_evidence`/`unauthorized`/`budget_exhausted`/`invalid_plan`）置 `retryable=False` 不重试。
6. **P0-5 问题相关性、财务背离与不可变报告**：逐问题判定且仅有行情问海外竞争力落 `zero_evidence` 不伪造成功；`divergent()` 采用同口径同期 `Decimal` 利润增/现金流降规则（无未定义 0.7）；PG `BEFORE UPDATE OR DELETE` 触发器锁死报告、章节、证据快照与冻结计划版本不可变；引证逐项核对归属/run/标的/时点；并发 `continue` 成树分叉；越界工具抛 `PermissionError`；全部 `/api/copilot/research/*` 跨用户同构 `404`。
7. **文档与迁移**：9 张新表全部采用 `UUID PRIMARY KEY DEFAULT copilot_uuidv7()`；既有测试仅追加 `008_research_reports.sql`；`STATE.md`（34 行 <= 100，已更正 03b 为 PR #28 已合入）、`HANDOFF.md`、`DATABASE.md` 目录同步准确。
