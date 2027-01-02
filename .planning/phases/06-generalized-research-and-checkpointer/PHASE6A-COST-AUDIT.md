# Phase 6A 成本与审查信噪比复盘（Cost & Signal Audit）

- **复盘波次 / 阶段**：`Phase 6A（6A-1 主聊插话/清 evidence + 6A-2 双图 PG Checkpointer + 6A-3 记忆双时间戳软失效）`
- **日期**：`2027-01-02`

## 1. 消耗与模型档位概览

| 角色 / Thread | 用户拍板模型与强度 | 切片 / 轮次 | 耗时 | 备注 |
| --- | --- | --- | --- | --- |
| Developer 1 (warm) | `codex / gpt-6.3-astra` (`reasoningEffort=medium`) | 6A-1 + 6A-2（同线程热复用，共 84 items） | `5m41s` + `6m17s` | 6A-1 首轮等待签字卡确认消耗 48s，后续显式声明免暂停 |
| Developer 2 (fresh) | `codex / gpt-6.3-astra` (`reasoningEffort=medium`) | 6A-3 记忆双时间戳软失效 | `7m07s` | 切新线程防百步漂移，一次通过并主动补 Chromium 冒烟 |
| Reviewer (warm) | `antigravity / gemini-helium` (`thought_level=high`) | 6A-1 + 6A-2 + 6A-3 全程热复用 | `1m43s` + `56s` + `32s` | 3 轮总计仅 3m11s，全部一次 APPROVED |

## 2. Review 信噪比与浪费归因

- **Review 信噪比**：有效 `P0` 阻塞 **0 条**、非阻塞实锤 `P1` **9 条** / 误报 **0 条**；全量回归额外拦截 1 处真实 `013` 迁移重放幂等缺口（补齐 `IF NOT EXISTS` + `WHERE valid_at IS NULL`）。
- **省额策略验证**：
  - `Astra Medium`（开发）+ `Helium High`（只读审查）异构组合 3 个切片全部一次过审，总开发耗时仅 19 分钟、总审查耗时仅 3 分 11 秒；
  - 在开发首条指令显式注明“用户已批准 4 行签字卡，禁止暂停确认”，彻底消除多余握手轮次。

## 3. 下一波次（Phase 6B）调优动作

- [ ] 新增 SQL 迁移子票显式要求所有 `ALTER TABLE ADD COLUMN` / `CREATE INDEX` 必须带 `IF NOT EXISTS`，通过 `test_upgrade_versions` 幂等重放检验。
- [ ] Phase 6B 保持相同“手裁核心 Diff + 只读异构审查热复用”高信噪比节奏。
