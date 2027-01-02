# Wave 3 成本、效率与审查信噪比审计（Cost Audit）

- **波次**：Phase 5.5 Wave 3（`06-main-chat-async-langgraph-and-3-tools` / `07-deep-research-3node-llm-loop` / `08-simple-budget-and-inprocess-tasks`）
- **开发模型**：`codex/gpt-6.3-astra`（`reasoningEffort=high`，3A→3B 热复用同一线程，3C 达百步阈值后新开干净线程防漂移）
- **独立审查模型**：`antigravity/gemini-helium`（`thought_level=high`，严格只读、与开发完全隔离，3A→3B→3C 同波次热复用同一审查线程）

## 耗时与双轨热复用效率

| 切片 | 开发耗时 | 开发线程策略 | 独立审查耗时 | 审查线程策略 | 结论 |
| --- | --- | --- | --- | --- | --- |
| **Wave 3A（Ticket 06）** | `13m26s` | 新开线程（48 步） | `2m55s` | 新开独立只读线程 | `APPROVED`（0 P0 / 3 P1） |
| **Wave 3B（Ticket 07）** | `12m15s` | 热复用 3A 线程（累计 101 步） | `1m08s` | 热复用 3A 审查线程（提速 **61%**） | `APPROVED`（0 P0 / 3 P1） |
| **Wave 3C（Ticket 08）** | `12m50s` | 达百步阈值新开干净线程（51 步） | `1m07s` | 热复用审查线程（提速 **62%**） | `APPROVED`（0 P0 / 3 P1） |

## 独立审查信噪比（Review SNR）

- **总有效阻塞（P0）**：`0`（所有前置确定性门禁在派审前 100% 全绿，杜绝浪费贵模型 Token 查语法/导入/格式错误）。
- **误报 / 风格挑刺**：`0`（严格执行降噪三铁律，零代码风格或命名偏好噪音）。
- **高价值非阻塞建议（P1）**：共 `9` 条，其中 `2` 条高价值项已在同波次 Wave 3C 顺手收口：
  1. Wave 3A P1 #1：`AsyncOpenAI` 流式读取超时由 `15s` 放宽为 `max(45s, external)` 并透传整轮 `TimeoutError`（避免慢首字云模型误超时）；
  2. Wave 3B P1 #2：移除注入自定义 `research_llm` 时多余的 `OpenAICompatibleProvider.rates(None)` 调用；
  3. 同步捕获并由 Orchestrator 修复既有 `test_copilot_p5_ticket06.py:96` 硬编码日期 `2027-01-01` 时钟炸弹。
- **规则清理结论**：本波次无触发噪音或误报的文档约束，同波次「开发达百步切新线程 + 审查跨 3 切片热复用」组合实测质量零妥协且审查耗时稳定压缩至 ~1 分钟。
