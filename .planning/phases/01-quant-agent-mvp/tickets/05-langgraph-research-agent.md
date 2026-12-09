# 05-langgraph-research-agent — LangGraph 策略研发反思闭环与 SSE 轨迹流

- **所属阶段**：`.planning/phases/01-quant-agent-mvp/`
- **关联 Spec**：`docs/specs/0002-quant-agent-mvp.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`03-walkforward-and-promotion-gate`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0002-quant-agent-mvp.md`（`L17–L20`、`L31–L43`、`L66–L96`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L13–L40`）、`docs/DATABASE.md`（`L30–L44`）

## 并行隔离边界

- **工作树 / 分支**：基于 Wave 3 合入后的基线；分支 `feat/05-langgraph-research-agent`（可与 `04` 并行）
- **独占 / 共享文件**：独占 `agent` 模块、SQLite 迁移 `005`（`research_run` 与 LangGraph Checkpoint 表）及 `/api/v1/research/*` 路由
- **端口 / 测试库隔离**：测试端口 `18005`；使用独立临时 DuckDB/SQLite 目录

## What to build

搭建极薄 LangGraph 有状态策略研发与反思闭环（只用图编排与 Checkpointer，不引入重度 LangChain 杂项封装）：

1. 实现统一 OpenAI 兼容多模型路由薄封装（支持默认 DeepSeek/Qwen 与按节点配置切换 Claude/GPT/Gemini），精确计量每次调用的 `prompt_tokens`、`completion_tokens` 与估算成本 `estimated_cost_usd`。
2. 构建 4 节点状态机：`Strategist`（根据用户自然语言提出有经济学逻辑的策略假设并生成信号代码与参数）-> `SandboxValidator`（调用 `SandboxRunner` 校验）-> `BacktestEvaluator`（调用 Walk-Forward 与参数稳健性门禁）-> `Reflector`（针对沙箱报错或门禁失败原因生成诊断与改进指令，回流至 `Strategist`，严格限制 `max_iterations <= 3`）。
3. 暴露 `POST /api/v1/research/runs` 与 `GET /api/v1/research/runs/{run_id}/stream`（SSE），持久化运行记录至 `research_run`；通过 FastAPI HTTP+SSE 测试接缝与 `LLMProvider` Stub 验证全链路。

## Acceptance criteria

- [ ] **场景 1（报错自动反思修复并达标）**：注入脚本化 `LLMProvider` Stub（第 1 轮输出含非法导入或未过门禁代码，第 2 轮根据反思修复并通过 Walk-Forward 门禁），验证 SSE 按序推送 `node_started`、`sandbox_result`、`reflection_triggered`、`backtest_completed`、`run_completed` 且策略流转为 `VERIFIED`。
- [ ] **场景 2（反思上限熔断）**：注入连续失败的 `LLMProvider` Stub，验证达到 `max_iterations`（默认 3）后干净终止并推送 `run_failed`，不会陷入死循环，且 `trials_count` 准确递增。
- [ ] **场景 3（Token 成本与输入校验）**：每次运行落盘非零 `token_usage` 与 `estimated_cost_usd`；传入非法 `max_iterations > 3` 或空 `prompt` 返回 `422 VALIDATION_ERROR`。
