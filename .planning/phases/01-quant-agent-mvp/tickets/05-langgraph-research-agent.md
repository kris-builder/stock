# 05-langgraph-research-agent — LangGraph 策略研发反思闭环与 SSE 轨迹流

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`02-sandbox-and-cn-backtest`（在 Wave 3 与 `03` 并行，通过 `BacktestEvaluator` 协议解耦）

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L17–L20`、`L31–L43`、`L66–L96`）
- **跨切片统一契约**：`.planning/phases/01-quant-agent-mvp/API_CONTRACT.md`（必须逐字段匹配第 1、5 节 DTO、7 类 SSE 事件与错误码）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L13–L40`）、`docs/DATABASE.md`（`L30–L44`）

## 并行隔离边界

- **工作树 / 分支**：基于 Wave 2 合入后的 `phase/01-quant-agent-mvp`；分支 `feat/05-langgraph-research-agent`（与 `03` 并行）
- **独占 / 共享文件**：独占 `backend/agent/`、`backend/migrations/005_research_run.sqlite.sql`、`backend/tests/test_research_agent.py`，并在 `backend/app.py` 仅增加 `llm_provider`/`backtest_evaluator` 可选依赖注入与挂载 `create_research_router(...)`
- **端口 / 测试库隔离**：测试端口 `18005`；使用独立临时 DuckDB/SQLite 目录

## What to build

搭建极薄 LangGraph 有状态策略研发与反思闭环（仅用 `langgraph` 状态图与 `SqliteSaver` Checkpointer，不引入重度 LangChain 杂项封装，严格对齐 `API_CONTRACT.md` 第 1、5 节）：

1. 实现基于 `httpx` 的统一 OpenAI 兼容多模型路由薄封装与 `LLMProvider` Protocol（支持默认 DeepSeek/Qwen 与按 `model_profile` 切换 Claude/GPT/Gemini），精确计量每次调用的 `prompt_tokens`、`completion_tokens`、`total_tokens` 与估算成本 `estimated_cost_usd`（十进制字符串）。
2. 构建 4 节点 LangGraph `StateGraph`：`Strategist`（提出策略假设并生成信号代码与参数，创建或追加不可变 `strategy_version`）-> `SandboxValidator`（调用 `SandboxRunner` 校验）-> `BacktestEvaluator`（调用注入的 `BacktestEvaluator` 协议执行 `walk_forward=True` 评估并持久化报告与 `trials_count`）-> `Reflector`（针对沙箱报错或门禁失败生成诊断与改进指令，回流至 `Strategist`，严格限制 `max_iterations` 在 `1..3`）。
3. 落地迁移 `005`（`research_run` 与 `research_event`），暴露 `POST /api/v1/research/runs`（返回 `202` `{ run_id, status }`，空 `prompt`/非法 `max_iterations > 3` 返回 `422 VALIDATION_ERROR`）与 `GET /api/v1/research/runs/{run_id}/stream`（SSE `text/event-stream`，按序发 `node_started` / `tool_called` / `sandbox_result` / `backtest_completed` / `reflection_triggered` / `run_completed` / `run_failed`，支持断点重放与实时流）。

## 负边界与严禁事项（Forbidden Scope）

- **严禁触碰**：`frontend/`、`backend/quant/*`（仅只读调用已有接口/Protocol）、`backend/market/*`（只读）、`pyproject.toml`、`docs/*`、`.planning/backlog/*`、`.archive/*`。
- **严禁越界实现**：本票不修改回测或 Walk-Forward 引擎实现，不实现模拟盘账本。
- **定向验证命令**：开发完成后仅运行定向单测并重定向日志：
  `pytest backend/tests/test_research_agent.py -v > logs/wave3-05-test.log 2>&1`
- **交付动作**：将实际执行的命令、退出码、通过数、日志路径与 `Deviations & Promotion` 写入 `.planning/phases/01-quant-agent-mvp/05-SUMMARY.md` 后 `git commit`（严禁 push `main` 或 `--no-verify`）。

## Acceptance criteria

- [ ] **场景 1（报错自动反思修复并达标）**：注入脚本化 `LLMProvider` Stub（第 1 轮输出含非法导入或未过门禁代码，第 2 轮根据反思修复并通过 Walk-Forward 门禁），验证 SSE 按序推送 `node_started`、`sandbox_result`、`reflection_triggered`、`backtest_completed`、`run_completed` 且策略流转为 `VERIFIED`。
- [ ] **场景 2（反思上限熔断）**：注入连续失败的 `LLMProvider` Stub，验证达到 `max_iterations`（默认 3）后干净终止并推送 `run_failed`，不会陷入死循环，且 `trials_count` 准确递增。
- [ ] **场景 3（Token 成本与输入校验）**：每次运行落盘非零 `token_usage` 与 `estimated_cost_usd`；传入非法 `max_iterations > 3` 或空 `prompt` 返回 `422 VALIDATION_ERROR`。
