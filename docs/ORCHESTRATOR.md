# 主协调者调度手册（ORCHESTRATOR）

> 本文档**仅限 Orchestrator（主协调者）启动必读**；Developer / Reviewer / Specialist 默认禁读，避免挤占执行线程上下文。修改后必须运行 `node scripts/sync-doc-toc.mjs`。

## 快速定位目录

- T3 CLI 强制派工与 Windows 防截断铁律：L11–L23
- 异构模型分级与思考强度标准：L24–L33
- 开发、审查与返修协同流程：L34–L54

## T3 CLI 强制派工与 Windows 防截断铁律

1. **唯一派工通道**：所有开发、独立审查与返修任务，必须通过 `t3 thread start` / `t3 thread send` 派发，严禁自己闷头一把梭或静默降级为 IDE 内置子代理。
2. **连通性判定**：以 `t3 thread list --json` 能否正常返回为准（不要仅凭 `t3 status` 误判服务未启动）。
3. **Windows PowerShell 防截断铁律**：派发多行或含中文指令前，必须先设置 `$OutputEncoding = [System.Text.Encoding]::UTF8`，且消息正文必须通过标准输入 `-` 传入，禁止直接把多行文本塞进命令行参数：

```powershell
$OutputEncoding = [System.Text.Encoding]::UTF8
@'
<指令正文>
'@ | t3 thread start --provider codex --model gpt-6.2-sol --option reasoningEffort=medium --wait . -
```

## 异构模型分级与思考强度标准

开发与审查必须保持**跨模型异构交叉验证**（避免同模型自审盲区），同时兼顾质量与 Token 成本：

| 角色 / 场景 | Provider | Model | 思考强度参数 | 省 Token / 升档规则 |
| --- | --- | --- | --- | --- |
| **主力开发 / 返修 / 集成验证** | `codex` | `gpt-6.2-sol` | `--option reasoningEffort=medium` | 需求单已锁死修改文件、接口 DTO、禁止改动清单与测试命令且无复杂并发时，主动降档 `reasoningEffort=low`（收敛更快、更少越界）。 |
| **独立只读审查（异构）** | `antigravity` | `gemini-4-hydrogen` | `--option thought_level=medium` | 注意：`antigravity` 使用 `thought_level`，严禁传 `reasoningEffort`。 |
| **L1 轻量任务**（提炼报错、简单文档整理） | `antigravity` | `gemini-4-hydrogen` | 默认强度 | 仅遇疑难多表死锁或重大架构重构时临时升档。 |

## 开发、审查与返修协同流程

1. **高精写单 + 负边界锁定**：
   - 派工前先写清任务单：必读文件指针、明确接口契约、验证命令，以及**严禁触碰的目录/规则清单**。
   - 提交并推上基线分支后再开独立 Git Worktree（`git worktree add`）并行派工；并行任务的目录与核心写入口必须零重叠。
2. **开发仅跑定向验证**：
   - 开发者在各自 Worktree 内仅运行相关定向单测与编译构建，将结果写回任务单/阶段 `SUMMARY.md` 后 `git commit`。
3. **独立审查严格只读 + 跨切片字段核对**：
   - **严禁**审查者跑全量构建、重型容器或修改任何文件，仅读 `git diff`、相关契约与调用方。
   - 若存在前后并行或跨服务并行，审查指令必须强制要求**逐字段交叉核对上下游 DTO、字段名、枚举值与错误码**。
   - 实行两级门禁：
     - **`BLOCKING`**：存在实质缺陷或安全/并发漏洞，按 `严重度 | file:line | 依据与修复要求` 列出清单打回返修。
     - **`PASS WITH MERGE CHECKLIST`**：代码零缺陷仅缺边缘文档，由协调者合入时一并补齐，不为纯文档打回返修。
4. **集中返修接续原上下文（不另开新开发线程）**：
   - 本轮审查意见齐备后去重汇总，通过 `t3 thread send <原开发ThreadId>` 接续原开发对话修复；
   - 修复完成后通过 `t3 thread send <原审查ThreadId>` 定向复核，避免冷启动重复加载上下文。
5. **集中集成与收官**：
   - 合并各 Worktree 到集成分支后，由协调者统一跑 **1 次**全量测试与真实端到端联调（核查绝对测试数是否增长，防测试命名被框架跳过）。
   - **每批自动提 PR 推进**：每个阶段/Wave 在集成分支通过独立审查与集中全量验证后，**立即**推送不可变快照分支 `pr/<phase>-wave-<N>` 并创建对应 GitHub PR（基于 `main` 或上一未合并 PR 分支），随后直接派发下一 Wave 继续推进，不阻塞等待手动合入 `main`。
   - 全部阶段验证通过且获人类最终批准后合并 `main`，清理临时 Worktree 与分支；每批收官自动做一次简要流程复盘。
