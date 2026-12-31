# 05-ai-web-search-adapter — 独立只读审查结论（Wave 2C）

- **结论**：`APPROVED`（一次通过，0 项 P0 阻塞）
- **开发角色**：`codex/gpt-6.3-astra (high)`（热缓存续接 Wave 2B 线程，仅 6m23s）
- **独立只读审查角色**：`antigravity/gemini-helium (high)`
- **前置确定性门禁**：`ruff=0`、`py_compile=0`、112 项定向单测（含 9 项迁移与主动提醒 PDF 回归）全绿、`sync-doc-toc=0`、零 `requests`/Bing/anti-SSRF 残留、保护文件零越界。

## 审查摘要

- **P0（阻塞）**：无。
  - 双 AI 搜索适配器严格遵守 `COPILOT_SEARCH_PROVIDER=auto|tavily|bocha`（`auto` 优先 Tavily，缺密钥/异常/超时/超限/空结果自动降级博查），无密钥日志泄露，`deadline_scope` + 8 MiB 流式上限完备。
  - 主聊新增只读通用工具 `web_search`，未配密钥优雅返回 `NO_EVIDENCE`，与 `tool_registry`、`guardrails`、`agent` 兼容。
  - `disclosures.py` 全部改用 `httpx`，`download_pdf` 严守 HTTPS 巨潮静态域名与 32 MB 流式上限，保留 `download()` 转调兼容 `proactive.py`。
  - Wave 2B 两项遗留（`TimeoutError` 透传 + 旧快照回退、6 处测试迁移断言升至 `011`）均已核验通过。
- **P1（非阻塞，留作后续优化参考）**：
  - `disclosures.py:cninfo()` 多页查询可加外层 `deadline_scope(cap)` 统一收束整次拉取总耗时。
  - `public_web.py:_published()` 可扩展 RFC 2822 日期解析，`COPILOT_COMPANY_DOMAINS` 可 `.lstrip(".")`。
  - `research_sources.py` `collect(WEB)` 既有 9 词过滤待 Wave 3 研究图重构时一并移除。
