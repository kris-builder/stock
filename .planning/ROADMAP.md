# Personal Investment Agent — 里程碑与演进排期

个人主窗负责长期上下文与日常投研，个股深度研究支持独立页面与主对话双入口共用。项目定位为**本地单人投研搭子（类似 Muse）**，当前核心主线为 **Phase 5.5 全仓原地做减法（瘦身与架构校准）**。

## 活跃路线图

> **预算与工程底线**：数据/资讯源优先零成本或极低成本公开方案（BaoStock + AKShare + 巨潮/东财 + 极薄独立 AI 搜索 API + PyMuPDF），不引入付费机构终端、双 Redis 集群或过度多租户审计架构。

| 阶段 | 阶段目录 / 蓝图 | 业务目标与核心交付 | 状态 |
| --- | --- | --- | --- |
| **`Phase 4`（P0）** | `.archive/phases/04-copilot-slim-and-p0/` | 初始投研数据底座与主聊工作台（PR #18–#21） | `archived` |
| **`Phase 5`** | `.archive/phases/05-debate-and-memory/` | 单主窗上下文、记忆、目标、双入口研究与个人工作台首版（PR #22–#34） | `archived` |
| **`Phase 5.5`** | `.planning/backlog/repo-wide-slimming-blueprint.md` | **全仓原地做减法与架构校准（Wave 0 → Wave 4）**：文档校准、删旧量化与前端死代码、0 Redis、Pydantic 统一工具注册、3 层极简存储、现代 `async` LangGraph 主聊/研究重构、备忘录式记忆与轻提醒（PR #36–#39 全部合入 `main`） | `done` |
| **`Phase 6`（当前）** | `docs/specs/0007-phase6-generalized-research-and-checkpointer.md` | **主聊插话、双图 Checkpointer 与泛化研究 Skill 底座**：① 主聊前端插话（排队/打断）、删主聊 `evidence` 只留 `citations`、双图接 PG Checkpointer、记忆补 `valid_at/invalid_at` 双时间戳；② 研究图升级 `plan → gather → reflect → report` 泛化底座并落 3 个内置 Skill（规范个股研报 / 泛化行业主题深研 / 行业标的筛选） | `in_progress` |
| **`Phase 7`** | `.planning/phases/07-eval-review-and-cloud/`（待建） | **持仓复盘、真题评测与轻量部署**：持仓成本与纪律提醒、买入逻辑事后复盘、15–20 题真实 A 股端到端评测集、单 PG 轻量云端/飞书推送（按需） | `pending` |

## Phase 5.5 · 全仓原地瘦身波次（Wave 0 → Wave 4）

| Wave | 主题 | 核心交付 | 状态 |
| --- | --- | --- | --- |
| **Wave 0** | **文档清理与真相源校准** | 校准 `STATE.md`、`PROJECT.md`、`REQUIREMENTS.md`、`ROADMAP.md`、`ARCHITECTURE.md`、`DATABASE.md`、`ENGINEERING.md`、`ORCHESTRATOR.md`、`docs/specs/*`、`README.md`、`BOOTSTRAP.md` 及模板，融入 4 步降噪审查闭环 | `done` |
| **Wave 1** | **清死代码 + 0 Redis** | 删旧量化 4 目录、10 份旧 SQL、12 个旧测试、前端 10 死文件与 4 个旧依赖（保留 `pypdf`）；彻底移除双 Redis 改进程内 `LocalCache` + `LocalLockManager` | `done` |
| **Wave 2** | **工具统一 + 3 层极简存储** | `tool_registry.py` 统一 24 工具替代 FastMCP + 重复校验；`011` 迁移删修订/网页表与库内 PDF、PDF 迁磁盘、停公告默认向量化、修冷启动财报 Bug、接 Tavily 优先降级博查双搜索、统一 `httpx` 与 3 档超时、删假评测集 | `done` |
| **Wave 3** | **LangGraph 现代重构 + 主聊/研究解绑** | 主聊改静态编译 `async` 2 节点真流式（删禁词重写、05D 正则保安与 5 维字节账本，主聊研究 3 工具）；研究改 3 节点真 LLM 反思闭环（解锁 Tavily 网页检索 + `markdown_report`）+ 单进程无心跳异步任务与同标的在途直复 | `done` |
| **Wave 4** | **记忆、轻提醒、彻底压表与前端瘦身** | `012` 迁移将全库从 35 张峰值压至 14 张核心表；2+1 备忘录记忆 + Dreaming v2 + Episode 混合回忆；关注清单合一 + LLM 2 句快评轻提醒；前端一键直跑、方案 B 研报、单通道同步、拆包懒加载（主业务包 36.3 kB）与精简测试 | `done` |

## 已归档历史里程碑

| 阶段 | 归档位置 | 说明 | 状态 |
| --- | --- | --- | --- |
| `Lesson 0 & 1` | `reference/repos/` | `Pi Agent` 与 `DeerFlow` 源码研读 | `done` |
| `Phase 01–03` | `.archive/phases/01–03` & `.archive/specs/` | 早期量化回测/模拟盘/LightGBM 实验（已独立备份于 `E:\stocknode\python-quant-lab\`，Wave 1 从本仓删除） | `archived` |
| `Phase 04–05` | `.archive/phases/04–05` | 投研底座与个人工作台首版实现 | `archived` |
