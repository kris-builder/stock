# <project-name> — GSD Multi-Agent Engineering Starter

一套**跨语言、跨模型、跨 Runtime 通用**的多 Agent 工程协作脚手架，基于实战验证的工程纪律与 **GSD（Get Shit Done）`.planning/` 状态机**构建，可作为 GitHub Template 仓库直接用于新项目冷启动。

## 设计理念

多 Agent 并行协作最大的成本浪费与质量失控，往往不是模型能力不足，而是**上下文膨胀、口头决策丢失、日志污染对话、同模型自审盲区，以及文档与代码脱节**。本脚手架通过纯协议层约束（无绑定特定调度器或重型监控脚本）解决以下核心问题：

- **冷热分流与三道防失忆门禁**：静态架构/规范留在 `docs/`（默认只读，顶部带行号索引），高频演进的硬约束与技术债留在 `.planning/STATE.md`（严格 `<= 100` 行），执行态切片与偏差晋升落在 `.planning/phases/`。
- **按角色最小投喂协议（传指针、不传正文）**：Developer、Reviewer、Fixer、Orchestrator 各按精准文件路径与行号切片读取上下文，禁止全量投喂或翻阅历史归档。
- **UTF-8 文件化交接**：审查意见与返修清单统一以 UTF-8 写入 `VERIFICATION.md` / `SUMMARY.md`，避免 CLI/终端管道乱码与长上下文截断。
- **高输出日志重定向**：编译、测试、E2E 等高输出命令强制重定向至 `logs/`，主会话仅读取尾部或报错切片。
- **跨模型异构与风险分级审查**：开发与独立审查默认采用异构模型交叉验证，按变更风险决定审查人数与模型档位。
- **内置工程技能（`.agents/skills/`）**：内化 `to-spec`（先锁定测试接缝再生成静态 Spec）与 `to-tickets`（端到端垂直切片 Tracer Bullets + 宽重构 Expand–Contract + 落盘前 Quiz 确认），直接对接 `.planning/` 状态机。
- **人机汇报分流**：给人类看的汇报只讲业务结果、验证结论、剩余风险与待拍板项；Commit SHA、Thread ID、完整命令行等机器元数据只进归档文档或 PR。

## 目录结构

```text
.
├── AGENTS.md                  # 唯一全局入口（<= 60 行），定义目录权限、必读顺序与红线
├── BOOTSTRAP.md               # 0→1 冷启动手册（3 段可复制起手提示词）
├── .planning/                 # GSD 执行态状态机（PROJECT / REQUIREMENTS / ROADMAP / STATE / phases）
├── docs/                      # 长期静态真相源（自带顶部行号索引）
├── scripts/sync-doc-toc.mjs   # 自动同步与校验 docs/ 顶部行号索引
├── .githooks/pre-commit       # 提交前自动同步 docs/ 行号索引
├── .github/workflows/         # PR 自动门禁：TOC 同步、STATE.md 行数、UTF-8 无 BOM 校验
└── logs/                      # 本地高输出命令日志重定向区（不入库）
```

## 作为 GitHub Template 使用

1. 点击 GitHub 仓库右上角 **Use this template** 创建你的项目仓库（例如 `<project-name>`）。
2. 克隆到本地后，启用 Git Hook（确保每次提交 `docs/` 时自动同步行号索引）：
   ```sh
   git config core.hooksPath .githooks
   ```
3. 打开 [BOOTSTRAP.md](BOOTSTRAP.md)，依次复制 **Step 1 → Step 2 → Step 3** 提示词，引导你的 Agent 完成需求冻结、Dependency Wave 排期、切片执行与知识晋升。
4. 随时通过 `node scripts/sync-doc-toc.mjs --check` 验证文档索引与规范状态。

---

Inspired by GSD (Get Shit Done) & Matt Pocock's vertical slicing workflow.
