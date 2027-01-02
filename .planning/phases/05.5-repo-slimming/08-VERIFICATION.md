# 08-VERIFICATION — Wave 3C 独立只读审查结论

- **审查结论**：`APPROVED`（0 项 P0 阻塞，3 项非阻塞 P1）
- **审查模型**：`antigravity/gemini-helium`（`thought_level=high`，同波次热复用独立只读审查线程）
- **审查对象**：分支 `refactor/w3-dev`（Ticket 08：`08-simple-budget-and-inprocess-tasks.md`）

## 核心门禁核验

- **极简预算与限额**：`backend/copilot/` Python 代码中 `research-v1-byte-bound`、`cost_usd`、`heartbeat`、`research_budget_ledger` 均零残留；`research_budget.py` 仅保留 `max_steps`（quick=3 / deep=6）与 `max_duration_seconds`（quick=180 / deep=420）及上海自然日任务数上限（默认 20）；`research_graph.py` 并发扇出前裁剪 `pending` 且彻底移除 `OpenAICompatibleProvider.rates(None)`（收口 Wave 3B P1 #2）。
- **在途复用与一键直跑**：`candidate()` 仅复用同用户同标的、`task_type='stock_research'`、`goal_id is null`、`pending`/`running` 且未请求取消的普通在途任务，不抓取监控目标或已完成报告；`force_refresh=True` 与显式 `parent_report_id` 跳过复用；`ResearchAutonomyPolicy` 默认 `enabled=True`、`max_depth="deep"`，支持 `quick`/`deep` 与 `public_web_search` 直跑。
- **单进程取消、租约与超时收口**：`runs.py` 与 `tasks.py` 均移除逐轮/逐任务后台 DB 心跳线程；`claim()` 将 `lease_expires_at` 与 `execution_deadline_at` 对齐执行截止，`recover()` 正确接管崩溃进程残留；`Tasks._signals` 按 `(task_id, lease_epoch)` 隔离防串代；`agent.py` `AsyncOpenAI` 45s 读取超时与整轮 `TimeoutError` 透传已干净落地（收口 Wave 3A P1 #1）。
- **兼容与确定性门禁**：未触碰 `frontend/`、SQL 迁移、RAG 三文件及 `proactive.py`/`goals.py`/`notifications.py`；`ruff check` 0 错误；3A/3B/3C 共 39 项离线定向单测 `2.66s` 全绿；隔离 PG16 116/117 通过（唯一失败的 `test_copilot_p5_ticket06.py:96` 已核实为既有硬编码日期 `2027-01-01` 时钟炸弹，由 Orchestrator 在合入前统一修复）。

## 非阻塞 P1 观察

1. `Budget.pool` 默认取 `min(MAX_WORKERS=2, COPILOT_RESEARCH_PARALLEL_WORKERS=4)`，后续若并发研究多源吞吐紧张可按需放宽。
2. `test_copilot_p5_ticket06.py:96` 硬编码日期由 Orchestrator 改为相对公告时间以消除日期漂移。
3. `agent.py` `httpx.Timeout` 外层已有 `asyncio.timeout` 兜底截断，无越界风险。
