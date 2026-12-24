# Ticket 05B 独立复核报告（Gemini Neon High 只读审查）

- **审查模型**：`antigravity / gemini-4-neon`（`thought_level=high`，独立只读审查）
- **审查对象**：工作树 `E:\stockagent\stock-p5-05B`，分支 `feat/p5-05b-research-evidence`
- **一审结论**（基线提交 `3fc4cb4`）：`BLOCKING`（2 High / 4 Medium / 1 Low）
- **二审独立复核结论**（全新只读线程，HEAD `64ffc3a` → `d657d5b` 定向复核）：**`APPROVED`**（0 High / 0 Medium / 1 可选非阻塞 Low；全量 365 项后端回归暴露的 `public_facts()` 非 dict 条目回归经 `d657d5b` 修复并通过 65 项实库回归与定向复核，0 新增缺陷）

## 一审发现与二审闭环

| 级别 | 位置 | 一审问题 | 二审验证结论 |
| --- | --- | --- | --- |
| High | `evidence.py:61`, `agent.py:559-566`, `mcp_server.py:105` | 主聊 `publish_text()` 丢弃公告/快讯/简报有效事实，且 `citation["published_at"]` 截断为 `YYYY-MM-DD` 误拒当日带时间戳财报 | 已关闭：`public_facts()` 携带结构化元数据与 `_supports`/`_tool`/`_symbol`，支持公告/快讯（含仅公司名）/简报正常发布并拦截目录占位、错引与未核验数字；`mcp_server.py` 保留精确上海时间戳与精度，卡片出站剥离内部键 |
| High | `research_sources.py:143,217-220`, `financials.py:118` | `valuation_date` 缺上海时区与 15:00 收盘截点，盘中暴露当日收盘 PE/PB；冷启动 `FINANCE` 白扣同步预算 | 已关闭：`visible_valuation()` 统一按 `Asia/Shanghai` 15:00 守卫 `metrics[]`/`verified_metric`/`latest`/`financial()`；移除冷启动无效同步预扣 |
| Medium | `docs/DATABASE.md:62` | `brief.py` 已升级 `brief:eod:v3`，但 `DATABASE.md` 仍写 `brief:eod:v2` | 已关闭：更新为 `brief:eod:v3:{trade_date}:{version}:{symbols}` 并执行 `sync-doc-toc.mjs` |
| Medium | `public_web.py:55-62,130` | 3xx 缺 `Location` 抛 `KeyError`、`content-encoding` 区分大小写、非 ISO `<meta>` 日期抛未捕获异常 | 已关闭：缺 `Location` 抛 `ValueError("missing_location")`、编码头转小写、非 ISO 日期安全降级为 `unknown` |
| Medium | `akshare_worker.py:151-163` | `cninfo()` 失败后的 AKShare 回退缺少内层异常保护 | 已关闭：独立 `try/except Exception` 保护，双失败安全降级 |
| Medium | `009_research_sources.sql:62-63`, `disclosures.py:67-68,239` | 旧巨潮迁移目录硬编码 `date_only`、`record()` 判零点未转上海时区、`original()` 用本地 `date.today()` | 已关闭：三处统一按 `Asia/Shanghai` 判定精度与当前时间 |
| Low | `deadline.py:22`, `agent.py:1228`, `research_sources.py:206` | `post_json()` 硬编码 10s、`visible_ttft_ms` 遗漏日常问候、`volume IS NULL` 抛 `TypeError` | 已关闭：`post_json(cap)` 尊重调用方超时、全路径记录 `visible_ttft_ms`、`mean_volume` 过滤空值 |

## 二审遗留非阻塞项

| 级别 | 位置 | 说明 |
| --- | --- | --- |
| Low（非阻塞） | `backend/copilot/public_web.py:136-145` | 正文非 ISO 中文日期正则分支在移除前置格式转换后统一按保守失败封闭降级为 `published_precision="unknown"`，无安全或时点泄露风险，后续可按需补零规整解析 |

## 核心边界复核结论

1. **严禁边界**：`001`–`008` 历史迁移、`frontend/`、`docs/ORCHESTRATOR.md` 全程零改动；未在主 Agent `mcp_server.py` 注册 05D 工具；无第二套调度器、`PostgresSaver`、OCR 或无头浏览器；`PyMuPDF` 严格隔离于 `pdf_worker.py` 独立子进程。
2. **版本、时点与安全**：全部新增表采用 `copilot_uuidv7()`；`announcement_document` 不可变与 `document_id` 作用域重建保护旧报告原页；下载接口校验报告归属与引用并加 `nosniff`/`no-store`/`attachment` 头；`financial_metric_revision` 保留 `A→B→A` 变更链；统一 `as_of`（删除 `historical` 分叉）且 `continue` 继承父报告截点；`public_web.py` 禁自动跳转、逐跳公网 IP 校验 + IP Pinning + 原域名 SNI；`deadline.py` 整体墙钟截止无向上凑整。
3. **发布零泄露与治理同步**：主聊三出口收口，金融回合先 `finalize_chat_run` 落库再发标准 `token → card → done`；40 题离线评测全绿（40/40、依据率/召回 11/11、误拒 0/11）；`AGENTS.md`（40 行 `<= 60`）、`STATE.md`（34 行 `<= 100`）、`ENGINEERING.md`、`DATABASE.md`、`HANDOFF.md` 与 `05B-SUMMARY.md` 同步齐全。
