# 开源底座与 Personal Agent 标杆参考资料库（reference/）

> 本目录服务于「Personal Agent 为主体 × 专业投研能力为子任务」的架构共研，覆盖 **Personal Agent 四大产品与记忆标杆（Muse / Hermes / OpenClaw / Letta）**、**Agent Harness 两大一手源码仓库（Pi / DeerFlow）** 与 **金融投研垂直标杆**。旧版量化回测参考已随纯 Python 实验仓库剥离（独立保存在 `E:\stocknode\python-quant-lab\`）。

## 1. 全景对标矩阵（取其精华 / 去其糟粕）

| 类别 | 项目 | 取其精华（借鉴落地） | 去其糟粕（明确舍弃） |
| --- | --- | --- | --- |
| **Personal Agent 产品** | **Meta Muse** | 单一无限主聊天窗、随时打断与并行任务、显式拆离 `Chat / Memory / Goals / Ideas / Artifacts`、记忆用户可见可编辑可遗忘、可控主动性（L1–L4 通知价值判定） | 完整个人电脑桌面接管与重型生态 |
| **上下文与子任务** | **Hermes Agent** | `USER.md` / `MEMORY.md` 容量封顶、开局冻结记忆快照保 Prefix Cache、实时信息走工具不改前缀、`session_search` 历史检索、Sub-Agent 上下文隔离 | 需要用户手动重置会话（改为预算驱动自动逻辑 Epoch 翻页） |
| **分层记忆** | **OpenClaw** | 日常经历（`Daily Memory`）与持久记忆（`Core Memory`）分离，先记录经历再择机沉淀；压缩前后台保存有价值信息不污染主对话；子 Agent 私下回传父 Agent 裁决 | 完整本地 Markdown 文件工作区体系（统一落 PostgreSQL 事务表与检索索引） |
| **后台记忆整理** | **Letta** | 异步 `Dreaming` 回顾增量对话、整理日常与长期记忆更新、支持敏感画像修改二次审核（`candidate` 机制） | 当前阶段直接照搬整套重型记忆管理框架 |
| **Agent Harness 源码** | **`Pi Agent`** | 极简高内聚工具、单数据源 Append-Only 事件日志与只读投影、UTF-8 边界截断、服务端强制绑定 `conversation_id` 与历史摘录非指令包装 | 单机 JSONL 分叉树（`parent_id`）与固定覆盖式摘要 |
| **Agent Harness 源码** | **字节 `DeerFlow`** | 原子落盘 `ArtifactStore`（`newline=""` + `os.replace`）、只读投影断流孤儿双修（`deque` 配对 + 500 字截短 + 坏 JSON 回放消毒）、`finish_reason="length"` 截断拦截、并行取证子图 | 日常主聊天强绑 Checkpointer 与 `REMOVE_ALL_MESSAGES` 漏清非消息状态 |
| **金融投研标杆** | **财搭子 / TradingAgents / FinS-Pilot** | 陪伴式认知复盘、2 轮多空辩论与反证假设、每条结论强制附出处与 `as_of`、确定性 Python 计算与离线防幻觉评测集 | 30+ 独立聊天窗来回切换、黑盒荐股信号、付费机构终端 |

> 完整架构落点同步维护在 `docs/ARCHITECTURE.md`（静态真相源）。

## 2. 本地一手源码对照仓库（`reference/repos/`，不入 Git 历史）

| 项目 | 仓库地址 | 核心学习重点 | 本地路径 |
| --- | --- | --- | --- |
| **`Pi Agent`** | https://github.com/earendil-works/pi | 极简 Harness 哲学、Append-Only 事件投影、历史检索权限隔离、UTF-8 截断与双队列 | `reference/repos/pi` |
| **字节 `DeerFlow`** | https://github.com/bytedance/deer-flow | `LangGraph` 条件路由、原子 `ArtifactStore`、断流孤儿双修、`finish_reason="length"` 拦截与并行取证子图 | `reference/repos/deer-flow` |

若在干净环境中重拉上游浅克隆源码：

```powershell
git clone --depth 1 https://github.com/earendil-works/pi.git reference/repos/pi
git clone --depth 1 https://github.com/bytedance/deer-flow.git reference/repos/deer-flow
```

## 3. 结构化业务与技术真相沉淀

- [01-investment-copilot-requirements.md](01-investment-copilot-requirements.md)：对标智策/九方「财搭子」与支付宝「支小宝」的业务需求与零容忍合规红线。
- [02-investment-copilot-tech-architecture.md](02-investment-copilot-tech-architecture.md)：五层解耦架构、`PostgreSQL(pgvector) + Redis` 选型、`FinS-Pilot` 评测集与 2C2G 云端部署预算。
