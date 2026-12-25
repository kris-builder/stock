# Phase 4 上下文锁定（04-copilot-slim-and-p0）

- **Phase 范围**：落实 Spec 0005 的 **P0 能力**——`PostgreSQL 16 (pgvector)` + `Redis 7` 本地/CI/2C2G 统一底座、任意 A 股个股与 ETF 自选与缓存隔离、财报结构化确定性计算 + 表格保留混合 RAG、前端 6 页瘦身为 2 页卡片流工作台、以及 5 工具标准 MCP + `LangGraph` 事件流 SSE 对话 + 盘后自选异动归因日报。
- **标杆来源标注（严禁混为一谈）**：
  - **通用 Agent 底座（源码实证）**：事件驱动主循环（`Pi` `packages/agent/src/agent-loop.ts`）、MCP 返回字节上限截断（`Pi` `packages/mcp/src/output-limit.ts`）、工具调用前确定性护栏与 `fail_closed` / `ToolMessage` 回传（`DeerFlow` `deerflow/guardrails/middleware.py`）。
  - **金融业务做法（同类产品调研沉淀）**：九方云/智策领航「财搭子」2 页卡片流与盘后 3 分钟异动简报（`reference/01`）、支小宝/金融双轨防幻觉（结构化比率走 API + Python 计算，非结构化公告走表格保留混合 RAG，`reference/02`）、合规红线（严禁荐股/目标价/代客下单，强制出处与无证据拒答）。

## 1. 已冻结的关键技术决定

1. **Option B 存储底座（本地 Docker + CI Services + 2C2G 云端兼容）**：
   - `docker-compose.yml` 使用 `pgvector/pgvector:pg16`（内存上限 `<= 512m`）+ `redis:7-alpine`（`--maxmemory 128mb --maxmemory-policy allkeys-lru`）。
   - V2 PostgreSQL 增量迁移脚本统一放在独立目录，编号 `001_...sql` 起步，启用 `CREATE EXTENSION IF NOT EXISTS vector;`。
   - `announcement_chunk.embedding` 向量维度锁定为 **`vector(1024)`**（实测对接阿里云百炼 `text-embedding-v3` OpenAI 兼容接口返回 `1024` 维）。
2. **云端 Embedding API 接入与无 Key 优雅降级**：
   - 统一通过环境变量 `EMBEDDING_API_KEY`、`EMBEDDING_BASE_URL`、`EMBEDDING_MODEL`、`EMBEDDING_DIMENSIONS`（默认 `1024`）调用 OpenAI 兼容 `/embeddings` 接口；
   - 严禁在进程内加载本地 HuggingFace/PyTorch/Sentence-Transformers 权重；
   - 当未配置 `EMBEDDING_API_KEY`（如离线单测或无外网 CI）时，检索层自动降级为 PostgreSQL 全文/三元组检索（FTS），并在返回 DTO 中显式标注 `retrieval_mode: "fts_only"`（有向量时标注 `"hybrid"`）。
3. **任意 A 股个股 + ETF 代码规范与缓存墙**：
   - 规范化代码统一为 `<6位数字>.<SH|SZ|BJ>`（如 `600519.SH`、`300750.SZ`、`510300.SH`、`830799.BJ`），兼容用户输入裸 6 位代码或中文简称模糊查询；
   - 行情快照与日线同步必须走 `Redis`（`quote:snap:{symbol}`，TTL + 单飞锁 `lock:sync:{symbol}`）+ `PostgreSQL`（`market_bar_cache`），聊天与页面查询严禁直穿外部行情网站；
   - 外网数据源采用 `AKShare` 主源 + `Baostock` 回退源（均为可选注入接口，测试接缝可替换假源）。
4. **投资人可见面与精度边界**：
   - 仅保留 2 个导航页：**「投研搭子」**（默认首页：顶部今日异动简报 + 3–5 个动态提问胶囊 + SSE 卡片流 + 出处徽章）与 **「我的自选与持仓」**（任意 A 股/ETF 搜索增删 + K 线预览 + 异动状态）；
   - 彻底隐藏旧版 6 个量化工程 Tab（行情数仓/策略研发/回测诊断/ML 调参/模拟盘/旧风控）；
   - 显示精度：金额与涨跌幅百分比保留 2 位小数，单价/净值保留 2–3 位小数；数据库底层一律 `NUMERIC(20, 6)` / Python `Decimal`。
5. **Testing Seams & 历史基线兼容**：
   - 主测试接缝为 FastAPI HTTP/SSE 路由与 MCP 工具契约，运行在真实 `PostgreSQL 16 (pgvector)` + `Redis 7` 容器上；仅最外缘外部行情源、LLM API、云端 Embedding API 允许测试替身注入；
   - Wave 1 & Wave 2 期间保持现有历史 `backend/tests/` 全绿不破坏，新增 V2 测试命名独立递增（保证 CI 绝对测试数稳步增长）。
