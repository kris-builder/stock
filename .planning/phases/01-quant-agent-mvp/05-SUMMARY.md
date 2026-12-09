# 05-SUMMARY — LangGraph 研发反思闭环与 SSE

- **关联子票**：`tickets/05-langgraph-research-agent.md`
- **Source Branch / Source Commit**：`feat/05-langgraph-research-agent` / `18695651132de0374a4510fc78df23e9e06a2f9d`
- **交付状态**：`dev-complete`

## 1. 变更文件清单

- `backend/agent/llm.py`：统一 OpenAI 兼容模型调用，按实际返回的 Token 数和可配置单价累计美元估算成本。
- `backend/agent/graph.py`：编排策略版本生成、沙箱校验、回测与反思，按轮次上限终止并持久化图检查点。
- `backend/agent/api.py`、`backend/agent/store.py`、`backend/agent/__init__.py`：接收研发任务，持久化七类事件，支持实时 SSE 与 `Last-Event-ID` 断点续收。
- `backend/migrations/005_research_run.sqlite.sql`：新增研发运行与事件表。
- `backend/app.py`、`backend/tests/test_research_agent.py`：组装依赖并通过 HTTP + SSE 验证反思修复、上限终止、计量、输入校验、实时推流、断点重放及迁移升级。

## 2. 验证与测试证据

| 验证项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| TDD 红阶段 | `pytest backend/tests/test_research_agent.py -v > logs/wave3-05-test.log 2>&1` | `1` | 0 通过，8 失败，缺少 `llm_provider` 注入口 | `logs/wave3-05-test.log`（已由最后一次定向测试覆盖） |
| HTTP + SSE 定向验证 | `pytest backend/tests/test_research_agent.py -v > logs/wave3-05-test.log 2>&1` | `0` | 12/12 通过，1 条 LangGraph 依赖弃用预告 | `logs/wave3-05-test.log` |

- **未验证项 / 阻塞**：真实模型调用、切片 03 的真实 Walk-Forward 门禁及独立审查待验。本轮使用真实沙箱、基础回测和 SQLite，门禁结果通过注入评估器控制。

## 3. 偏差登记与知识晋升（Deviations & Promotion）

- **偏离原 Spec / Ticket 的改动**：POST 按子票指定的 API 契约使用 `universe`，覆盖 Spec 第 72 行的 `universe_id` 表述。当前默认基础评估器保存 `BACKTEST_ONLY` 报告后以 `GATE_UNAVAILABLE` 终止，真实达标路径依赖切片 03 接入。
- **运行约定**：回测使用仓库内已同步的对齐日线、沪深 300 ETF 基准、100,000 元初始资金和现有费用默认值。`RESEARCH_DEFAULT_MODEL_PROFILE` 默认 `deepseek`，可设为 `qwen`。各配置支持 `RESEARCH_<PROFILE>_API_KEY`、`BASE_URL`、`MODEL`、`INPUT_USD_PER_MILLION` 和 `OUTPUT_USD_PER_MILLION` 后缀覆盖。
- **恢复边界**：重启后可通过 SSE 重放已存事件，图检查点继续保存在 SQLite。中断运行会追加 `RUN_INTERRUPTED` 终止事件，保留此前的试跑与成本记录。中断后终止运行可以避免自动重试造成的重复版本和试跑。
- **需晋升至 `.planning/STATE.md` 或 `docs/` 的长期规则**：无。单进程运行边界和定向验证接缝沿用现有约束。
