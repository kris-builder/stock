# Ticket 03 集中验收报告（VERIFICATION）

- **票据**：`.planning/phases/05-debate-and-memory/tickets/03-personal-memory-mvp.md`
- **分支**：`feat/05-03-personal-memory-mvp`（基于 `main`）
- **独立只读审查结论**：`antigravity / gemini-helium (medium)` 首轮判定 **`PASS WITH MERGE CHECKLIST`**（零阻塞缺陷）；同步收口两项低风险建议（低风险显式 `core`/`daily` 偏好自动确认与首个用户 HTTP Profile 直生效、`<4` 字短词防过脱敏）后，原 `gemini-helium` 线程定向复核再次判定 **`PASS WITH MERGE CHECKLIST`**。

## 1. 自动化测试与门禁结果

在本地真实 Docker `PostgreSQL 16.16 (pgvector)` + 双 `Redis 7.4.11`（隔离 DB 15 + 独立 PG schema）环境实跑，0 跳过、0 失败：

| 验证项 | 命令 | 退出码 | 结果 | 日志 |
| --- | --- | ---: | --- | --- |
| Copilot 全套集成回归（Wave 1–3 + 01R + 02 + 03） | `python -m pytest backend/tests/test_copilot_p4_wave{1,2,3}.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket02.py backend/tests/test_copilot_p5_ticket03.py -q` | 0 | **91 passed**, 0 skipped（143.18s，较 Ticket 02 基线 80 净增 +11 项） | `logs/p5_t03_copilot_final.log` |
| 文档 TOC / 行数 / 无 BOM UTF-8 / 密钥扫描 | `node scripts/sync-doc-toc.mjs --check` + 行数/编码/密钥校验 | 0 | `AGENTS.md` 40≤60、`STATE.md` 31≤100、UTF-8 无 BOM、0 密钥泄露 | 控制台实测通过 |
| 其余后端历史测试 & 前端检查 | 由 GitHub Actions `ci.yml` 在 PR 上全量自动执行（本票未改动非 `copilot/` 目录） | 待 CI 绿灯 | 合并前强制核验 CI 全绿 | GitHub PR Actions |

## 2. 真实 DeepSeek 跨时间语义冒烟实测

北京时间 2026-12-19，使用真实 PostgreSQL 16.16、双 Redis 7.4.11 与真实 `deepseek-flash` 执行 `python .scratch/p5_t03_real_smoke.py`（日志 `logs/p5_t03_real_smoke_orchestrator.log`，退出码 `0`）：

- **后台异步 Dreaming 区分临时兴趣与长期研究**：`elapsed_ms=2,024`，消费增量至 `last_processed_seq=4`，将 `600519.SH` 季度经营现金流长期跟踪拆为 `('core', 'candidate')`，将 `515880.SH` 临时关注拆为 `('daily', 'candidate')`。
- **确认 Core + 遗忘 Daily + 翻页后真对话验证**：确认 `600519.SH`、遗忘 `515880.SH` 并触发 Epoch 翻页后，真实对话端到端耗时 `1,038 ms`（`ttft_ms=302`、`prompt_tokens=3,220`、缓存命中 `2,688` / 83.5%、`completion_tokens=114`），模型准确复述“你的长期研究对象是 600519.SH 贵州茅台，按季度跟踪，重点跟踪的指标是其经营现金流”，且冻结快照仅含该条确认 Core，已遗忘的 `515880.SH` 完全未出现在交接或回答中。

## 3. P0/P1 边界核验闭环

- **P0-1**：`handoff_draft_json` 记录 `{epoch_seq, source_seq_start, source_seq_end, summary, version, generated_at}`，同段内增量 Dreaming 与旧草稿累积融合并递增 `version`，跨段重置不丢历史记忆提取。
- **P0-2**：`agent.py` 纯读批次并行、含写工具批次按 `tool_call_id` 顺序串行；HTTP 写接口支持 `Idempotency-Key`（`operation_receipt`），`PATCH`/`confirm`/`forget`/`memory_update`/`memory_forget` 均强制 `expected_version` 乐观锁。
- **P0-3**：`status='forgotten'` 软删停用（保留 `forgotten_at` 与 `memory_revision`）；遗忘时失效 `handoff_draft_json`，在 Dreaming、Daily/Core/Profile 生成、`_handoff()`、历史读取及 `"memory"` Artifact 引用保护中全面阻断再污染，并立即净化当前 Epoch 冻结快照（优先于缓存命中）。
- **P0-4**：`redis-lock` 单飞 + 遇未闭合 Turn 止步 + LLM 推理完全置于数据库事务之外 + 短写事务 PG CAS（`last_processed_seq` + `cursor_version`），锁过期滞后任务回滚零覆盖。
- **P1-5 ~ P1-9**：低风险显式白名单（`communication_style`/`format_preference`/`workflow_preference`）自动确认、敏感与推断强制 `candidate`；Epoch 0 空快照冻结 + HTTP 修订通过下轮 `user_message.model_content` 主动送达；Profile 候选服务端 `/merge-preview` + 双版本原子确认；失败指数退避冷却（`force=true` 绕过）；6 类跨时间语义评测全绿。
