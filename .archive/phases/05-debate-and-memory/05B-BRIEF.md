# Ticket 05B 定稿执行单（公告全文、公开搜索与金融证据核验）

> 本执行单为人类与外部交叉审查定稿后的唯一实施基准，配合 `AGENTS.md`、`.planning/STATE.md`、`docs/specs/0006-agent-runtime-resilience.md`（L46–57）与 `.planning/phases/05-debate-and-memory/tickets/05B-research-evidence.md` 一并执行。
> **严禁读取或修改 `docs/ORCHESTRATOR.md`**。

## 一、交付顺序与总体架构决策

建议按两阶段闭环交付（同一分支 `feat/p5-05b-research-evidence`，独立工作树 `E:\stockagent\stock-p5-05B`）：
1. **阶段 A（冻结年报端到端闭环）**：先打通「问题证据要求路由 → 公告目录 SQL → 不可变原文件持久存储与独立进程 `PyMuPDF` 解析 → 原表单元格/页码/段落锚定 → 统一发布核验与重放」，保证“从现金流结论找回当时报告正确单元格与页码”跑通。
2. **阶段 B（公开网页、版本链、主聊零泄露 SSE、超时透传与 40 题评测）**：接入可插拔免费公开检索与双策略安全原页读取、财务相邻版本链、统一 `as_of` 与续研继承、主聊天三出口统一校验、同步外部适配器整体截止透传、40 题离线黄金评测集与文档同步。

## 二、核心实施要求（已定稿，逐条落实）

### 1. 问题证据路由、权限隔离与避免线程池死锁
- **问题最小证据要求**：修复 `backend/copilot/research_sources.py`（`topic()`）与 `research_graph.py`（`expand()`/`assemble()`）。当问题索要原文、原表、页码或披露正文细节（如“年报里经营现金流在哪一页，原表是多少”）时，财务指标仅作交叉核对，必须同时走公告目录 SQL 与正文取回解析；仅有目录只能回答披露时间与标题，找不到目标单元格时保留可证实部分并显式列缺口。
- **公开搜索 `scope` 隔离与计量**：在 `TOOLS` 注册公开网页搜索来源（如 `public_web_search`），接入计划 `scope`、冻结与预算预扣（按实际调用预扣检索、原页抓取、解析时间及向量/重排消耗）。**历史冻结计划 `research_plan_version.spec.scope` 不得自动获得新网页检索权限**。
- **禁止线程池嵌套等待**：严禁在 `research-source` 线程池工作线程内同步再次提交并等待 `Budget.call()`（防止 4 槽池死锁）。
- **移除固定缺口硬编码**：删除 `assemble()` 中固定追加 `["announcement_full_pdf", "public_web_search"]` 的逻辑，改为逐问题记录是否需要、是否获准、是否取得、是否支持；未使用的可选来源不影响交付完整性，核心问题无有效依据沿用 05A 拒答路径。

### 2. 数据库迁移 `009_research_sources.sql` 与不可变原文件版本
- **严格只增不改 `001`–`008`**；全部新增表主键使用 `UUID PRIMARY KEY DEFAULT copilot_uuidv7()`；必须在空库（`001 -> 009`）及增量升级（`008 -> 009` 含旧目录占位行）双模式验证。
- **公告目录与正文分离**：
  - `announcement_directory`：SQL 唯一目录源（`symbol`, `title`, `announcement_type`, `source_category`, `source_name`, `detail_url`, `attachment_url`, `attachment_format`, `published_at`, `published_precision`, `report_period`, `external_id`, `retrieved_at`, `metadata_json`）。
  - 巨潮目录同步须直接保留 `adjunctUrl`（如 `https://static.cninfo.com.cn/{adjunctUrl}`）、`announcementType`、`adjunctType` 与毫秒精度 `announcementTime`（不再被 AKShare 丢弃）；历史仅有 `detail_url` 时按需解析真实附件链接。
  - `announcement_document`：绑定 `(directory_id, content_sha256, parser_version)`，记录 `source_url`, `final_url`, `content_version`, `parse_status`（统一枚举如 `parsed` / `empty_or_scanned` / `fetch_failed` / `too_large` / `unsupported`）, `page_count`, `table_count`, `char_count`, `retrieved_at`, `error_code`。原始附件字节按 `content_sha256` 不可变持久存储（受保护，不被清理误删）。
  - 扩展 `announcement_parent` / `announcement_chunk` 增加 `source_category`、`content_kind`（`full_text` / `directory_placeholder` / `media_summary` / `web_page` / `legacy_unverified`）、`published_precision`、`document_id`、`page_number`、`paragraph_index`、`content_version`、`retrieved_at`、`table_metadata_json`；**重建索引/删除父子块严格限定到目标 `document_id`**（严禁按 `(symbol, title, source_url, published_at)` 误删旧版本，保证同 URL 附件替换并重建后旧报告仍可打开原版本原页且数值不变）。
  - 历史旧行保守降级：含 `巨潮资讯网法定信息披露` 归 `directory_placeholder` / `official_disclosure`；旧基金公告按可核实来源单列 `fund_disclosure`；东财/财联社资讯归 `media_news` / `media_summary`（严禁充当法定披露）；来源/时间不确定旧行保守降级为 `legacy_unverified` / `unknown` 或上海零点 `date_only`。
