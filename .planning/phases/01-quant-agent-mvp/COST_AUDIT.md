# AgentOps 全链路成本归因审计（Cost Audit — Phase 01 MVP）

- **审计批次 / 阶段**：`Phase 01 — 01-quant-agent-mvp`（Waves 1–4，6 张垂直切片）
- **审计周期**：`2026-12-08 ~ 2026-12-09`

## 1. 全链路消耗概览

| 角色 / 批次 | 模型档位 | 派发轮次 | 返修轮次 | 备注 |
| --- | --- | --- | --- | --- |
| Orchestrator（协调者） | Gemini 4 Neon (High/Medium) | 全程调度 | — | 执行规划、DAG 压缩、契约锁定、集成联调与 3 次阶段 PR |
| Developer（Wave 1–4 6 票） | `codex / gpt-6.2-sol` (`medium`) | 6 线程（1 线程/票） | 0（全部首轮开发合入） | 独立 Worktree 隔离开发，定向日志全写入 `logs/` |
| Reviewer（Wave 1–4 6 票） | `antigravity / gemini-4-hydrogen` (`medium`) | 6 审查线程 + 1 集成复核 | 0 | 严格只读审查 + 跨切片 DTO 逐字段核对，5 票 `APPROVED`、1 票 `PASS WITH MERGE CHECKLIST` |

- **静态文档缓存命中评估**：开发阶段未频繁改动 `docs/`；仅在流程固化与 Phase 2 轮子决策时同步更新 `docs/ORCHESTRATOR.md`、`docs/ARCHITECTURE.md`、`docs/specs/0002-quant-agent-mvp.md` 并执行 `sync-doc-toc.mjs`，核心业务规范缓存命中稳定。

## 2. 三类典型浪费标注

1. **上下文膨胀浪费（Context Bloat）**：
   - **否**。全部高输出命令（`pytest`、`pip install`、`npm ci`/`typecheck`/`vitest`/`build`）均重定向至 `logs/`，主会话仅切片检索报错前后文或末尾统计计数；多轮派工均采用指针投喂。
2. **重复探索与记忆丢失浪费（Re-discovery / Amnesia）**：
   - **局部发生 1 次（已消除）**：Wave 3 并行派发 `03` 与 `05` 时，`03` 扩展了 `StrategyStore.start_trial` 签名，而 `05` 基于 Wave 2 基线沿用旧签名，导致合入后集中测试暴露 5 个失败用例。协调者在集成阶段一次对齐修复并由原 `05` 审查线程复核通过。
3. **返工与模型错配浪费（Rework & Tier Mismatch）**：
   - **极低（去重阻塞返修 0 轮）**：6 张垂直切片经异构审查均零阻塞返修；通过锁死 `API_CONTRACT.md` 将原本 5 轮串行压缩为 4 个 Wave（2 轮双路并发），前后端零返工直接逐字段对齐。

## 3. Phase 2 降本与提质调优动作

- [x] 先锁死跨切片统一契约（`API_CONTRACT.md`）再并发派发，已被证明可消除前后端对齐返工，Phase 2 继续沿用。
- [ ] 当两张后端切片并行且共享同一个 `Store` 类（如 `StrategyStore`）时，需在派工前把共享方法的最终签名一并冻结在 `API_CONTRACT.md` 或独立 `INTERFACE_CONTRACT` 中，避免合入后签名漂移。
- [ ] 对边界极其锁死的简单适配/前端组件单票，按 `docs/ORCHESTRATOR.md` 主动试行 `reasoningEffort=low` 进一步压缩耗时与开销。
