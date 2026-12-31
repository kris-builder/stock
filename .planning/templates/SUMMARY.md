# <NN>-SUMMARY — <切片交付总结>

- **关联子票**：`tickets/<NN>-<slug>.md`
- **分支 / 提交**：`<branch> / <commit-sha>`
- **交付状态**：`dev-complete`（或 `blocked`）

## 1. 变更文件清单

- `<path/to/file>`：<简述改动>

## 2. 确定性门禁与定向测试证据

> 高输出命令重定向至 `logs/`，此处仅记录命令、退出码、通过计数与日志路径。

| 检查项 | 执行命令 | 退出码 | 结果摘要 | 日志路径 |
| --- | --- | --- | --- | --- |
| Lint / Typecheck | `<cmd > logs/lint.log 2>&1>` | `0` | `<pass>` | `logs/lint.log` |
| 定向单测 | `<cmd > logs/unit.log 2>&1>` | `0` | `<passed/total>` | `logs/unit.log` |

- **未验证项 / 阻塞**：<无 / 说明原因>

## 3. 偏差与文档同步（Deviations & Promotion）

- **偏离原切片的改动**：<无 / 说明原因与文件位置>
- **`.planning/STATE.md` / `docs/` 同步情况**：<无需变更 / 已同步并跑通 `sync-doc-toc --check`>
