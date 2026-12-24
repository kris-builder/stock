# 05C 独立代码与契约审查报告（05C-VERIFICATION）

- **审查对象**：Ticket 05C（`E:\stockagent\stock-p5-05C`，分支 `feat/p5-05c-stock-research-workbench`，基线 `main..HEAD`，提交 `f9e7d50`）
- **审查方式**：独立、严格只读审查（逐文件核对 `git diff main..HEAD` 与后端 `api.py` / `research.py` / `research_budget.py` / `research_graph.py` / `research_sources.py` / `tasks.py` / `disclosures.py` / `pdf_worker.py` / `public_web.py` 真实契约及本地日志）
- **审查结论**：**`PASS WITH MERGE CHECKLIST`**（阻塞项 **0**，非阻塞低级建议 **3**）

## 一、交付边界与静态核查

| 核查项 | 核实结果 | 证据 |
| --- | --- | --- |
| 零后端 / 零迁移 / 零 npm / 零端口改动 | 通过 | `git diff --name-status main..HEAD` 仅含 18 个前端与 `.planning` 文件；`backend/`、`package.json`、`package-lock.json`、`vite.config.ts`（默认端口仍为 `15173`）零变更 |
| 禁用模式扫描 | 通过 | `dangerouslySetInnerHTML`、`setInterval`、`innerHTML`、`outerHTML`、`eval(` 在新增与改动前端文件中均为 0 命中 |
| 文档与热记忆同步 | 通过 | `.planning/STATE.md` 共 34 行（`<= 100`），已同步 05B PR #30 合入与 05C 前端约束；`HANDOFF.md` 已同步 05B PR #30 与 05C 状态；`STATE.md` / `HANDOFF.md` / `05C-SUMMARY.md` 均为无 BOM UTF-8 |
| 实测日志与交付核对 | 通过 | `logs/05c-test.log` 5 文件 76/76 通过；`logs/05c-typecheck.log` `tsc --noEmit` 通过；`logs/05c-build.log` 构建通过；`logs/05c-db.log` 核实 6 条 `succeeded` / `complete` 报告、0 行 `chat_entry`、229 页 2,070,073 字节 PDF 与 SHA-256 一致；`logs/05c-pdf.log` 核实第 122/123 页定位 |

## 二、前后端 HTTP 契约逐项交叉核对

| 前端调用（`copilot-api.ts` / 视图组件） | 后端实现（`api.py` / `research.py`） | 核对结果 |
| --- | --- | --- |
| `GET /api/copilot/symbols/search?q=...&limit=10` | `api.py:217` `q: DisplayText, limit: 1..100` | 一致 |
| `GET /api/copilot/research/plans?symbol=&page=&limit=20` | `api.py:156` `symbol, limit(1..100), page(>=1)` | 一致 |
| `GET /api/copilot/research/plans/{id}` | `api.py:161` 返回 `view(plan)` 含 `version` / `effective_budget` / `pricing` | 一致 |
| `POST /api/copilot/research/plans`（带 `Idempotency-Key`） | `api.py:185`（201）允许 `objective/questions/focus_areas/scope/budget/symbol/depth/parent_report_id/as_of`，409 `AMBIGUOUS_SYMBOL` 返回 `details.candidates` | 一致，`ApiError.details` 完整保留对象型 `details` |
| `PATCH /api/copilot/research/plans/{id}`（带 `Idempotency-Key`） | `api.py:190`（200）要求 `expected_version` + 可编辑字段，预算只降不升，409 `VERSION_CONFLICT` | 一致，前端显式传全量 `questions`/`scope` 且前置校验上限不升高 |
| `POST /api/copilot/research/plans/{id}/start` | `api.py:195`（202）要求 `set(data) == {"expected_version"}`，返回 `{task_id}` | 一致 |
| `GET /api/copilot/research/tasks?symbol=&status=&page=&limit=20` | `api.py:165` 返回 `task_id/status/stage/report_id/supplement_version/supplements/created_at` | 一致 |
| `GET /api/copilot/research/tasks/{id}` | `api.py:170` 返回 `task_id/status/stage/steps/source_count/remaining_questions/remaining/report_id/error_code/stop_reason/cancel_requested_at/supplement_version` | 一致 |
| `POST /api/copilot/research/tasks/{id}/supplements` | `api.py:210`（200）要求 `{"question"}`，终态返回 409 `TASK_ALREADY_FINISHED` | 一致 |
| `POST /api/copilot/research/tasks/{id}/cancel` | `api.py:200`（200）要求空对象 `{}` | 一致 |
| `POST /api/copilot/research/tasks/{id}/retry` | `api.py:205`（202）要求空对象 `{}`，返回新 `{task_id}`，409 `NOT_FAILED` / `BUDGET_EXHAUSTED` | 一致 |
| `GET /api/copilot/research/reports?symbol=&from_date=&to_date=&page=&limit=20` | `api.py:173`（同标的分支匹配使用 `limit=100`，符合 `le=100`） | 一致 |
| `GET /api/copilot/research/reports/{id}` | `api.py:178` 返回报告正文与 `sections` | 一致 |
| `GET /api/copilot/research/reports/{id}/documents/{document_id}` | `api.py:182` 校验 `document_id && cell`，返回 `application/pdf` 或 404 | 一致 |
| `POST /api/copilot/research/reports/{id}/continue` | `api.py:215`（201）允许 `editable + {symbol, depth, as_of}`，禁止额外字段（如 `section`）；省略 `as_of` 继承父版微秒级时点 | 一致 |

