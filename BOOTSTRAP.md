# 0→1 冷启动手册（BOOTSTRAP）

本手册固化了新项目从零启动的 **3 个标准阶段**。将以下提示词直接复制给主协调者（Orchestrator）Agent，即可按 GSD 规范完成架构冻结、Wave 排期、切片开发与知识晋升。

---

## Step 1：需求与架构冻结

> 适用时机：刚从模板创建 `<project-name>`，需要把模糊想法转化为静态真相源。

```text
请先阅读 `AGENTS.md` 和 `.planning/STATE.md`。
我们正在启动新项目 `<project-name>`，核心目标是：<一句话描述业务目标与技术栈>。

请引导我完成 Step 1（需求与架构冻结）：
1. 通过不超过 5 个关键澄清问题锁定边界、非目标与核心验收标准。
2. 补全 `.planning/PROJECT.md` 与 `.planning/REQUIREMENTS.md`。
3. 基于确认的方案，更新 `docs/ARCHITECTURE.md`、`docs/DATABASE.md`（如涉及持久化）；细化模块规格时请按 `.agents/skills/to-spec/SKILL.md` 执行（支持 `/to-spec` 或直接按路径读取，先确认测试接缝再落盘至 `docs/specs/0001-<core-module>.md`）。
4. 修改 `docs/` 后必须运行 `node scripts/sync-doc-toc.mjs` 同步顶部行号索引。
5. 将本阶段敲定的全局硬约束（<= 100 行）写入 `.planning/STATE.md`。
在得到我的明确确认前，不要开始写业务代码。
```

---

## Step 2：Dependency Wave 排期与建票

> 适用时机：静态文档已冻结，准备拆分为可并行/串行执行的切片并启动开发。

```text
请先阅读 `AGENTS.md`、`.planning/STATE.md` 与 `.planning/REQUIREMENTS.md`。
请按 `docs/ENGINEERING.md` 的规范完成 Step 2（Dependency Wave 排期与建票）：
1. 拆切片与排 Wave 时请按 `.agents/skills/to-tickets/SKILL.md` 执行（支持 `/to-tickets` 或直接按路径读取）：先以编号列表向我 Quiz 确认粒度与 `Blocked by` 依赖边，再落盘至 `.planning/phases/<NN>-<phase-name>/tickets/` 并同步更新 `.planning/ROADMAP.md` 的 Dependency Wave。
2. 为即将启动的阶段创建 `.planning/phases/<NN>-<phase-name>/` 目录：
   - 编写 `CONTEXT.md`：锁定所有口头拍板的边界、接口约定与拒绝方案。
   - 在 `tickets/` 下按 `<NN>-<slug>.md` 落盘全部垂直切片子票（格式见 `.planning/templates/TICKET.md`）。
3. 遵循“按角色最小上下文投喂协议”向我汇报本轮 Wave 派工方案（仅包含业务目标、并行范围与需要我拍板的选项）。
```

---

## Step 3：知识晋升与归档

> 适用时机：切片开发与独立审查均已通过，准备合入主线并收尾。

```text
请先阅读 `AGENTS.md`、`.planning/STATE.md` 与当前阶段目录下的 `SUMMARY.md`、`VERIFICATION.md`。
请执行 Step 3（知识晋升与归档）：
1. 核对 `VERIFICATION.md` 中所有阻塞项已闭环，且测试证据（命令、退出码、日志摘要）完整。
2. 检查 `SUMMARY.md` 中的「Deviations & Promotion」：
   - 常规避坑经验与隐性约束晋升至 `.planning/STATE.md`（确保总行数严格 <= 100 行）。
   - 仅当涉及跨阶段表结构、公开接口或架构契约变更时，同步更新 `docs/` 并运行 `node scripts/sync-doc-toc.mjs`。
3. **自动阶段复盘（必做）**：对照 `.planning/templates/cost-audit.md` 复盘本阶段任务，明确回答并落盘三件事：
   - 流程是否有摩擦或需要优化的地方（切片粒度、上下文指针、门禁规则）；
   - Token/轮次消耗及模型档位是否超过预期；
   - 交付质量是否达标（返修轮次、有效发现率、测试覆盖是否有缺口），并给出下一阶段的具体优化建议。
4. 运行 `node scripts/sync-doc-toc.mjs --check` 确认所有文档检查通过。
5. 合并后将已完成的阶段目录（含本次复盘记录）归档至 `.archive/phases/`，并清理 `.planning/STATE.md` 中的已完成状态，准备下一阶段或执行会话压缩。
6. 用不超过 15 行的人话向我汇报：完成了什么业务结果、验证结论、剩余风险、阶段复盘与优化建议。
```
