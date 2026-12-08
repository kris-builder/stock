# <NN>-VERIFICATION — 独立审查与复审记录

> 本文件统一由独立 Reviewer 以**无 BOM UTF-8** 写入。禁止通过命令行管道传递大段中文审查意见。

- **审查对象**：`tickets/<NN>-<slug>.md` / `<NN>-SUMMARY.md`
- **受审基线与提交**：`<base-sha>..<head-sha>`
- **审查者角色 / 模型档位**：`<Reviewer (异构模型档位)>`

## 1. 文档与热记忆同步门禁核查

- [ ] 已对照 `git diff` 核查 `.planning/STATE.md` 与 `docs/`：代码行为或长期约束变更均已同步更新。
- [ ] 已确认 `node scripts/sync-doc-toc.mjs --check` 与 `.planning/STATE.md <= 100` 行检查通过。

## 2. 独立审查发现（首轮）

> 格式：`[严重度] file:line | 依据（Spec/契约）与修复要求`。未发现问题则明确写“无有效发现”。

- `<Critical / High / Medium / Low> | <file:line> | <问题描述、依据与最小修复要求>`

## 3. 集中返修与定向复审结论

- **返修基线**：`<fix-commit-sha>`
- **复审范围**：<仅复核受影响 Diff 与回归测试证据>
- **最终结论**：`APPROVED` / `CHANGES_REQUESTED`
- **向主协调者返回的简明结论（<= 3 行）**：<1-3 行摘要>
