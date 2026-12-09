# 主协调者调度手册（ORCHESTRATOR）

> 本文档**仅限 Orchestrator（主协调者）启动必读**；Developer / Reviewer / Specialist 默认禁读，避免挤占执行线程上下文。修改后必须运行 `node scripts/sync-doc-toc.mjs`。

## 快速定位目录

- T3 CLI 强制派工与 Windows 防截断铁律：L13–L25
- 异构模型分级与思考强度标准：L26–L35
- 开发、审查与返修协同流程：L36–L56
- 阶段启动与合并收官：L57–L63
- 人类汇报格式规范（A+B 融合投资人决策卡）：L64–L74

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
   - **每批自动提 PR 推进**：每个阶段/Wave 通过独立审查与集中验证后，推送不可变快照分支 `pr/<phase>-wave-<N>` 并创建 GitHub PR。**所有 PR 必须使用 `--base main`**，随后可继续派发下一 Wave。
   - 每批收官做一次简要流程复盘。

## 阶段启动与合并收官

- **Spec 冻结前**，同时确认 Testing Seams 和投资人可见面与内部参数面的边界清单。逐项列出可见指标、展示小数精度和隐藏的内部参数。
- **Wave 1 收尾**，立即使用本地真实数据和真实引擎运行 Smoke 验收，禁止延至阶段末期接入真实组件。
- **合并收官四步**。① 验证通过并获批后合入 `main`。② 清理已合并的临时 Worktree。③ 将上阶段归档至 `.archive/phases/` 并刷新 `.planning/STATE.md` 和 `.planning/ROADMAP.md`。④ 切回 `main` 验证本地服务。
- **Windows 写入编码**。受追踪或校验的文件统一使用无 BOM UTF-8。禁止使用 PowerShell `>` 写入这些文件，Windows PowerShell 5.1 会生成 UTF-16LE。

## 人类汇报格式规范（A+B 融合投资人决策卡）

所有面向人类的阶段/Wave/PR 终局汇报，必须严格采用以下四段式结构，总行数控制在 **15 行以内**：

1. **标题结论**：`✅ / ⚠️ <阶段或事项>：<一句话业务结果>`。
2. **你现在能做什么**：1–2 条大白话说明工作台或系统新增的可用能力及操作入口。
3. **真实行情实测怎么样**（纯工程重构时改为 **核心变化与影响**）：1–2 条说明真实数据跑出的现象、风控/门禁拦住了什么、对赚钱与下一步迭代意味着什么。
4. **工程把关 & 👉 待你拍板**：1 行写清测试/审查/CI 绿灯状态并附可点击 PR/文档链接；最后单独 1 行给出 1–2 个明确拍板选项。

- **硬性禁区**：严禁出现 Commit SHA、Thread UUID、Worktree 路径、命令行脚本、HTTP 状态码堆砌或密钥片段；技术细节全部折叠进链接文档。
