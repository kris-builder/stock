# Wave 2C · 联网搜索与公告 HTTP 统一

按协调者授权在 `refactor/w2b-storage-financials` 续作，父提交 `d430e1d`。票据 05 的确定性门禁全部通过。真实第三方搜索和巨潮下载仍待验证。

## 变更摘要

- 主聊新增只读工具 `web_search`。默认取 5 条，工具接受 1–20 条。未配置可用密钥时返回带中文提示的 `NO_EVIDENCE`。研究用标的名称拼接真实问题，延续标的、发布时间和原有研究关键词过滤。未调整主图或其他研究路由。
- `COPILOT_SEARCH_PROVIDER` 默认 `auto`。优先 Tavily，缺密钥、请求异常、超时或无可用条目时尝试博查。显式指定 `tavily` 或 `bocha` 只用该来源。密钥分别为 `TAVILY_API_KEY` 和 `BOCHA_API_KEY`，端点可用 `TAVILY_API_URL` 和 `BOCHA_API_URL` 覆盖。
- 按 [Tavily 搜索接口](https://docs.tavily.com/documentation/api-reference/endpoint/search) 和 [博查开放平台](https://open.bochaai.com/) 归一化结果。Tavily 额外请求发布时间字段，缺失时保留未知。按域名优先级、URL 和正文去重，摘要最多 4000 字符。只读取服务商返回的内容，结果链接仅作引用。每次请求使用外部调用时限、上层剩余预算和 8 MiB 响应上限。
- 公告目录和 PDF 下载统一用 `httpx`。PDF 只允许巨潮静态站 HTTPS，禁止重定向，默认上限 32,000,000 字节。保留 `disclosures.download` 转调 `download_pdf`，兼容主动提醒和已有原文读取。
- Wave 2B 审查遗留已处理。财报刷新遇到 `TimeoutError` 向上抛出，其余已处理的回源失败在有旧快照时继续用旧数据。6 个测试文件的迁移预期已覆盖 011。另按授权更新工具注册表示例和 Wave 3 工具列表、轮次工具数断言。

## 测试结果

| 验证 | 结果 | 本地日志 |
| --- | --- | --- |
| 旧抓取标识与 requests 扫描，受保护路径差异 | 扫描零匹配，退出 1。保护文件零差异 | `logs/w2c-scan.log`、`logs/w2c-protected.log` |
| 票据指定 py_compile、Ruff、文档目录 | 全部通过 | `logs/w2c-compile.log`、`logs/w2c-ruff.log`、`logs/w2c-docs.log` |
| 双提供商、工具契约、异常降级、体积及超时、公告请求、财报异常回退 | 86 项通过，外部请求使用 MockTransport | `logs/w2c-search.log` |
| 05B 原文、表元、时限兼容性 | 3 项通过 | `logs/w2c-compat.log` |
| 临时 PostgreSQL 16 + pgvector，9 项迁移、2 项主聊工具、主动提醒 PDF、财报冷启动、原文复用 | 14 项通过 | `logs/w2c-pg.log` |
| Wave 2B 本地存储回归 | 9 项通过 | `logs/w2c-storage.log` |

共 112 项定向测试通过。未运行全量后端测试。未改前端、迁移、三个通用 RAG 文件和 agent.py。

## 真实服务与剩余风险

- 在当前环境以 300750.SZ 宁德时代 2024 年报研发投入为问题调用主聊工具。未配置搜索密钥，得到 `NO_EVIDENCE` 和 0 条结果。双提供商实网请求及付费额度行为未验证。
- 查询 2025-03-14 至 2025-03-17 的巨潮目录，0.922 秒后收到 HTTP 555。直接请求[2025-03-15 发布的年报 PDF](https://static.cninfo.com.cn/finalpage/2025-03-15/1222806982.PDF) 也返回 HTTP 555，耗时 0.703 秒。未取得真实目录条数和 PDF 页数。见 `logs/w2c-real.log`。
- 本票只授权研究端透传真实问题。既有 `collect(WEB)` 关键词筛选仍可能过滤长尾问题的结果。主聊通用工具不受这一筛选限制。
- Wave 2C 仍需协调者安排独立复审、同步长期约束及远程 CI。未推送或合并。
