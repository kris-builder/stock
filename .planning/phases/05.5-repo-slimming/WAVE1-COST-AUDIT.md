# Wave 0 + Wave 1 成本与审查信噪比复盘（Cost & Signal Audit）

- **复盘波次**：Phase 5.5 Wave 0（文档校准）+ Wave 1A（清死代码）+ Wave 1B（0 Redis）
- **日期**：2026-12-31

## 1. 执行与模型档位概览

| 切片 / 角色 | 用户拍板模型与强度 | 耗时 | 结果 |
| --- | --- | --- | --- |
| Wave 1A Developer | Codex `gpt-6.3-astra` (`high`) | 6m38s + 55s 收尾 | 净删 11,038 行，主动保住 `pypdf` 回退依赖 |
| Wave 1A Reviewer | Antigravity `gemini-helium` (`high`) | 1m44s | 零代码 P0，捉出 1 处真实 `STATE.md` 同步项 + 1 处 P1 判空 |
| Wave 1B Developer | Codex `gpt-6.3-astra` (`high`) | 7m06s | 36 文件彻底 0 Redis，9/9 新运行时单测 + 零残留 |
| Wave 1B Reviewer | Antigravity `gemini-helium` (`high`) | 1m18s | 首轮直接 `APPROVED`（零 P0），捉出 1 处跨层 `local_cache` 标签 P1 + 1 处亚毫秒时间戳 P1 |

## 2. Review 信噪比与浪费归因

- **Review 信噪比**：有效发现 **3/3（100% 有效，0 条风格/格式噪音）**——裁剪 Diff（10,700+ 行压到 1,665 行）+ 降噪三铁律显著缩短审查时间至 1.5 分钟级，且每条意见都直指真实问题（`STATE.md` 漏记 `pypdf`、前端 `local_cache` 标签回落、`charts.tsx` 判空）。
- **本轮唯一可优化摩擦**：Wave 1A 子票负边界写了“严禁删改任何 SQL 迁移文件”，与允许清单“删 `backend/migrations/`”字面冲突，多花了 55 秒二次确认；以后写负边界必须精确到目录（如 `backend/copilot/migrations/`）。

## 3. 下一波次（Wave 2）调优动作

- [ ] 写单时负边界路径精确到子目录，避免字面冲突；
- [ ] 对纯机械重构切片可按需请用户评估降档思考强度进一步省 Token；
- [ ] 本波次推送 PR 走 GitHub Actions CI 在真实 `PostgreSQL 16`（零 Redis）上跑绿全量后端测试。
