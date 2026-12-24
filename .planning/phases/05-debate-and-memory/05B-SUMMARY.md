# 05B 公告原件与金融事实发布

基线为 PR #29 合并提交 a0996d0，分支 feat/p5-05b-research-evidence。2026-12-24 北京时间本地验证。用户批准四行签字卡后先写失败测试。执行单 05B-BRIEF.md 为派工时工作树已有文件，随票保留。

## 修改文件

| 位置 | 职责 |
| --- | --- |
| backend/copilot/migrations/009_research_sources.sql、disclosures.py、pdf_worker.py、announcements.py、akshare_worker.py、market_intel.py | 巨潮附件元数据、不可变原件、物理页和原表、分版本索引 |
| public_web.py、deadline.py、research_budget.py、sources.py、backend/market/sources.py、market.py、embeddings.py、reranker.py | 可选 bing / searxng，公网固定 IP、SNI、剩余时间和下载上限 |
| research.py、research_graph.py、research_sources.py、api.py | 冻结权限、续研继承、逐题缺口、快照重建、报告归属校验后下载归档 |
| financial_source.py、financials.py、brief.py、mcp_server.py、agent.py、evidence.py | 观察版本、披露时点、确定性财务计算、发布与重放 |
| research_eval.py、evals/golden_05b.json、scripts/smoke_p5_05b.py、backend/tests/test_copilot_p4_wave1–3、p5_ticket01r/03b/04/05a/05b | 离线重放、真实数据核验、旧迁移序列及发布契约回归 |
| pyproject.toml、docs/DATABASE.md、STATE.md、HANDOFF.md | 依赖与包数据、数据库和阶段基线 |
| announcement_chunks、artifacts、breakdown、catalog、chat_store、guardrails、memory_store、service、watchlist 等 | 按全目录 Ruff 0.17.8 结果整理既有导入、时区写法、闭包绑定及类型异常处理。没有禁用检查 |

## 实测记录

以下命令在独立工作树执行，长输出均在 logs/。本地 PostgreSQL 16.16 + pgvector 1.0.0 独立 schema，双 Redis。常规回归 DB 11，重跑 DB 9，05A 单跑 DB 10，Wave 3 DB 12，冒烟 DB 13。

| 命令 | 退出码与证据 |
| --- | --- |
| python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py | 首次 2，缺 evidence 模块，red.log。最终 0，27 passed，05b-test.log |
| python -m pytest -q backend/tests/test_copilot_p5_ticket05a.py -k migrations | 0，3 passed，migration.log |
| python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py backend/tests/test_copilot_p5_ticket05a.py backend/tests/test_copilot_p5_ticket04.py backend/tests/test_copilot_p4_wave1.py backend/tests/test_copilot_p4_wave2.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket03b.py | 首轮 1，117 通过 4 失败，reg-first.log。修正旧分片、交接、返回字段断言后，第二轮 1，123 通过 1 失败，reg-second.log。调整 NUMERIC 断言后 0，124 passed，05b-reg.log。追加用例后同命令退出 0，128 passed，05b-final-reg.log，241.60 秒。此批启动后又新增 7 项时点和口径用例，已分别重跑 05B、05A、Wave 3，计数不累加 |
| python -m pytest -q backend/tests/test_copilot_p5_ticket05a.py | 0，27 passed，05a-final.log |
| python -m pytest -q backend/tests/test_copilot_p4_wave3.py | 0，15 passed，wave3.log。覆盖无工具问候提前发送、金融草稿拦截、简报缓存 |
| python -m backend.copilot.research_eval --dataset backend/copilot/evals/golden_05b.json | 0，05b-eval.log |
| COPILOT_PUBLIC_DNS=google 下 python -m scripts.smoke_p5_05b | 0，05b-smoke.log。系统 DNS 返回 198.18 保留地址，改用显式公共解析，仍逐跳校验目标 |
| ruff check backend/copilot backend/tests/test_copilot_p5_ticket05b.py scripts/smoke_p5_05b.py | 0，05b-lint.log |
| node scripts/sync-doc-toc.mjs | 0，05b-docs.log。脚本自动遍历 docs，包含协调手册，未手动打开其正文或修改该文件 |

