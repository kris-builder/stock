# 架构设计（ARCHITECTURE）

> 本文档为系统级静态架构真相源，默认只读。读取前先看前 30 行目录再按行号切片；修改后必须运行 `node scripts/sync-doc-toc.mjs`。

## 快速定位目录

- 系统边界与技术栈：L12–L18
- 五层解耦架构与依赖方向：L19–L28
- 事务与并发边界：L29–L34
- 外部依赖与部署约束：L35–L40

## 系统边界与技术栈

- **产品定位**：个人投资搭子 Agent（对标「财搭子」产品形态 + `TradingAgents` 多空制衡 + `FinS-Pilot` 防幻觉评测），支持**任意 A 股个股与 ETF**。原有纯 Python 量化训练与模拟盘回测引擎已剥离至独立研究仓库，主仓聚焦投研辅助决策，严守不荐股、不自动下单合规边界。
- **核心运行时与框架**：Python 3.11+（`FastAPI` + `LangGraph` + `MCP` 工具协议 + `Pandas/NumPy` 确定性计算）+ TypeScript（`Vite` + `React` + `TradingView Lightweight Charts` 极简 2 页卡片流工作台）。
- **持久化与缓存**：`PostgreSQL 16`（含 `pgvector` 向量扩展与全文索引，存持仓/复盘/行情/财报切片/评测结果）+ `Redis 7`（盘中/热点行情 TTL 缓存与并发防击穿锁）。
- **开源设计吸收**：吸收 `Pi Agent` 的极简 Harness（少量高内聚核心工具、防上下文膨胀）与字节 `DeerFlow` 的 `LangGraph` 条件路由、并行取证子图及结构化引证规范，辅以腾讯 `Youtu-Agent` 的无训练经验记忆与 Eval 思想。

## 五层解耦架构与依赖方向

| 层级 / 模块 | 核心职责 | 依赖方向 | 对应 Spec |
| --- | --- | --- | --- |
| `market_data` | 任意 A 股/ETF 行情、财报指标与公告爬虫适配（`AKShare/Baostock/巨潮`），异步落库 `PostgreSQL` 并写入 `Redis` 缓存 | 不依赖 Agent 或表现层 | `docs/specs/0005-personal-investment-copilot.md` |
| `quant_sandbox` | `Pandas` 确定性计算函数（财务同比环比、ROE、估值分位、持仓集中度、回撤、纪律阈值检查），绝对禁止 LLM 心算 | 仅读 `market_data` 与持仓结构 | `docs/specs/0005-personal-investment-copilot.md` |
| `rag_memory` | 保留表格结构的公告/财报切片混合检索（`pgvector` + FTS），以及 `user_portfolio` / `trade_journal` / `user_profile` 三表记忆与每日动态提示词拼装 | 仅依赖 `PostgreSQL` | `docs/specs/0005-personal-investment-copilot.md` |
| `copilot_agent` | 极简 5 工具 `MCP` 接口、`LangGraph` 分层路由与并行扇出、限 2 轮多空辩论冷静器、合规/数值护栏与 `FinS-Pilot` 自动化评测集 | 调用下三层与 LLM 路由 | `docs/specs/0005-personal-investment-copilot.md` |
| `api / web` | `FastAPI` HTTP+SSE 路由与极简 2 页前端（「投研搭子」卡片流 + 「我的自选与持仓」），不含财务/风控数值计算 | 仅调用应用服务层 | `docs/specs/0005-personal-investment-copilot.md` |

## 事务与并发边界

- **短事务与跨库分离**：外部行情采集、PDF 解析与 LLM 推理一律置于数据库事务之外；写 `PostgreSQL` 仅覆盖状态校验与持久化落库。
- **缓存单飞防限流**：对话请求严禁直连外部财经网站，统一读取 `Redis` 与 `PostgreSQL`；缓存未命中触发按需同步时使用单飞锁避免刷封 IP。
- **幂等与乐观锁**：同步任务、持仓变更与复盘写入统一校验 `Idempotency-Key` 与时间戳顺序。

## 外部依赖与部署约束

- **本地开发态与 2C2G 云端生产态统一**：本地通过 Docker Compose 运行 `PostgreSQL (pgvector) + Redis`；云端部署于 2 核 2G 云服务器跑全天候盘后调度、日报推送与在线演示。
- **云端零重模型铁律**：`2C2G` 环境严禁进程内加载本地 Embedding 或 Reranker 深度学习权重，所有向量化、重排与多模型推理全部走外部兼容 API（如 DeepSeek / 云端 Embedding API），将总常驻内存严格控制在 ~1.2GB 以内。
- **AKShare 能力边界**：明确 3–15 秒网页快照延迟，仅用于盘后复盘、基本面扫描与分钟级异动观察，禁止用于毫秒级盯盘承诺。
