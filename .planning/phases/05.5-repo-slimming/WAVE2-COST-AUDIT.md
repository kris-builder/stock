# Phase 5.5 · Wave 2 成本、缓存与 Review 信噪比复盘

- **波次分支**：`refactor/p5.5-wave2-tools-and-storage`
- **切片序列**：Wave 2A（`03-tool-registry-and-timeouts`）→ Wave 2B（`04-three-layer-storage-and-financials-fix`）→ Wave 2C（`05-ai-web-search-adapter`）
- **开发模型 / 审查模型**：用户拍板 `codex/gpt-6.3-astra (high)` 开发、`antigravity/gemini-helium (high)` 独立只读审查

## 执行效率与热复用实测

| 切片 | 开发方式与耗时 | 独立审查耗时与结果 | 裁剪 Diff 行数 | 返修轮次 |
| --- | --- | --- | --- | --- |
| **Wave 2A** | 新线程冷启动 · `9m50s` | `1m34s` · `APPROVED`（0 P0 / 4 P1） | `1,439` 行（剔除 1,457 行已删假评测 JSON） | `0` |
| **Wave 2B** | 新线程冷启动 · `11m17s` | `1m43s` · `APPROVED`（0 P0 / 3 P1） | `903` 行 | `0` |
| **Wave 2C** | **热复用 Wave 2B 线程** · `6m23s`（省约 43% 耗时与冷启动读档） | `1m57s` · `APPROVED`（0 P0 / 4 P1） | `1,091` 行 | `0` |

## Review 信噪比统计

- **总阻塞（P0）**：`0` 项（3 切片全部一次过审）
- **有效非阻塞建议（P1）采纳**：Wave 2B 审查指出的 `research_sources.py` `TimeoutError` 被 `OSError` 吞掉的隐患已在热复用 Wave 2C 中顺手 3 行修掉并获复核通过；其余非阻塞 P1 均为真实边界提示，零风格/格式挑刺噪音。
- **确定性前置门禁拦错价值**：`ruff` / `py_compile` / 240+ 定向用例 / `sync-doc-toc --check` 全部在唤起 Reviewer 前绿通，审查耗时稳定压在 `<= 2` 分钟。
- **新增沉淀纪律**：已在 `docs/ORCHESTRATOR.md` 固化「同 Wave 内开发与独立只读审查各自热复用（上限 2–3 相邻切片、双轨严格隔离、跨 Wave 必重开）」，Wave 3 起全面生效。