空库冒烟创建 smoke05b_2f1b3395c5024b2ba0e553e134b12c7c，001 至 009 共 10 个脚本含 007b。test_upgrade_versions 先执行至 008，插入旧巨潮占位，迁移仅应用 009，核对 SQL 目录、日期精度与占位分类。同 URL 两版本保留原块，财务 1→1→2→1 留三条，截止前无倒造记录。

## 人工核对和真实链路

- [宁德时代 2024 年年度报告全文](https://static.cninfo.com.cn/finalpage/2025-03-15/1222806982.PDF#page=122)，300750.SZ。巨潮同步 91 条，公告 1222806982，披露 2025-03-15 上海零点按日期处理。计划截止 2025-04-16 15:00，确认、领取、取证、报告回读 14.657 秒。证券目录用固定 Listing，巨潮目录和原件均为实网。
- 阅读 PDF 渲染页 logs/header.png、logs/p123.png。第 122 页表头为合并现金流量表，单位千元，第 123 页经营活动产生的现金流量净额，2024 年度 96,990,345，2023 年度 92,826,124。第 124 页母公司同名行不取。原始表存在空列，按表头与数字水平位置、行名和年度配对。物理页 123，文本段 48。
- 229 页，2,070,073 字节，目标相关页识别 19 个表格区域。document_id 01a2a5dc-c4ba-7b75-890b-6acd58c9bcbf，归档下载 SHA-256 b4f1713d7b821eb076c102711d177fe942ccc2bc8dd171ae5d7a95799a65b0ad 与原件相同。GET /api/copilot/research/reports/{id}/documents/{document_id} 校验报告归属和引用。续研继承 07:00 UTC。
- Bing 公开模板检索 10 条线索，0.813 秒。另取[宁德时代官网财报发布页](https://www.catl.com/news/8319.html)，2025-03-14，339 字符，2.203 秒。官网原页按已知链接单独验证，未声称它来自这 10 条搜索结果。
- FastAPI TestClient 真实 SSE + PG + 双 Redis。可控模型替身跨片声称营收增长 37%，4 个事件，0.125 秒，拒答正文与数据库和历史接口逐字相同。未调用真实付费模型，未通过外部反向代理。

## 离线评测

40 题，结构化主张与证据快照、拒答案例和普通对话。依据率 11/11，引用有链接和定位 11/11，应答事实召回 11/11，有证误拒 0/11，答或拒决策准确率 40/40。失败列表为空，模型、Token、美元均 0，P50 0.0081 ms，P95 0.0304 ms。分母零输出 N/A。指标衡量本地夹具与守卫，未测开放问答正确率、链接在线可用率或模型生成质量。

## 原版源码差异自查

| 对标上游 | 本票差异 |
| --- | --- |
| DeerFlow searxng_client.py L129–148 | 借鉴 q、format=json、管理员端点。只发证券目录和公开主题，增加 Bing，摘要不支持事实 |
| DeerFlow url_safety.py L125–171、personal_network.py L13–64 | 参考公网地址检查和连接固定，改用同步 httpx、逐跳检查、限制字节与总时限，拒绝压缩响应 |
| DeerFlow fetch_signals.py L134–158 | 记录静态页面失败信号。无浏览器升级，不执行页面指令 |
| Pi packages/agent/src/agent-loop.ts L441–457 | 上游发送中间 message_update。本地工具进度保留，未决草稿仅内部消费，金融终态事务提交后分句发送 |

上游源码从 bytedance/deer-flow 和 earendil-works/pi 的 main 取至 logs，未复制仓库。独立只读审查提出的版本、发行人、发布重建、媒体权限、季度与期间、网页时间问题已修正并经静态复核。正式异构验收文件由协调方另行安排。

## 剩余边界

- 现金流单元格定位覆盖有明确合并表头、单位、年度和同页或下一页行的文本年报，其他口径、扫描件和复杂跨页降级。原始 PDF 完整留存，结构化表格仅提取目标相关页。首次官方原件依赖法定披露与发行人校验，无法证明本地首次抓取以前同 URL 从未替换。
- 搜索默认关闭。SearXNG 未联真实实例。只识别明确发布日期、发布元数据及已核实的官网模板。去重按规范化摘录，矛盾按方向词和现金流对照，未做语义级事实裁决。没有 OCR 或浏览器。系统同步 DNS 与第三方库阻塞不保证可抢占。
- 金融回复保守重建，解释和假设无可靠输入则为空。工具未决时不发草稿，明确无工具的短问候可提前发送，其余按最终内容分句。自由文本识别仍可能漏检或误拒。可见首字耗时记录在提交前，未含客户端网络延时。未运行全仓 CI，无推送或合并。

## 一审返修验证记录（2026-12-24）

针对独立只读一审全部 7 项发现（2 High / 4 Medium / 1 Low）完成修复并核验闭合：
- 主聊工具事实发布与精度：`evidence.py` 新增 `public_facts()`，`publish_text()` 支持来源元数据与公司名匹配，放行合法公告/快讯/简报事实并继续拦截无证据、错标与目录占位声明；`mcp_server.py` / `agent.py` 保留精确 `published_at` 与 `published_precision`，`brief.py` 补 `published_instant`。
- 盘中估值与冷启动预算：`financials.py` 新增 `visible_valuation()` 并在 `Financials.read()` 与 `research_sources.financial()` 统一按 `Asia/Shanghai` 15:00 口径隔离当日收盘 PE/PB；`research_sources.collect(FINANCE)` 移除历史缺版本时的无效同步预扣。
- 边界与文档同步：更新 `docs/DATABASE.md:62` 为 `brief:eod:v3:{trade_date}:{version}:{symbols}`；`public_web.py` 补齐缺失 `Location`、大小写不敏感 `Content-Encoding` 与非 ISO 日期降级；`akshare_worker.py` 为 AKShare 回退加独立异常保护；`009_research_sources.sql` 与 `disclosures.py` 修正上海时区零点精度与当日历史截点复用；`deadline.py` 支持 `cap`，`agent.py` 全路径记录 `visible_ttft_ms`，`research_sources.py` 保护 `volume IS NULL`。

| 验证命令 | 退出码与结果 | 日志 |
| --- | --- | --- |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py` | 0，48 passed（21.35s，真实 PG + 双 Redis DB 11） | `logs/05b-only.log` |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py ... test_copilot_p5_ticket03b.py`（8 套件全量定向回归） | 0，171 passed（257.19s，真实 PG + 双 Redis DB 11） | `logs/05b-fix-reg.log` |
| `python -m backend.copilot.research_eval --dataset backend/copilot/evals/golden_05b.json` | 0，40/40（依据率 11/11、引用可定位 11/11、召回 11/11、误拒 0/11、failures=0） | `logs/05b-fix-eval.log` |
| `ruff check backend/copilot backend/tests/test_copilot_p5_ticket05b.py scripts/smoke_p5_05b.py` | 0，All checks passed | `logs/05b-fix-lint.log` |
| `node scripts/sync-doc-toc.mjs` | 0，`docs/ORCHESTRATOR.md` 保持未修改 | `logs/05b-fix-docs.log` |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket02.py backend/tests/test_copilot_p5_ticket05b.py` + `ruff check` | 0，65 passed（52.19s）+ All checks passed；修复 `public_facts()` 遇到非 dict `items`/`citations` 报错（全量 365 项后端测试覆盖闭合） | `logs/05b-t02-fix.log`、`logs/05b-t02-lint.log` |
