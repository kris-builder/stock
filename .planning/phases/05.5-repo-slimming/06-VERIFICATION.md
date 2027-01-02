# 06-VERIFICATION — Wave 3A 独立只读审查结论

- **审查结论**：`APPROVED`（0 项 P0 阻塞，3 项非阻塞 P1）
- **审查模型**：`antigravity/gemini-helium`（`thought_level=high`，独立隔离、严格只读）
- **审查对象**：分支 `refactor/w3-dev`（Ticket 06：`06-main-chat-async-langgraph-and-3-tools.md`）

## 核心门禁核验

- **静态双节点图与隔离**：`CopilotAgent.__init__` 静态编译 1 次 `agent ↔ tools`，节点仅 `{"__start__", "agent", "tools", "__end__"}`，彻底消除 `synthesize`、`nonlocal` 闭包与正则意图/问候特判；每轮通过全新 `_TurnRuntime` 经 `config["configurable"]["runtime"]` 注入，无跨轮可变态泄漏。
- **并发、`ContextVar` 与取消清理**：`_TurnRuntime.run_sync` 跨 `asyncio.to_thread` 绑定并 `reset` `deadline_monotonic`；`achat_stream` 使用官方 `AsyncOpenAI` + `aclosing` 收尾，`api.py` 断连以单次取消转发 + `anyio.CancelScope(shield=True)` 确保租约释放；已下发首帧 `delta` 后 `RetryPolicy` 不再重试。
- **流式与落库顺序**：首帧 `token` 实时直出（零 `UNSAFE` 禁词重写与憋段）；只读批次并行按完成推送 `tool_end`、按请求顺序落库；写工具批次强制串行；`assistant_final` 先于 `card`/`done` 提交。
- **契约与负边界**：旧符号零残留；主聊研究工具收敛为 3 个（总工具 21 个）；`public_facts` 支持 `web_search`（最多 10 条 / 400 字）；未触碰 `frontend/`、SQL 迁移、通用 RAG 三文件及 3B/3C 模块（`research_graph.py` 仅删单行 `UNSAFE` 过滤）。
- **前置确定性门禁**：`ruff check` 0 错误；75 项定向单测 `1.96s` 全绿；`sync-doc-toc --check` 通过。

## 非阻塞 P1 观察（后续切片顺带优化）

1. `AsyncOpenAI` 流式调用采用单标量 `external` 超时（默认 15s），对慢首字/长推理云模型偏紧，后续在 Wave 3C 或联调时可放宽 read 超时并区分 `TimeoutError("source deadline")` 与模型不可用。
2. `achat_stream` 退出与 `control.bind(None)` 之间存在极窄跨线程取消竞态，后续可加局部完成标志收口。
3. 范围外旧断言 `test_copilot_p5_ticket01r.py:126` 与 `test_copilot_p5_ticket04.py:334-335` 将在 Wave 3C 收官回归时统一同步。
