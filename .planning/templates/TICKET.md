# <NN>-<slug> — <切片标题>

- **所属阶段**：`.planning/phases/<NN>-<phase-name>/`
- **关联 Spec**：`docs/specs/<NNNN-spec-name>.md`
- **Status**：`ready-for-agent`（可选：`ready-for-agent` | `in-progress` | `dev-complete` | `verified` | `merged` | `blocked`）
- **Blocked by**：`<NN>-<predecessor-slug>`（无前置依赖则填 `None`）

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/<NNNN-spec-name>.md`（`L<start>–L<end>`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取相关章节）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（`L<start>–L<end>`）、`docs/DATABASE.md`（`L<start>–L<end>`）

## 并行隔离边界

- **工作树 / 分支**：<基线分支 / SHA；工作树路径与分支名 `feat/<NN>-<slug>`>
- **独占 / 共享文件**：<明确本切片允许修改的目录或共享配置/迁移文件所有者>
- **端口 / 测试库隔离**：<并行工作树使用的独立端口、独立测试库或容器项目名>

## What to build

<写明端到端交付目标：谁在什么角色下执行什么操作、预期持久化结果与关键边界（幂等、权限、时区、并发）。>

## Acceptance criteria

- [ ] **场景 1（正常路径）**：<操作者、输入、预期响应与持久化状态>
- [ ] **场景 2（边界/异常）**：<越权访问 / 并发冲突 / 幂等重放 / 边界输入>
