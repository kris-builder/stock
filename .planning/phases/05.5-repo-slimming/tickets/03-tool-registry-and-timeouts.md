# 03-tool-registry-and-timeouts — 轻量 Pydantic 工具注册表、统一 3 档超时与删假评测（Wave 2A）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`
- **关联文档**：`docs/ARCHITECTURE.md`、`docs/ENGINEERING.md`、`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`ready-for-agent`
- **Blocked by**：无（Wave 1 已合入 `main`）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`
- `backend/copilot/mcp_server.py`、`backend/copilot/guardrails.py`、`backend/copilot/deadline.py`、`backend/copilot/research_tools.py`
- `backend/copilot/agent.py`（仅读 L45–L100 与 L800–L920）
- `backend/copilot/pdf_worker.py`、`backend/copilot/breakdown.py`、`pyproject.toml`
- `backend/tests/test_copilot_p4_wave3.py`（仅读 FastMCP 相关段）、`backend/tests/test_copilot_p5_ticket05b.py`（仅读 `test_eval`）、`backend/tests/test_copilot_p5_ticket05d.py`（仅读 `_validate_tool_args` 段）

## 修改范围与负边界

- **分支**：`refactor/w2a-tools-timeouts`
- **允许修改/新增/删除的文件**：
  - 新增 `backend/copilot/tool_registry.py`、`backend/tests/test_copilot_tool_registry.py`
  - 修改 `backend/copilot/mcp_server.py`、`backend/copilot/guardrails.py`、`backend/copilot/deadline.py`、`backend/copilot/research_tools.py`、`backend/copilot/agent.py`（仅限引用 `TOOL_LABELS` 与绑定轮次超时，禁止改动图结构）、`backend/copilot/pdf_worker.py`、`backend/copilot/breakdown.py`
  - 删除 `backend/copilot/research_eval.py`、`backend/copilot/evals/golden_05b.json`（空目录 `evals/` 一并移除）
  - 修改 `pyproject.toml`（移除 `mcp>=1.0,<2` 与 `package-data` 中 `"evals/*.json"`）
  - 修改 `backend/tests/test_copilot_p4_wave3.py`、`backend/tests/test_copilot_p5_ticket05b.py`（仅移除 `test_eval` 与替换 FastMCP 断言）
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`、`backend/copilot/migrations/*.sql`、`backend/copilot/embeddings.py`、`backend/copilot/reranker.py`、`backend/copilot/announcement_chunks.py`、`backend/copilot/disclosures.py`、`backend/copilot/public_web.py`、`backend/copilot/announcements.py`、`backend/copilot/research_sources.py`、`backend/copilot/research.py`、`backend/copilot/financials.py`
  - 严禁重构 `agent.py` 的 LangGraph 拓扑或流式逻辑（留待 Wave 3）
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **新增统一轻量 Pydantic 工具注册表 `backend/copilot/tool_registry.py`（单一真相源）**：
   - 使用 Pydantic `BaseModel`（`extra="forbid"`）定义当前全部工具的入参契约、描述与中文进度标签 `label`（收拢原分散在 `mcp_server.py`、`guardrails.py` 与 `agent.py:TOOL_LABELS` 的三份重复定义）。
   - 保持全部现有工具的校验语义 100% 兼容（含 `canonical_symbol` 归一化、ISO `YYYY-MM-DD` 日期及 `start_date <= end_date`、NUL 字节拒绝、`read_cached_output` 互斥 `artifact_id`/`entry_id`、`search_chat_history` 至少传查询或日期、`memory_*` / `goal_*` / `task_dispatch` / `research_tools` 严格校验、`bool` 不可当作 `int`）。
   - 提供 `TOOL_REGISTRY`、`TOOL_LABELS`、`READ_ONLY_TOOLS`、`MEMORY_WRITE_TOOLS`、`MEMORY_TOOLS`、`WRITE_TOOLS`、`PERSONAL_TOOLS`、`HISTORY_TOOLS`、`ALLOWED_TOOLS`。
   - 提供 `validate_tool_args(tool_name: str, args: Any) -> dict[str, Any]`（校验失败统一抛 `ValueError` 或 `TypeError`）和 `export_openai_tool_schemas() -> list[dict[str, Any]]`（直接从 Pydantic 模型导出 OpenAI function-calling schema，零 `FastMCP` 依赖）。
2. **移除进程内 `FastMCP` 包装壳与瘦身 `guardrails.py`**：
   - `mcp_server.py`：移除 `from mcp.server.fastmcp import FastMCP`、`create_mcp_server` 与 `export_openai_tool_schemas(mcp)`；保留 `ToolExecutionContext`、`ToolExecutionResult`、`CopilotToolbox` 对外接口与导入路径不变，`CopilotToolbox.openai_tool_schemas()` 直接委托 `tool_registry.export_openai_tool_schemas()`。
   - `research_tools.py`：移除仅服务于 `FastMCP` 的 `register(mcp, toolbox, context)`（其余研究工具校验与回执函数暂保留至 Wave 3）。
   - `guardrails.py`：删除 ~200 行重复手写的 `_validate_*` 校验代码，`_validate_tool_args` 直接委托 `tool_registry.validate_tool_args` 并保留重导出；保留 `recovery_error`、`parse_tool_arguments`、`TurnToolBudget`、`truncate_middle_utf8`、`GuardrailDecision`、`ToolCallGuardrail`（单轮工具上限 + 同参数指纹循环预警/硬熔断 + 可选 `policy_hook`）。
   - `agent.py`：改为从 `tool_registry` 导入 `TOOL_LABELS`（删除硬编码重复字典）。
   - `pyproject.toml`：移除 `mcp>=1.0,<2`。
3. **集中配置 3 档超时到 `backend/copilot/deadline.py`**：
   - 提供环境变量可配的 3 档默认超时函数 `timeout_for(tier: Literal["turn", "external", "pdf"]) -> float`：
     - `"turn"`：`COPILOT_TIMEOUT_TURN_SECONDS`（默认 `180.0`）
     - `"external"`：`COPILOT_TIMEOUT_EXTERNAL_SECONDS`（默认 `15.0`）
     - `"pdf"`：`COPILOT_TIMEOUT_PDF_SECONDS`（默认 `60.0`）
   - 提供上下文管理器 `deadline_scope(seconds: float)`，安全设置并恢复 `deadline_monotonic`（若已有更紧的父 deadline，取 `min` 不放宽预算）。
   - 接入 `pdf_worker.py`（`remaining(timeout_for("pdf"))`）、`breakdown.py`（`timeout_for("external")`）与 `agent.py` 主聊执行轮次（`deadline_scope(timeout_for("turn"))`）。保持 `remaining(cap)` 与 `post_json(...)` 向后兼容。
4. **删除假评测集与清理关联测试**：
   - 删除 `backend/copilot/research_eval.py` 与 `backend/copilot/evals/golden_05b.json`；清理 `pyproject.toml` 的 `"evals/*.json"`。
   - 更新 `backend/tests/test_copilot_p4_wave3.py`（改验证 `CopilotToolbox.openai_tool_schemas()` 与 `tool_registry` 单一真相源一致，移除 `create_mcp_server` 依赖）与 `backend/tests/test_copilot_p5_ticket05b.py`（移除 `test_eval`）。
   - 新增 `backend/tests/test_copilot_tool_registry.py`，覆盖：全部工具 schema 导出、Pydantic 边界校验（非法代码/日期倒挂/布尔充整型/互斥参数/未知字段）、`ToolCallGuardrail` 次数上限与循环熔断、`deadline_scope` 嵌套收紧与 3 档环境变量覆盖。
5. **交付总结**：写入 `.planning/phases/05.5-repo-slimming/03-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零 FastMCP / 假评测残留核查：`rg -i "FastMCP|create_mcp_server|research_eval|golden_05b" backend/ pyproject.toml`（零匹配）
2. 语法与 Lint：
   - `python -m py_compile backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/copilot/guardrails.py backend/copilot/deadline.py backend/copilot/research_tools.py backend/copilot/agent.py backend/copilot/pdf_worker.py backend/copilot/breakdown.py backend/tests/test_copilot_tool_registry.py backend/tests/test_copilot_p4_wave3.py backend/tests/test_copilot_p5_ticket05b.py`
   - `ruff check backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/copilot/guardrails.py backend/copilot/deadline.py backend/copilot/research_tools.py backend/copilot/agent.py backend/copilot/pdf_worker.py backend/copilot/breakdown.py backend/tests/test_copilot_tool_registry.py`
3. 秒级定向测试（严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_tool_registry.py > logs/w2a-tool-registry.log 2>&1`
   - `python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py -k "test_deadline or test_original or test_table" > logs/w2a-deadline.log 2>&1`
   - `python -m pytest -q backend/tests/test_copilot_p5_ticket05d.py -k "forged or validate" > logs/w2a-validate.log 2>&1`
4. TOML 与文档门禁：
   - 验证 `pyproject.toml` 解析正常；`node scripts/sync-doc-toc.mjs --check > logs/w2a-docs.log 2>&1`

## Acceptance criteria

- [ ] 全仓零 `FastMCP` / `mcp` 依赖，所有工具定义、中文标签、OpenAI JSON Schema 与入参校验收敛为 `tool_registry.py` 单一真相源。
- [ ] `guardrails.py` 移除全部重复手写校验并保持循环熔断、调用上限与 UTF-8 截断完全通过。
- [ ] `deadline.py` 提供环境变量可配的 3 档超时与 `deadline_scope`；`research_eval.py` 与 `golden_05b.json` 已彻底删除。
