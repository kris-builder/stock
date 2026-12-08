---
name: to-spec
description: 将当前对话上下文与代码库现状直接综合为静态模块规格说明书，确认测试接缝后落盘至 docs/specs/。
---

# to-spec — 静态模块规格生成规范

将当前会话已经讨论清楚的需求、边界与技术约束直接综合为静态规格文档（Spec），不做重复访谈，输出至 `docs/specs/<NNNN>-<feature-slug>.md`。

## 1. 上下文综合与术语对齐

- **不重复访谈**：直接基于当前对话结论、`.planning/PROJECT.md`、`.planning/REQUIREMENTS.md` 与 `.planning/STATE.md` 综合输出。若仅存在局部未决歧义，最多补充 1–2 个关键问题，不重走需求访谈。
- **术语与 ADR 一致性**：统一使用项目已有领域术语，严格遵守 `.planning/STATE.md` 中的长期硬约束以及 `docs/ARCHITECTURE.md` / `docs/DATABASE.md` 已落地的架构决策（ADR）。

## 2. 先定测试接缝（Testing Seams）

在落盘 Spec 之前，先向用户勾勒并确认**测试接缝**——即外部行为测试切入系统的边界（如 HTTP API 入口、CLI 命令、消息队列消费者或模块公共接口）：

1. **优先复用已有接缝**：已有成熟测试入口时直接复用，不另起炉灶。
2. **尽量选最高层接缝**：优先从最贴近真实调用方的边界验证端到端行为，而非在内部私有函数上打补丁。
3. **接缝越少越好（理想为 1 个）**：用最少的接缝覆盖全部核心场景，避免测试碎片化。

> **落盘前确认**：向用户简明列出拟定的测试接缝及理由，确认符合预期后再写入 `docs/specs/`。

## 3. Spec 标准输出结构

生成的 `docs/specs/<NNNN>-<feature-slug>.md` 必须包含以下章节：

1. **问题陈述（Problem Statement）**：当前痛点、业务背景与目标用户。
2. **解决方案（Solution）**：核心设计思路与端到端业务流概述。
3. **用户故事列表（User Stories）**：使用 `As a <角色>, I want <目标>, so that <价值>` 列出所有核心与边界场景。
4. **实现决策（Implementation Decisions）**：受影响模块职责、对外接口契约（请求/响应/错误码）、Schema 约束与关键状态流转。
5. **测试决策（Testing Decisions）**：
   - 仅测试外部可观测行为，不绑定内部实现细节；
   - 明确本次测试接缝、覆盖范围（正常路径、权限/防枚举、幂等/并发边界）及可复用的测试先例。
6. **范围之外（Out of Scope）**：明确本规格不涵盖的能力（延后项归入 `.planning/backlog/`）。
7. **补充说明（Further Notes）**：兼容性、迁移注意或待观察风险（无则省略）。

## 4. 防过期红线（Anti-Staleness Rule）

- **严禁在 Spec 中写入易过期的具体源码文件路径或大段实现代码**（例如 `src/foo/bar.ts:42` 或整段函数体），以免代码重构后规格立即失效。
- **唯一例外**：仅当原型代码比散文更精确地编码了复杂状态机、Schema 或类型契约时，才允许内联**裁剪后的关键决策片段**，并显式注明“摘自原型决策”。

## 5. 原生 GSD 落盘规则

- **固定落盘路径**：`docs/specs/<NNNN>-<feature-slug>.md`（序号按现有 `docs/specs/` 顺延，如 `0002-user-auth.md`）。
- **静态真相源纪律**：`docs/specs/` 只存静态业务规则与验收标准，**严禁在末尾追加开发流水账、Commit SHA、审查意见或成本统计**（此类内容统一写入 `.planning/phases/`）。
- **目录索引同步**：若本次同步更新了 `docs/ARCHITECTURE.md`、`docs/DATABASE.md` 或 `docs/ENGINEERING.md`，落盘后必须立即运行 `node scripts/sync-doc-toc.mjs` 同步顶部行号索引。
