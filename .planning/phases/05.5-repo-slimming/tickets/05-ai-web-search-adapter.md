# 05-ai-web-search-adapter — 博查/Tavily 双 AI 搜索适配器（Tavily 优先降级博查）与统一 httpx（Wave 2C）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`
- **关联文档**：`docs/ARCHITECTURE.md`、`.planning/backlog/ticket05b-public-web-simplification.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`04-three-layer-storage-and-financials-fix`（Wave 2B）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`
- `backend/copilot/public_web.py`、`backend/copilot/disclosures.py`、`backend/copilot/deadline.py`
- `backend/copilot/research_sources.py`（仅读 `collect(WEB)` 节）、`backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`
- `backend/tests/test_copilot_p5_ticket05b.py`（仅读 `public_web` 相关测试）

## 修改范围与负边界

- **分支**：`refactor/w2c-ai-search`
- **允许修改/新增的文件**：
  - 修改 `backend/copilot/public_web.py`、`backend/copilot/disclosures.py`、`backend/copilot/research_sources.py`（仅 `collect(WEB)` 传真实查询词）、`backend/copilot/tool_registry.py`、`backend/copilot/mcp_server.py`（新增通用 `web_search` 只读工具供主聊按需调用）
  - 新增 `backend/tests/test_copilot_public_web.py`；同步清理 `backend/tests/test_copilot_p5_ticket05b.py` 中废弃的 Bing/anti-SSRF/`parse_page` 测试
- **严禁触碰（负边界）**：
  - 严禁修改 `frontend/`、`backend/copilot/migrations/*.sql`、`backend/copilot/embeddings.py`、`backend/copilot/reranker.py`、`backend/copilot/announcement_chunks.py`、`backend/copilot/agent.py`（仅通过 `tool_registry` 自动暴露工具，不改图结构）
  - 严禁新增重型第三方搜索 SDK（仅用已安装的 `httpx`）
  - 严禁在代码中硬编码任何真实 API Key 或输出密钥到日志
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **重写 `backend/copilot/public_web.py` 为 ~80 行极简 `httpx` 双 AI 搜索适配器（已拍板：优先 Tavily，自动降级博查）**：
   - 删除 Bing HTML 抓取、`catl.com` CSS 日期特判、`{code} {name} 年报` 硬编码查询词、`BeautifulSoup` 网页解析与逐跳 DNS/SNI/禁用 gzip 防 SSRF 栈（`public_ip`、`resolve`、`parse_page`、`fetch_page`、`download`）。
   - 环境变量配置：
     - `COPILOT_SEARCH_PROVIDER`：`"auto"`（默认）| `"tavily"` | `"bocha"`
     - `TAVILY_API_KEY`（端点 `TAVILY_API_URL`，默认 `https://api.tavily.com/search`）
     - `BOCHA_API_KEY`（端点 `BOCHA_API_URL`，默认 `https://api.bochaai.com/v1/web-search`）
   - 路由与降级规则（用户已拍板）：
     - `"tavily"`：仅调用 Tavily；
     - `"bocha"`：仅调用博查；
     - `"auto"`（默认）：**优先 Tavily**（若配了 `TAVILY_API_KEY`）；当 Tavily 未配置、超时、HTTP 异常或返回 0 条可用结果时，**自动无缝降级到博查**（若配了 `BOCHA_API_KEY`）；两者均未配置时抛 `ValueError("public_web_search_unconfigured")`。
   - 调用约束：
     - 统一使用 `httpx` + `deadline.post_json` / `remaining(timeout_for("external"))` 控制超时与 8MB 响应体积上限。
     - Tavily 请求体：`{"api_key": key, "query": query, "max_results": limit, "search_depth": "basic", "include_raw_content": False}`（或兼容 Bearer Header + body `api_key`，按官方 `/search` JSON 契约，结果取 `results[].{title,url,content,published_date}`）。
     - 博查请求体：Bearer `Authorization: Bearer <key>`，POST `{"query": query, "summary": True, "count": limit}`，结果取 `data.webPages.value[].{name,url,summary,snippet,datePublished}`。
     - 统一归一化每条结果为：`document_id`（UUID）、`title`、`requested_url`、`final_url`、`source_url`、`source_domain`、`source_name`、`excerpt`（优先摘要/正文，截断至 `<= 4000` 字符）、`published_at`（解析可识别 ISO/日期时间，无则 `None`）、`published_precision`（`"timestamp"` / `"date_only"` / `"unknown"`）、`retrieved_at`、`source_category="public_web"`、`content_kind="web_page"`、`provider`（`"tavily"` / `"bocha"`）。
     - 按 URL 与正文去重并按权威域名轻度排序（交易所/巨潮/官网优先）。
   - 提供两个入口：
     - `search_web(query: str, *, limit: int = 5, provider: str | None = None) -> dict[str, Any]`（通用自由查询，供主聊工具与研究复用，返回 `{"status": "OK"|"NO_EVIDENCE", "provider": ..., "query": ..., "as_of": ..., "items": [...]}`）。
     - `web_items(db, listing, fetch, end, *, query: str | None = None) -> list[dict[str, Any]]`（兼容 `research_sources.py`，查询词由 `listing.name` + 真实问题 `query` 组成，不再硬编码 `年报`，内存去重不写表）。