## 三、六大专项审计结论

1. **公开网页显式授权与防重复跑轮**：通过。`copilot-research-editor.tsx` 在新建（L76）、另存（L72）、续研（L76）、PATCH（L103/L129）四路径均显式提交非空 `scope`，`public_web_search` 默认关闭；清空来源阻断提交；恢复已含网页授权的草案在列表（`copilot-stock-research.tsx:231`）与编辑器（`copilot-research-editor.tsx:293`）均高亮提醒；勾选后明确区分“允许”与“已查阅”且不暗改问题；四套研究方向预设（`copilot-research-editor.tsx:243`）仅更新 `objective` 与 `questions`，不写入 `focus_areas`。
2. **章节续研契约**：通过。`POST /research/reports/{id}/continue` 请求体严禁携带 `section`；默认沿用父版截止时点时省略 `as_of` 实现无损继承，切换新时点显式传 `+08:00`；`followQuestion`（`copilot-research-model.ts:270-285`）基于结构化原表字段或原用户问题生成自包含可编辑问题，未拼接外部原文作为提示词指令。
3. **版本对照规则**：通过。`compareReports`（`copilot-research-model.ts:207-268`）不使用 `fact_id` 差集；原表事实按 `(symbol, report_period ?? cell.period, table, row, columns, unit)` 严格配对并直接比较原值；纯文本事实按规范化文本配对，无法可靠配对退回双栏原文并排；`source` 签名忽略 `evidence_id` 变动并将“来源更新”与“结论变化”拆分；已删除未决问题标“本版未覆盖”，仅同题获 `answered` 标“缺口已解决”；`facts()` 合并去重并保留 `id="key_findings"` 锚点；同标的分支满 100 份显式声明匹配边界；报告未编造 `v1/v2` 连续版本号。
4. **并发、轮询、取消与主聊保护**：通过。`useTaskMonitor`（`copilot-research-monitor.ts`）采用链式 `setTimeout` 单协调器（聚焦 2000ms、后台 5000ms、断线退避上限 15000ms、`online`/`focus` 刷新），无重叠轮询；聚焦查询以 `AbortController` + `generation` 序号 + `task_id` 三重防迟到响应；多任务终态通知按 `(task_id, status)` 去重；`cancel` 不乐观标终态，服从服务端 `status`（取消后绝不渲染报告入口，发布胜出则正常拉取报告）；`retry` 切换至新 `task_id`；补充超时先经列表对账 `supplement_version` 与 `supplements` 再允许手动按原幂等键重试；`409 VERSION_CONFLICT` 保留本地输入并展示字段级双版对照；`Workbench` 保持 `ResearchPage` 挂载（`hidden` 切换），切页不中止在途主聊 SSE，全程零 `/chat/stream` 伪造。
5. **安全渲染与呈现边界**：通过。外部文本全部由 React 文本节点渲染；外链经 `external()` 严格放行 `http:`/`https:` 并附 `rel="noopener noreferrer"`；`/api/copilot/market/bars/...` 呈现为“站内行情凭证 · 只读”；PDF 下载严格以 `cell && document_id` 门控且 404 保留引用卡片；彻底屏蔽 `progress` 百分比，隐藏 `content_sha256`、`branch_id` 与裸英文内部枚举；`interpretations`/`hypotheses` 为空显式显示“本版未提供”；底部固定合规免责声明。
6. **测试真实性**：通过。`copilot-stock-research.test.tsx` 21 项边界测试 + `copilot.test.tsx` 导航与流式切页测试均针对真实请求体、请求头（`Idempotency-Key`）、状态机竞态、XSS 载荷与 DOM 断言，非浅层 happy path；`afterEach` 对每条用例强制断言未触发 `/chat/stream`。

## 四、非阻塞低级观察（Non-Blocking / Low）

| Severity | file:line | rationale & exact fix |
| --- | --- | --- |
| Low | `frontend/src/copilot-research-model.ts:279` | `followQuestion` 拼接页码时读取 `ref?.page_number`，当前后端 `disclosures.py:260` 会同步填充 `page_number`，但若未来数据源仅在 `cell.page_number` 提供页码，可能出现 `第undefined页`。建议改为 `const page = ref?.page_number ?? c.page_number`，缺省时省略页码片段。 |
| Low | `frontend/src/copilot-stock-research.tsx:140` | 失败原因渲染调用 `label(t.error_code \|\| t.stop_reason, ...)`，未对 `error_code` 做小写归一化；后端 `tasks.py:432` 超时写入大写 `"TIMEOUT"`，而 `labels` 定义为小写 `timeout`，导致超时回落至通用文案而非“执行超时”。建议传 `(t.error_code \|\| t.stop_reason)?.toLowerCase()`。 |
| Low | `frontend/src/copilot-stock-research.tsx:39-44` | 补充请求超时后的对账查询 `tasks?symbol=...&limit=20`，若同一标的累计新任务超过 20 条可能导致目标任务落出首页（当前会安全停留在“重新核对”而不会盲重发）。后续如需要可按分页或后端补充任务详情回传 `supplements` 兜底。 |

## 五、合入前检查清单（Merge Checklist）

- [ ] 推送分支 `feat/p5-05c-stock-research-workbench` 并以 `--base main` 创建 PR，等待远程 CI 全绿。
- [ ] 如需在合入前顺手收口上述 3 项 Low 观察（可选，不阻塞），修改后重跑 `npm test -- --run`、`npm run typecheck`、`npm run build`。
- [ ] 经人类确认后按仓库规则合入 `main`。
