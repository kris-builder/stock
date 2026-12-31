# 日常协作与波次推进速查（BOOTSTRAP）

本仓库已进入稳定迭代与瘦身期，日常新开会话按以下 3 步衔接，不再使用空白模板冷启动流程：

1. **冷启动对齐**：先读 `AGENTS.md` + `.planning/STATE.md`，明确当前波次目标（总蓝图见 `.planning/backlog/repo-wide-slimming-blueprint.md`）。
2. **拍板再派工**：动代码前先交 4 行签字卡，并由用户拍板本次开发/审查的具体模型与思考强度；开发完成先过秒级确定性门禁（lint / typecheck / 定向单测），再以裁剪 Diff + 降噪三铁律派独立异构 Reviewer。
3. **收官与复盘**：审查 `APPROVED` + 最小真实数据冒烟 + CI 全绿 + 人类批准后合入 `main`，同步刷新 `.planning/STATE.md` / `docs/`（跑 `node scripts/sync-doc-toc.mjs --check`），并按 `.planning/templates/cost-audit.md` 记录消耗与 Review 信噪比。
