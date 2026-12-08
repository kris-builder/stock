---
name: to-tickets
description: 将 Spec 或阶段计划拆分为端到端垂直切片（Tracer Bullets），经用户确认后落盘至当前阶段的 tickets/ 目录并映射 Dependency Wave。
---

# to-tickets — 垂直切片拆票规范

将已冻结的 `docs/specs/<NNNN>-<feature-slug>.md` 或阶段需求拆分为可独立验证、体量适配单个 Fresh Context Window 的垂直切片子票，并同步映射至 `.planning/ROADMAP.md` 的 Dependency Wave。

## 1. 上下文收集与预重构识别

- **按指针读取**：阅读 `AGENTS.md`、`.planning/STATE.md`、目标 Spec，并按需探查受影响模块边界，遵循项目领域术语与已有 ADR。
- **识别预重构（Prefactoring）**：遵循“先让改动变容易，再做容易的改动”。若现有结构阻碍新切片平滑接入，先单独拆出一张前置重构票，再基于新边界推进业务切片。

## 2. 垂直切片（Tracer Bullets）原则

每张常规功能票都必须是一发贯穿全链路的子弹（Tracer Bullet），而非按“先建全部数据库表 → 再写全部接口 → 再写全部前端”的水平分层：

- **端到端可验证**：单票即包含该能力所需的最小数据变更、核心逻辑、接口入口与对应测试，完成后可独立演示或运行验收测试。
- **单会话适配体量**：体量控制在单个 Fresh Developer Thread 内可清晰完成并自检的规模，避免跨多模块膨胀。
- **显式声明依赖边**：在每张票中明确填写 `Blocked by`（无前置依赖则填 `None`），禁止隐式口头依赖。

## 3. 宽重构例外（Expand–Contract）

当任务属于**跨全仓的机械重构或接口替换**（无法拆成独立业务垂直切片）时，不强拆 Tracer Bullet，改按 **Expand–Contract** 三步串行推进：

1. **Expand（扩展新形式）**：新增目标接口/结构并保持旧形式兼容，独立成票。
2. **Migrate（按爆炸半径分批迁移）**：按模块或调用方爆炸半径拆分为多张独立迁移票，逐批切换至新形式。
3. **Contract（收缩删除旧形式）**：确认全仓无旧形式引用后，独立建票移除兼容层与旧代码。

## 4. 落盘前确认（Quiz the user）

**严禁未经确认直接批量生成票据文件。** 在写盘前，必须先以编号列表向用户展示完整拆票草案：

- 每张票展示：**编号与标题**、`Blocked by` 依赖边、**端到端交付行为**（一句话说明完成后可验证什么）；
- 主动询问用户：切片粒度是否过粗/过细、`Blocked by` 顺序是否合理、是否需要合并或继续拆分。
- 获得用户明确确认后，再执行落盘。

## 5. 防过期红线（Anti-Staleness Rule）

- 票据正文**不写易过期的具体源码文件路径或大段实现代码**（仅当原型代码比散文更精确地编码了状态机/Schema/类型契约时，可内联裁剪后的关键决策片段并注明来自原型）。

## 6. 原生 GSD 落盘与 Wave 映射规则

- **落盘路径与编号**：按依赖拓扑顺序从 `01` 编号，单票一文件输出至 `.planning/phases/<NN>-<phase-name>/tickets/<NN>-<slug>.md`。
- **单票必备字段**：
  - `Status`: 初始固定为 `ready-for-agent`
  - `Blocked by`: 前置票编号（如 `01-<slug>` 或 `None`）
  - `必读文档指针`: 仅填 `docs/` 与 `docs/specs/` 的精准章节行号（不写源码路径）
  - `并行隔离边界`: 明确工作树/分支名、独立测试端口、数据库迁移号或共享文件归属
  - `What to build`: 端到端交付目标与边界约束
  - `Acceptance criteria`: 可验证的验收场景清单（含正常路径与权限/幂等/并发边界）
- **同步 Dependency Wave**：将无阻塞票（`Blocked by: None`）划入首批可并行/基线 Wave，有 `Blocked by` 依赖边的切片按拓扑层级映射至 `.planning/ROADMAP.md`。
- **收尾分工边界**：单票开发实测结果与偏差晋升（Deviations & Promotion）统一记录于阶段 `SUMMARY.md`；独立交叉审查发现与复审结论统一以无 BOM UTF-8 写入阶段 `VERIFICATION.md`。