2. **注册通用只读工具 `web_search`（泛化能力核心）**：
   - 在 `tool_registry.py` 新增只读工具 `web_search(query: str, limit: int = 5)`（中文标签 `"正在联网检索公开资料..."`，加入 `READ_ONLY_TOOLS`），在 `CopilotToolbox` 增加 `web_search` 执行分发（未配置 Key 时返回结构化 `NO_EVIDENCE` + 友好提示，不崩溃）。
   - 同步 `research_sources.py` `collect(WEB)` 把真实问题 `q` 透传给 `web_items(..., query=q)`。
3. **统一 `disclosures.py` 的 HTTP 调用到 `httpx`（彻底告别 `requests`）**：
   - `disclosures.py:cninfo(...)` 改用 `httpx.Client` + `remaining(timeout_for("external"))`，删除 `import requests`。
   - `disclosures.py` 新增轻量 ~15 行 `download_pdf(url: str, *, max_bytes: int = ...)`，用 `httpx` 流式下载 + `remaining(timeout_for("pdf"))` + 体积上限（保留 `https://static.cninfo.com.cn` 校验，去掉原 `public_web.download` 依赖）。
4. **测试覆盖与清理**：
   - 新增 `backend/tests/test_copilot_public_web.py`（全 MockTransport，无需外网）：覆盖 Tavily 正常返回、Tavily 500/超时自动降级博查、Tavily 空结果降级博查、仅配博查 Key 自动走博查、强制指定 provider、双方均未配 Key 报错、`deadline.py` 超时约束、`web_search` 工具调用、`disclosures.cninfo` 与 `download_pdf` 的 `httpx` 行为。
   - 清理 `backend/tests/test_copilot_p5_ticket05b.py` 中已废弃的 `public_ip` / `parse_page` / `test_redirect_revalidates` / `test_review_http` / `test_repost_and_conflict` 旧抓取测试。
5. **交付总结**：写入 `.planning/phases/05.5-repo-slimming/05-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零旧抓取/requests 残留核查：`rg -i "import requests|cn\.bing\.com|catl\.com|mc_e3s1|public_ip|sni_hostname" backend/copilot/`（零匹配）
2. 语法与 Lint：
   - `python -m py_compile backend/copilot/public_web.py backend/copilot/disclosures.py backend/copilot/research_sources.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/tests/test_copilot_public_web.py backend/tests/test_copilot_p5_ticket05b.py`
   - `ruff check backend/copilot/public_web.py backend/copilot/disclosures.py backend/copilot/research_sources.py backend/copilot/tool_registry.py backend/copilot/mcp_server.py backend/tests/test_copilot_public_web.py`
3. 秒级定向测试（严禁跑全量 `pytest`）：
   - `python -m pytest -q backend/tests/test_copilot_public_web.py backend/tests/test_copilot_tool_registry.py > logs/w2c-search.log 2>&1`
   - `python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py -k "test_original or test_table or test_deadline" > logs/w2c-compat.log 2>&1`
4. 文档门禁：`node scripts/sync-doc-toc.mjs --check > logs/w2c-docs.log 2>&1`

## Acceptance criteria

- [ ] `public_web.py` 收敛为极简 `httpx` 双适配器，支持 `COPILOT_SEARCH_PROVIDER=auto|tavily|bocha` 且 `auto` 严格按 Tavily 优先 -> 博查降级运行。
- [ ] `web_search` 已注册为通用只读工具；`research_sources.py` 不再硬编码 `{code} {name} 年报`。
- [ ] `disclosures.py` 全部改用 `httpx` 与 `deadline.py` 超时，`backend/copilot/` 零 `requests` 调用。
