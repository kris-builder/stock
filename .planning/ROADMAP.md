# <project-name> — 阶段里程碑与 Dependency Wave 排期

> 本表由主协调者维护，明确各阶段依赖顺序、可并行 Wave 与共享资源所有者。

## 里程碑概览

| 阶段 | 阶段目录 | 业务目标 | 状态 | 前置依赖 |
| --- | --- | --- | --- | --- |
| `Phase 01` | `.planning/phases/01-example-phase/` | `<阶段 1 核心业务目标>` | `planned` | 无 |
| `Phase 02` | `.planning/phases/<02-next-phase>/` | `<阶段 2 核心业务目标>` | `pending` | `Phase 01` |

## Dependency Wave 排期规则

- **串行原则**：存在共享表结构迁移、公共路由/配置文件修改或上下游数据依赖的切片，必须划入不同 Wave 串行合入。
- **并行原则**：仅当两个切片的修改文件、端口、测试库与迁移编号完全正交时，才允许在同一 Wave 并行派发。

### 示例：Phase 01 Wave 划分

| Wave | 切片 | 并行性 | 共享资源/端口所有者 | 状态 |
| --- | --- | --- | --- | --- |
| `Wave 1` | `tickets/01-<slug>.md`（核心模型与基础契约） | 串行基线 | 独占迁移基线与共享配置 | `pending` |
| `Wave 2` | `tickets/02-<slug>.md` / `tickets/03-<slug>.md` | 可并行（隔离工作树/端口） | 各自独立模块目录与测试端口 | `pending` |