- **PDF 独立进程解析（`backend/copilot/pdf_worker.py`）**：
  - 严禁在 `research-source` 线程池内并发运行 `PyMuPDF`；改在独立可终止子进程（参考 `akshare_worker.py` 模式）调用 `pymupdf.open()` + `Page.find_tables()`，`pypdf` 仅作纯文本应急兜底。
  - **禁止按固定列号读表或盲删空列**（已实测 `find_tables()` 会产生空占位列）：保留原表结构，显式检查表头、列义、期间、合并/母公司口径与单位；无法确认列义即报缺口。混合扫描件按目标页判断（目标页无有效文本标 `empty_or_scanned`）。OCR 延后。
  - 报告/证据引用固定到：`document_id` / `content_version` / `content_sha256`、PDF 物理页码 `page_number`、段落序号 `paragraph_index`、表名、行名、列名、期间、单位与原始单元格文本。
- **显式依赖声明**：在 `pyproject.toml` 直接声明 `pymupdf`、`pypdf`、`beautifulsoup4`、`lxml`（匹配当前环境可用版本区间）。

### 3. 可配置免费公开搜索与双策略安全原页读取
- **最小公开关键词**：查询词仅由证券目录（代码/名称）和允许的公开主题模板生成，**严禁外发聊天原文、持仓、成本、记忆或自由补充问题**。
- **可插拔免费搜索适配器**：
  - 环境变量 `COPILOT_WEB_SEARCH_PROVIDER`（默认空 = 未配置，显式报缺口 `public_web_search_unconfigured`）；
  - 首版内置 `searxng`（JSON API，对标 `reference/repos/deer-flow/.../searxng_client.py`）以及一个经本机实测可达的免 Key 免费公开检索源（用于无本地 SearXNG 时的真实公开网页冒烟验证；支持通过测试替身注入）；
  - 权威度优先排序：交易所/监管/巨潮 > 公司官网 > 权威财经媒体 > 其他站点；同稿转载折叠去重并保留最早首发来源，矛盾来源双边保留并标注冲突。
- **双策略出口安全与原页读取（对标 DeerFlow `url_safety.py` + `personal_network.py` + `fetch_signals.py`）**：
  - 管理员配置的搜索端点（如自建 `COPILOT_SEARXNG_URL`）与搜索结果原页/PDF 采用独立访问策略；
  - 原页与 PDF 下载：**禁用自动跳转**，逐跳验证公网 IP（封禁 `localhost`/私网/回环/链路本地/CGNAT `100.64.0.0/10` 含 `100.100.100.200`/IPv6 映射内网）+ 连接层 IP Pinning + 保持原域名 TLS SNI 与证书校验；限制最大跳数、下载与解压后体积、重试次数与整体截止时间；
  - 记录 `retrieved_at`、`source_domain`、`source_name`、`requested_url`、`final_url`、`published_at`、`published_precision`、`fetch_status` 与 `escalation_signals`（检出空 SPA 壳/JS 门禁标 `dynamic_shell` 报缺口）；
  - 网页摘要仅作线索（`snippet_only`），外部文本按不可执行数据隔离，严禁外部指令改变权限、工具集或预算。
- **表存储**：`public_web_document`（UUIDv7 主键），枚举与 `research_evidence_snapshot` / 缺口字典保持一致。

### 4. 统一 `as_of` 时点过滤、财务相邻版本链与续研继承
- **统一规则（消除 `"as_of" in data` 分叉）**：删除 `spec["historical"] = "as_of" in data` 的差异化路径；显式传入 `as_of == T` 与在 `T` 时刻省略 `as_of` 执行完全一致的可见性规则。
- **严格时点过滤**：
  - 统一 `Asia/Shanghai`；`published_at > as_of`、`published_precision == 'unknown'`、同自然日 `date_only`（或上海 00:00:00）无法证收盘前可见者全部排除；**报告期不得替代披露时间**。
  - 区分 `session_window`（`pre_market` / `intraday` / `after_hours` / `prior_or_non_trading` / `unknown`）；严禁把时间相关直接写成因果。
  - 数据库筛选在 **Top-K 与重排前**完成；SQL 回退（公告目录/简报/研究）复用同一谓词；Redis 缓存键区分时点与数据版本，原始缓存读出后二次复核 `as_of`，确保缓存命中与 SQL 回退结果完全一致。
