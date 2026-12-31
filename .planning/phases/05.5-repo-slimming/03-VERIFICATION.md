# 03-tool-registry-and-timeouts — 独立只读审查结论（Wave 2A）

- **结论**：`APPROVED`（一次通过，0 项 P0 阻塞）
- **开发角色**：`codex/gpt-6.3-astra (high)`
- **独立只读审查角色**：`antigravity/gemini-helium (high)`
- **前置确定性门禁**：`ruff=0`、`py_compile=0`、定向单测 74 通过（含补跑 `test_forgery` 6 通过）、`sync-doc-toc=0`、零 FastMCP/假评测残留、负边界零越界。

## 审查摘要

- **P0（阻塞）**：无。
  - 23 个工具的 Pydantic 严格校验（`extra="forbid"`、`strict=True`、NUL 递归拒绝、`bool` 禁冒充 `int`、日期倒挂与互斥参数校验）与 OpenAI schema 导出完整等价。
  - `turn_deadline` 独立持有 `copy_context()` 并在生成器 `next`/`close` 隔离恢复，`agent.py` 在父线程捕获 `expires_at` 并传入线程池 `_run_one` 正确 `set`/`reset`，无跨请求泄漏。
  - `ToolCallGuardrail` 与新增测试均走真实逻辑，无弱化断言。
- **P1（非阻塞，留作后续优化参考）**：
  - `research_tools` 6 个工具在 Wave 3 收拢为 3 工具时一并统一 `None` 默认整数语义。
  - `GoalCreate` schema 中 `schedule_type`/`timezone` 默认值提示留待 Wave 4 精简目标模块时一并收敛。
  - 票据 05D 筛选式已按真实用例修正为 `-k "test_forgery"` 复核通过。
