# Phase 5.5 Wave 4 成本与审查信噪比复盘（Cost & Signal Audit）

- **复盘波次 / 阶段**：`Phase 5.5 · Wave 4（4A 记忆/Dreaming v2 + 4B 轻提醒 + 4C 压表至 14 表 + 4D 前端瘦身与拆包）`
- **日期**：`2027-01-02`

## 1. 消耗与模型档位概览

| 角色 / Thread | 用户拍板模型与强度 | 切片 / 轮次 | 耗时 | 备注 |
| --- | --- | --- | --- | --- |
| Developer 1 | `antigravity / gemini-4-neon` (`thought_level=high`) | 4A 开发 + 1 轮返修 | `10m27s` + `2m44s` | 118 items 后按百步红线切新线程 |
| Developer 2 | `antigravity / gemini-4-neon` (`thought_level=high`) | 4B 极简关注与轻提醒 | `11m25s` | 120 items，0 P0 一次过 |
| Developer 3 + 4 | `antigravity / gemini-4-neon` (`thought_level=high`) | 4C 压表（中途撞配额后新线程续跑收尾） | `8m46s` + `14m12s` | 35→14 张核心表，0 丢代码 |
| Developer 5 | `antigravity / gemini-4-neon` (`thought_level=high`) | 4D 前端一键直跑/方案 B/拆包 | `9m25s` | 主业务包 642 KB→36.3 kB |
| Reviewer 1 (warm) | `codex / gpt-6.3-astra` (`reasoningEffort=medium`) | 4A 首审 + 4A 复核 + 4B 首审 | `59s` + `22s` + `41s` | 累计仅 27 items，极度节省 GPT 额度 |
| Reviewer 2 (warm) | `codex / gpt-6.3-astra` (`reasoningEffort=medium`) | 4C 首审 + 4D 首审 | `54s` + `48s` | 旧会话锁后新开热复用，累计 <2m 审完全部前后端 |

## 2. Review 信噪比与浪费归因

- **Review 信噪比**：有效 `P0` 阻塞 **1 条**（4A Dreaming 并发版本覆写）+ 高价值实锤 `P1` **12 条** / 误报或低价值挑刺 **0 条**（采纳率 **100%**，全部 1 P0 + 12 P1 均已修复并验证通过）。
- **省额策略验证**：
  - 每次派审前严格通过确定性门禁（`py_compile`/`ruff`/定向单测/`tsc`/`vitest`/`vite build`）并由协调者手裁核心业务 Diff（剔除大测试与整文件删除噪音），使 `Astra Medium` 5 次审查总耗时仅 **3m44s**，几乎不消耗 GPT 额度；
  - 将 4B 3 条涉及研究入口的 P1 合并进 4C 一次性根治，省去整整 1 轮返修与复核消耗。
- **待改进点**：
  - 后端测试读取环境变量名是 `DATABASE_URL`（而非 `TEST_DATABASE_URL`），开发切片内子票应直接注明 `DATABASE_URL` 确保开发阶段 PG16 集成测试 0 跳过。

## 3. 下一阶段（Phase 6）调优动作

- [ ] 后续子票统一显式写明 `$env:DATABASE_URL="postgresql://copilot:copilot@127.0.0.1:5432/copilot"`，避免 PG 集成用例被 `pytest.skip`。
- [ ] 继续坚持「协调者预裁紧凑 Diff + 只读异构审查热复用」策略，兼顾低配额消耗与 100% 高信噪比。