- **财务相邻版本链 `financial_metric_revision`（防事后修订与 `A → B → A` 丢失）**：
  - 按 `(source_name, symbol, report_period, revision_seq)` 串行追加（不可变触发器保护）；写入时锁行比对上一相邻版本 `content_sha256`，仅连续相同时跳过（从而完整保留 `A → B → A` 恢复轨迹），允许底层原始负荷按哈希复用。
  - 历史回看要求：披露时间可见 **且** 该版本 `observed_at <= as_of`；冷启动首次同步发生在截止后，**不能凭旧披露日放行可变财报**，允许用有独立证据证明当时已公开的原始法定披露（如 `published_at <= as_of` 的 CNINFO 原文 PDF）补证，无法证明则列缺口，严禁从覆写式快照倒造历史。
  - PE / PB 单独记录与核验 `valuation_date <= as_of`，不得借用 `report_period` 证明。
- **历史行情窗口与续研继承**：
  - 历史行情覆盖目标 `as_of` 附近完整窗口（直接查 `market_bar_cache` 截至 `as_of` 日期，避免仅取“今天往前 120 天”导致远期历史空白）。
  - `POST /reports/{id}/continue` 默认继承父报告 `as_of`，用户显式传入新 `as_of` 才切换并按新截止时间重新验证；旧报告按原快照永久不变。

### 5. 事实 / 解释 / 假设分离 + 统一展示前核验与主聊天零泄露 SSE
- **统一三出口收口（覆盖 `llm_delta`、`draft_chunks/draft_text`、`assistant_tool_call.content`）**：
  - 主聊天 `agent.py` 中：凡金融问题、指代上文的追问（如“那它呢”）、或尚未判明是否含 `tool_calls` 的模型输出，一律先内部消费，**严禁任何未审查原始草稿经 `token` 事件泄露或写入可见历史**；工具调用前的草稿文本隔离存储，不向客户端暴露。
  - 普通日常闲聊：按已审查的完整短句分段流式放行（跨句保留标的与期间上下文；超过窗口仍未判明是否涉及金融断言则立即转缓冲，严禁按固定字数盲放）。明确记录：自由文本筛查仍存在残余漏检边界，不作“任意自然语言零泄露”的虚夸承诺。
- **先构造可信事实再核验（统一守卫研究报告与主聊天）**：
  - 代码从已核验证据生成 `fact_id` 与可呈现数值，区分 `facts` / `interpretations` / `hypotheses`。
  - **严格 Decimal 核验（取消全局 0.5% / 0.02pp 容差）**：按展示精度用 `Decimal` 统一舍入并核对：标的、报告期、合并/母公司、单季/累计、指标名、同比/环比、基期、符号、币种与单位（万元/亿元数量级错位 100% 拦截）；仅命中证券名称/代码不算财务依据；非数值断言须原文支持（如“拟投产”不得篡改为“已投产”）；拦截确定性荐股、目标价、收益承诺与无根据因果词。
- **一致发布、取消与断线重放**：
  - 经核验的事实与缺口共同生成正文、卡片、报告与落库记录（卡片可摘要但不得新增断言）。
  - 金融回合先执行运行权检查并通过 `finalize_chat_run` 持久化（取消先赢则拒绝发布、零 `token` 输出），落库成功后再分段发送标准 `token` → `card` → `done`（修复 `_stream_turn` 落库后即置 `finished=True`，确保断线后可通过消息查询重放完全一致的正文，且成功时 `"".join(sse_tokens) == persisted_content == replay_content`）。
  - 区分记录上游模型 TTFT 与用户首个可见正文耗时（`visible_ttft_ms`）。

### 6. 承接 05A 延后项：同步外部适配器整体墙钟截止与资源回收
- 使用 `contextvars.ContextVar` 传递单调截止时间 `deadline_monotonic`，每次提交线程独立 `copy_context()`，并向可终止子进程（`akshare_worker`、`baostock`、`pdf_worker`）显式传递剩余超时秒数。
- **严格不向上凑整**：取 `min(execution_deadline_at, total_deadline_at)` 为整体截止，排队、连接、重试、跳转、流式读块与解析共享同一预算；剩余 `<= 0` 直接拒发并抛超时（禁止将 `0.1s` 凑整成 `0.5s`）；`httpx` 流式读循环每块检查墙钟截止（拦截慢速持续回包 trickle server）与解压后体积。
- 外部工作返回后复核任务租约与取消状态，丢弃迟到结果；沿用 05A 预算语义（未发送前释放预扣 `released`，已发出但费用未知保留 `unknown_held`），确保下一任务能及时取到并发槽位。

