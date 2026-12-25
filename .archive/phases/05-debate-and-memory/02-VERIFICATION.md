# Ticket 02 集中验收报告（VERIFICATION）

- **票据**：`.planning/phases/05-debate-and-memory/tickets/02-artifact-and-history-retrieval.md`
- **分支**：`feat/05-02-artifact-history-resilience`（基于 `main`）
- **独立只读审查结论**：`antigravity / gemini-4-hydrogen (medium)` 判定 **`PASS WITH MERGE CHECKLIST`**（代码零缺陷；2 项清单——Wave 3 6→9 工具断言更新与 `.planning/STATE.md` 同步——已全部补齐并回归通过）

## 1. 全量自动化测试与门禁结果

所有测试均在本地真实 Docker `PostgreSQL 16 (pgvector)` + 双 `Redis 7`（隔离 DB 15 + 独立 PG schema）环境实跑，0 跳过、0 失败：

| 验证项 | 命令 | 退出码 | 结果 | 日志 |
| --- | --- | ---: | --- | --- |
| Copilot 全套集成回归（Wave 1–3 + 01R + 02） | `python -m pytest backend/tests/test_copilot_p4_wave{1,2,3}.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket02.py -q` | 0 | **80 passed**, 0 skipped（125.18s） | `logs/p5_t02_copilot_pg.log` |
| 其余后端全量回归 | `python -m pytest backend/tests/ --ignore=...copilot... -q` | 0 | **165 passed**, 0 skipped（348.96s） | `logs/p5_t02_other_backend.log` |
| 后端合计 | 全部 `backend/tests/` | 0 | **245 passed**（较 01R 基线 226 净增 +19 项 Ticket 02 测试） | 上述双日志 |
| 文档 TOC / 行数 / 无 BOM UTF-8 / 密钥扫描 | `node scripts/sync-doc-toc.mjs --check` + 行数/编码/密钥校验 | 0 | `AGENTS.md` 40≤60、`STATE.md` 31≤100、UTF-8 无 BOM、0 密钥泄露 | 控制台实测通过 |

## 2. 真实标的 + DeepSeek 端到端冒烟实测

北京时间 2026-12-19，使用真实 PostgreSQL 16、双 Redis 与真实 `deepseek-flash` 执行 `python .scratch/p5_t02_real_smoke.py`（日志 `logs/p5_t02_real_smoke_orchestrator.log`，退出码 `0`）：

- **真实行情与产物落盘**：查询 `515880.SH` 近 5 个交易日，返回截至 `2026-12-18` 的 5 条日线（`redis_cache`，工具耗时 `10 ms`），原始输出 `1,236 B` 触发外置原子落盘；Turn 1 端到端耗时 `2,859 ms`，`prompt_tokens=5,304`（缓存命中 `4,352` / 未命中 `952`），`completion_tokens=619`，`ttft_ms=424`。
- **跨 Epoch 历史检索与绑定 FastMCP 回读**：强制翻页后，模型自主调用 `search_chat_history` 精准找回旧 Epoch 中关于 `515880.SH` 的原始提问；Turn 2 端到端耗时 `1,442 ms`，`prompt_tokens=7,217`（缓存命中 `5,376` / 未命中 `1,841`），`completion_tokens=222`，`ttft_ms=167`。同时验证全部 9 个 FastMCP 工具 Schema 均无 `conversation_id` 入参，且 `read_cached_output(artifact_id=...)` 完整无损还原原始行情 JSON。

## 3. P0/P1 修订边界核验闭环

- **P0-1**：`execute_tools` Phase 3 按原 `tool_call_id` 顺序结算 `TurnToolBudget`，单次 `INSERT` 预分配 RFC 9562 `UUIDv7`（零 `UPDATE/DELETE`），分离 `chat_entry.content` 与 `payload_json["model_content"]`，次轮 `_project()` 绝不复活被预算拒绝的工具全文。
- **P0-2**：`build_artifact_store` 统一装配 `required_providers=("chat_entry",)`；缺 provider 或查询异常 fail-closed 零删除；`_mutation_lock` + `os.utime` + 宽限窗口防写入/GC 竞态，优先清理孤立 `.tmp-*.part` 再清理过期无引用 `.blob`。
- **P0-3**：严格终态白名单（`{"tool_calls", "stop"}` 且流完整）；`length` / `aborted` / `insufficient_system_resource` / 缺失终态 / SSE 断流 / 缺失或重复 `tool_call_id` 均整批零执行并逐条返回 `<=500` 字可恢复错误；连续截断熔断至 `force_wrap_up`；坏 JSON 执行路径零降级、仅在安全投影侧规范为 `"{}"`。
- **P1-4 ~ P1-8**：`search_chat_history` 支持上海日期范围与仅按时间检索、显式区分 `user_utterance` 与 `assistant_view`；持久化 `preview_type` + `preview_version`，失配禁降级返回 `PREVIEW_VERSION_MISMATCH` 同时保留原文分页；轻量 `PREVIEWERS` 字典映射；75% 水位 `mask_cursor` 紧急掩码 + 有界 `[0.5, 2.5]` 真实 `usage` Token 校准（不破坏既有 `usage_json` 键集）。
