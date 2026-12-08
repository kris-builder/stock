# <NN>-SUMMARY — <切片交付总结>

- **关联子票**：`tickets/<NN>-<slug>.md`
- **Source Branch / Source Commit**：`<branch> / <commit-sha>`
- **交付状态**：`dev-complete`（或 `blocked`）

## 1. 变更文件清单

- `<path/to/file1>`：<变更说明>
- `<path/to/file2>`：<变更说明>

## 2. 验证与测试证据

> 高输出命令已重定向至 `logs/`，此处仅记录命令、退出码、关键计数与日志路径。

| 验证项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| 单元测试 | `<cmd > logs/unit.log 2>&1>` | `0` | `<passed/total>` | `logs/unit.log` |
| 集成/E2E | `<cmd > logs/e2e.log 2>&1>` | `0` | `<passed/total>` | `logs/e2e.log` |

- **未验证项 / 阻塞**：<无 / 明确列出尚未验证的场景与原因>

## 3. 偏差登记与知识晋升（Deviations & Promotion）

- **偏离原 Spec / Ticket 的改动**：<无则显式填“无”；有则写明变更点、原因与源码位置>
- **需晋升至 `.planning/STATE.md` 或 `docs/` 的长期规则**：<无则显式填“无”；常规避坑优先写 `.planning/STATE.md`，跨阶段契约/表结构/接口变更同步 `docs/` 并运行 `node scripts/sync-doc-toc.mjs`>