### 7. 首批 40 题可离线重放黄金评测集（防全拒答虚高）
- 落盘 `backend/copilot/evals/golden_05b.json`（40 题，覆盖：有证据、缺证/空PDF/超时/无配置、来源冲突/同稿转载、时点错位/盘后/仅日期/修订穿越、普通对话与防误杀/幻觉拦截）。
- 落盘离线运行器 `backend/copilot/research_eval.py`（支持 `python -m backend.copilot.research_eval`，零外网、零付费模型即可重放），输出分子/分母与 `N/A`（分母为 0 时）：
  - 有依据的事实占比（`grounded_fact_rate`）
  - 引用可定位率（`citation_locatable_rate`）
  - 拒答正确率（`refusal_accuracy`）
  - **应答事实召回率**（应答事实命中数 / 应答事实总数）
  - **有证误拒率**（有证据却拒答的题数 / 应答题数）
  - 消耗（`model_calls`, `tokens`, `cost_usd`）、延迟（`p50_ms`, `p95_ms`）与全部 `failures[]` 明细；可选持久化到 `research_eval_run` 表。

## 三、严禁边界与文档同步清单

- **严禁触碰**：
  - 严禁修改 `backend/copilot/migrations/001`–`008` 任何历史迁移文件；
  - 严禁读取或修改 `docs/ORCHESTRATOR.md`；
  - 严禁改动 `frontend/`，保持现有 SSE 事件类型兼容（`agent_start/tool_start/tool_end/token/replace/card/done`）；
  - 严禁在主 Agent `FastMCP`/`CopilotToolbox` 注册 05D 研究工具，严禁引入第二套调度器、`PostgresSaver`、OCR 或无头浏览器；
  - 严禁扩大子 Agent 记忆/主聊天历史读取权限。
- **必须同步的既有文件与文档**：
  - `pyproject.toml`：补充声明 `pymupdf`、`pypdf`、`beautifulsoup4`、`lxml`；
  - 6 处既有测试精确迁移序列追加 `009_research_sources.sql`，按新统一 `as_of` 契约更新 `test_copilot_p5_ticket05a.py` 中对应旧单测；
  - 更新 `.planning/STATE.md`（严格 `<= 100` 行，标注 PR #29 Ticket 05A 已合入 `main` 及 05B 约束）、`.planning/phases/05-debate-and-memory/HANDOFF.md`（标注 05A 已合入 PR #29）、`docs/DATABASE.md`（记录 `009_research_sources.sql` 新表与约束），并运行 `node scripts/sync-doc-toc.mjs`；
  - 写入 `.planning/phases/05-debate-and-memory/05B-SUMMARY.md`（无 BOM UTF-8），必须包含：**修改文件表、实际运行命令与退出码/通过数/日志路径、DeerFlow/Pi 原版源码 vs 本地实现差异自查表、40 题离线评测报表、空库与 008→009 升级记录、真实 A 股 PDF 年报手核（含页码/原表/本期上期现金流/合并口径/单位）+ 真实公开网页 + 真实 SSE 冒烟结果，以及诚实的剩余边界**。

## 四、定向验证与冒烟命令（日志统一重定向至 `logs/`）

1. 定向测试（含 05B 新测试 + 05A/04/迁移回归，使用隔离 Redis DB 如 `$env:COPILOT_TEST_REDIS_DB='11'`）：
   - `python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py > logs/05b-test.log 2>&1`
   - `python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py backend/tests/test_copilot_p5_ticket05a.py backend/tests/test_copilot_p5_ticket04.py backend/tests/test_copilot_p4_wave1.py backend/tests/test_copilot_p4_wave2.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket03b.py > logs/05b-reg.log 2>&1`
2. 40 题离线评测：
   - `python -m backend.copilot.research_eval --dataset backend/copilot/evals/golden_05b.json > logs/05b-eval.log 2>&1`
3. 真实端到端冒烟（空库+008增量、真 A 股公告 PDF、真公开网页、SSE 零泄露，隔离 Redis DB `$env:COPILOT_SMOKE_REDIS_DB='13'`）：
   - `python -m scripts.smoke_p5_05b > logs/05b-smoke.log 2>&1`
4. Lint 与文档目录校验：
   - `ruff check backend/copilot backend/tests/test_copilot_p5_ticket05b.py scripts/smoke_p5_05b.py > logs/05b-lint.log 2>&1`
   - `node scripts/sync-doc-toc.mjs > logs/05b-docs.log 2>&1`
5. 全部通过后在 `feat/p5-05b-research-evidence` 分支提交干净的 git commit。
