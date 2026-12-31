# <NN>-<slug> — <切片标题>

- **所属波次**：`.planning/phases/<phase>/`
- **关联文档**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`ready-for-agent`（`ready-for-agent` | `in-progress` | `dev-complete` | `verified` | `merged` | `blocked`）
- **Blocked by**：`None`

## 必读指针（按需切片，禁止全仓乱翻）

- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L<start>–L<end>`）、`docs/DATABASE.md`（`L<start>–L<end>`）
- **工程规范**：`docs/ENGINEERING.md`（先看顶部目录按需切片）

## 修改范围与负边界

- **工作树 / 分支**：`<branch>`
- **允许修改的文件/目录**：`<精确列出>`
- **严禁触碰（负边界）**：`<明确禁止顺手改动的无关模块、迁移或全量测试>`

## What to build

<用简洁条款说明本切片的端到端交付目标、接口契约与关键边界。>

## 确定性前置验证命令（秒级，全绿后才准交付审查）

- `<定向 lint / typecheck / 定向 pytest 命令 > logs/<slug>.log 2>&1>`
- 严禁在开发线程运行全量测试套件。

## Acceptance criteria

- [ ] **正常路径**：<输入、预期结果与真实持久化状态>
- [ ] **关键边界**：<并发/失败回退/参数边界>
