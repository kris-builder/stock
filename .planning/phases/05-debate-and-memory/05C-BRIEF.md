# Ticket 05C 定稿执行单（独立个股深度研究入口、进度恢复与版本报告阅读）

> 本执行单为人类与外部交叉审查定稿后的唯一实施基准，配合 `AGENTS.md`、`.planning/STATE.md`、`docs/specs/0006-agent-runtime-resilience.md`（L46–60）与 `.planning/phases/05-debate-and-memory/tickets/05C-stock-research-workbench.md` 一并执行。
> **严禁读取或修改 `docs/ORCHESTRATOR.md`**。

## 一、交付边界与架构拍板

- **独立工作树与分支**：`E:\stockagent\stock-p5-05C`，分支 `feat/p5-05c-stock-research-workbench`（基线 `main` `41b776b`）。
- **零后端改动、零 PG 迁移**：本票仅开发前端工作台（导航、自选快捷入口、研究视图、API 客户端、模型层与测试）并同步约定的状态文档；沿用 05A/05B 现有 `/api/copilot/research/*` 与 `/api/copilot/symbols/search` 接口，严禁修改 `backend/` 代码或数据库迁移，严禁在浏览器内执行研究逻辑，严禁新增第三方路由/状态库依赖（沿用现有 `react` / `react-dom` / `vitest` / `jsdom`）。
- **三项架构拍板**：
  1. **原生 Query Params + History API（零依赖）**：地址栏只保留一个主对象（`plan`、`task` 或 `report`，`section` 从属 `report`），显式 URL 优先；无参首页仍进主聊「投研搭子」并保持既有 `ResearchPage` 挂载不卸载（切页绝不打断在途主聊 SSE）。同标签页可用 `sessionStorage` 提示最近活跃任务，关闭重开后可通过任务列表从服务端找回；`sessionStorage` 失效/禁用时所有功能仍正常可用。
  2. **壳层统一链式轮询与多任务监视**：在 `Workbench` 顶层统一维护 `watchedTaskIds` 与轮询调度（链式 `setTimeout`，收到上次响应后再排下一次，严禁 `setInterval` 造成重叠请求）。同一任务不并发重复请求；当前聚焦活跃任务详情约 `2000ms` 轮询 `GET /research/tasks/{id}`，离开研究页或多活跃任务后台监视约 `5000ms` 单次轮询 `GET /research/tasks?limit=20`；断网指数退避（上限 `15000ms`），网络 `online` 与窗口重聚焦立即刷新；按 `task_id` 与请求序号丢弃迟到响应；终态停止轮询并按 `(task_id, terminal_status)` 去重弹出顶部非侵入式提示条（可直达报告或任务详情）。
  3. **结构化纯文本安全渲染 + 保守语义级版本对照 + 模型/视图分离**：抽离纯函数业务模型 `frontend/src/copilot-research-model.ts` 与视图组件 `frontend/src/copilot-stock-research.tsx`（不塞入既有主聊组件 `copilot-research.tsx`）。全部外部文本一律用 React 文本节点安全转义（禁 `dangerouslySetInnerHTML`、禁 raw HTML、禁 Markdown 外部图片）。

## 二、核心实施要求（已定稿，逐条落实）

### 1. 导航、入口与标的校验
- **一级入口**：`Workbench` 顶栏改为 3 项：`投研搭子` | `个股深度研究` | `我的自选与持仓`。同步更新 `frontend/src/copilot.test.tsx` 中原 2 项导航断言。
- **空自选直达**：空自选新用户首页（「投研搭子」空自选提示区与顶栏）均可直接进入「个股深度研究」搜索任意 A 股并启动研究；全程**绝不向主聊 `/chat/stream` 发送或伪造用户发言**。
- **自选快捷入口**：在 `copilot-watchlist.tsx` 的自选列表操作列及 `SymbolDetail` 头部，为 A 股（`asset_type === 'stock'`）提供「深度研究」按钮，点击切至「个股深度研究」并预填 `symbol`（与 `name`）；ETF 显示明确禁用提示（「首版仅支持 A 股个股研究」），避免触发 400。
- **标的检索与歧义处理**：复用 `GET /api/copilot/symbols/search?q=...&limit=10`（180ms 防抖），标注 `stock`（可选）与 `etf`（禁用不可选）；扩展 `copilot-api.ts` / `ApiError` 保留非数组对象型 `error.details`，当后端返回 `409 AMBIGUOUS_SYMBOL`（`details.candidates`）时直接渲染候选列表供用户点选确认。

### 2. 计划发起、明确授权、乐观锁冲突与草案恢复
- **首屏渐进披露**：发起/编辑首屏突出「标的 + 研究方向与可编辑问题列表 + 资料范围勾选 + 截止时点 + 快速/深度/自定义档位」；6 项自定义预算上限（`max_steps` / `max_searches` / `max_model_calls` / `max_tokens` / `max_duration_seconds` / `max_cost_usd`）默认折叠，选 `custom` 或点击展开后展示，并如实展示服务端返回的 `effective_budget` 与 `pricing` 说明（注明本地规则规划免费、外部检索/向量费用按上限封顶、启动前无法精确预估）。
- **网页检索明确授权与 `focus_areas` 防重复跑轮**：
  - 后端 `specification({})` 默认含 5 类 `TOOLS`（含 `public_web_search`）。前端在**新建、另存、续研、PATCH 四条路径均显式提交非空 `scope`**，且**公开网页搜索（`public_web_search`）默认不勾选**；取消全部来源时阻止提交并提示。
  - 勾选公开网页仅表示「允许」，不得把“已允许”写成“已查阅”；若用户勾选公开网页且想查公开网页，提示可将明确问题加入确认列表，绝不暗改普通问题。
  - 恢复旧草案时（`GET /plans` / `GET /plans/{id}`），按服务端返回的已保存 `scope` 展示真实来源清单；若旧草案已含 `public_web_search`，必须醒目高亮提示用户确认，取消授权须先 `PATCH` 保存再启动。
  - 4 大研究方向预设（`全面研究`、`财务质量`、`竞争格局`、`风险排查`）仅设置 `objective` 并生成用户可增删改的具体 `questions`，**不要把方向标签重复塞入 `focus_areas`**（后端会同时执行 `questions + focus_areas`）；`focus_areas` 留给用户额外补充的专项要求。
- **已有草案编辑约束与 409 冲突双版对照**：
  - 后端 `PATCH /plans/{id}` 仅允许 `{"expected_version", "questions", "scope", "budget", "objective", "focus_areas"}`，预算**只降不升**，且不传 `questions` 会重置问题。因此编辑已有草案时锁定只读展示 `symbol`/`depth`/`as_of`，预算输入限制不超过当前服务端 `effective_budget`（若需放宽预算或改时点/档位，提供一键「另存为新草案（`POST /plans`）」），`PATCH` 永远显式携带完整 `questions` 与 `scope`。
  - 存在未保存本地修改时点击启动，必须先保存确认新 `version` 后再启动；点「取消编辑 / 返回」只放弃本地未保存更改或切回列表，**绝不启动任务**。
  - 遇 `409 VERSION_CONFLICT`（过期草案）时，**保留用户本地输入不丢失**，拉取最新 `GET /plans/{id}` 并展示字段级「本地修改 vs 服务端最新 vN」对比视图，提供「采用服务端最新」或「基于最新版本重新保存」两个手动按钮，严禁静默覆盖。
- **防重复提交与幂等**：写操作同时使用 `useRef` 同步防重锁与 `Idempotency-Key`（作用域包含动作 + 目标 ID + 负荷摘要，同请求失败重试复用原键）；双击「确认并启动研究」只产生 1 个 `task_id`。

### 3. 后台任务进度、断网恢复、补充对账、取消与重试
- **严禁虚构百分比**：彻底屏蔽 `background_task.progress` 百分比；首屏展示离散阶段状态（`queued → plan → gather → follow → counter_evidence → verify → archive` 中文映射）、最近步骤与命中条数、待查问题清单（`remaining_questions`，诚实标明为“待查问题”，不伪造不存在的“当前正在执行问题”字段）、去重来源链接数（`source_count`，明确标为“去重来源链接数”而非“独立信源数”）、剩余核心预算（步数/检索/时间/费用）；完整 `steps` 明细放进可展开区。
- **任务恢复与异常反馈**：
  - 列表（`GET /research/tasks?symbol=&status=&limit=20`）与详情（`GET /research/tasks/{id}`）均以 `task_id` 定位；刷新页面或重开后按 URL `task=<id>`（及列表）恢复到同一任务。
  - 断网/5xx 时保留已有进度不清空，展示「连接中断，自动重连中」与「立即重试」按钮；404（越权或不存在）立即停轮询并给出明确提示与返回入口。
  - 终态时必须读取关联报告的 `delivery_status` 区分「完整交付」与「部分完成（含缺口）」；`error_code === 'zero_evidence'` 明确告知无有效公开证据已按护栏拒答、未生成虚构报告；`budget_exhausted` 给出预算耗尽说明并引导新建计划。
- **运行中补充要求与断网对账**：
  - 仅在 `status in ('pending','running') && !cancel_requested_at` 时开放 `POST /research/tasks/{id}/supplements`；若返回 `409 TASK_ALREADY_FINISHED`，引导转至报告续研。
  - 若补充请求遇网络超时/结果不明，**禁止自动盲重发**：先查任务列表核对 `supplement_version` 与 `supplements` 是否已包含该问题，再告知用户「已入队」或允许手动按原幂等键重试。
- **取消与发布竞态服从服务端**：
  - `POST /research/tasks/{id}/cancel` 返回 200 时不乐观标“已取消”：若仍 `running` 且有 `cancel_requested_at`，显示「正在安全停止…」并继续轮询；若发布先完成（`status === 'succeeded'`），如实拉取并展示已生成的报告；仅 `status === 'cancelled'` 显示「已停止」，且**取消后绝不展示成功报告入口**。
- **失败重试**：仅 `status === 'failed'` 提供「重试任务」（`POST /research/tasks/{id}/retry`），提示沿用原剩余预算与总截止；成功后立即切换 URL 与详情到返回的**新 `task_id`**，并丢弃旧任务迟到响应。

### 4. 版本报告库、稳定链接、原文定位、章节续研与保守版本对照
- **报告库与时点区分**：`GET /research/reports?symbol=&from_date=&to_date=&page=&limit=20`，明确区分展示「研究截止时点 `as_of`（上海时间）」与「报告生成时间（上海时间）」，并注明日期筛选按上海时间生成日生效。
- **稳定链接与章节导航**：地址栏稳定格式 `?view=stock-research&report=<report_id>&section=<section>`（支持 5 个持久章节键 `summary / key_findings / questions / gaps / evidence_refs`）；建议先拉完整报告 `GET /research/reports/{id}`，在本地完成章节滚动定位与证据锚点联动；提供「复制本章节稳定链接」。
- **事实、解释、假设、反证/冲突、缺口与来源定位**：
  - 兼容旧报告缺少 `facts` 时回退 `key_findings`；两者同在时合并只渲染一次，且保留 `section=key_findings` 稳定锚点。
  - 报告首屏先呈「头卡（标的/截止/生成时间/交付态/人话停止原因）+ 摘要 + 核心发现与已核实事实（挂 `evidence_id` 锚点，可展开财务计算输入 `inputs`）+ 逐问题核查（含 `conflicted` 反证/冲突高亮与 `crosscheck` 状态）+ 缺口与受限来源」。
  - `interpretations`、`hypotheses` 为空时显式显示「本版未提供」（**严禁写成“已排除风险”**）。
  - `evidence_refs` 来源卡按实际存在字段展示：标题、来源类别中文名、发布时间（`date_only` 标注“仅精确到日”）、获取时间 `retrieved_at`、报告期 `report_period`、物理页 `page_number`、段落 `paragraph_index`、原表单元格 `cell`（表名/行名/年度列/本期与上期数值/单位）；外链仅允许校验通过的 `http:`/`https:` 并带 `rel="noopener noreferrer"`，`/api/copilot/market/bars/...` 渲染为站内只读数据凭证标签；**仅当 `document_id && cell` 同时存在时**显示「下载归档 PDF 原件」（调用 `GET /api/copilot/research/reports/{id}/documents/{document_id}`，下载 404 时保留原引用卡片并给清晰错误提示）。
  - 报告底部固定展示合规免责声明，隐藏 `content_sha256`、`branch_id` 原始 UUID 与裸英文内部枚举。
- **选中章节续研（自包含问题 + 无损继承 `as_of`）**：
  - 报告各章节及单条事实/未决问题支持「基于此章节继续研究」，在表单显式呈现父报告 ID、来源章节与选中的事实/问题，并生成**离开父报告也能独立读懂的自包含可编辑问题**（例如从年报现金流事实预填具体报告期、表名、指标、单位与页码核对问题，**严禁仅填“继续查第 3 页”或把整段外部原文拼成指令**）。
  - 路径调用 `POST /api/copilot/research/reports/{id}/continue`（**请求体严禁带 `section` 键**）；默认选中「沿用父报告截止时点」（请求体省略 `as_of` 以无损继承服务端微秒级时点），切换「更新到新时点」时显式提交 `+08:00` 时区 ISO 字符串；用户确认后先创建续研草案，再由用户单独确认启动。
- **保守版本对照（禁止按 `fact_id` 差集、禁止编造连续版本号）**：
  - 存在 `parent_report_id` 时，调用 `GET /research/reports/{parent_report_id}` 直取父版；同标的分支在 `GET /research/reports?symbol={symbol}&limit=100` 内匹配子版与兄弟分支，满 100 条显式说明「仅基于最近 100 份同标的报告匹配，不代表完整版本树」。严禁按列表序号编造 `v1/v2`，以生成时间、截止时间与父子关系标识版本。
  - **严格对照规则**：
    1. 若两版 `as_of`、期间或来源范围不同，先在顶部提示口径差异；
    2. 单元格事实按 `(symbol, report_period, table, row, columns, comparable_unit)` 对齐并直接比较原值（不重算财务结论）；
    3. 纯文本事实按规范化原文配对，无法可靠配对则原文并排呈现；
    4. 相同文件、同一位置仅更换 `evidence_id` 不算新发现，须将「来源更新」与「结论变化」分开展示；
    5. 逐问题按同一问题文本比对状态：本版未再问标「本版未覆盖」，仅在同题获明确 `answered` 时标记「缺口已解决」。

## 三、严禁边界与文档同步清单

- **严禁触碰**：
  - 严禁修改 `backend/` 下任何文件或数据库迁移；
  - 严禁读取或修改 `docs/ORCHESTRATOR.md`；
  - 严禁新增前端 npm 依赖，严禁改动 `vite.config.ts` 全局默认端口 `15173`（隔离测试通过 CLI `--port 5207` 与 `VITE_API_BASE=http://127.0.0.1:8107` 覆盖）；
  - 严禁内部拉起子 Agent 替代独立审查。
- **必须同步的文档**：
  - 更新 `.planning/STATE.md`（保持 `<= 100` 行）：将 05B 更新为「已由 PR #30 合入 main」，简要记录 05C 当前状态与关键前端约束；
  - 更新 `.planning/phases/05-debate-and-memory/HANDOFF.md`：刷新 05B 为 PR #30 已合入；
  - 写入 `.planning/phases/05-debate-and-memory/05C-SUMMARY.md`（无 BOM UTF-8），必须包含：**修改文件表、实际运行命令/退出码/用例数/日志路径、DeerFlow/Pi 原版源码 vs 本地实现差异自查表、真实标的 `300750.SZ` 浏览器端到端（桌面 + `390px` 窄屏）实测记录、以及诚实的未验项/剩余边界**。

## 四、测试与真实浏览器冒烟要求（长输出重定向至 `logs/`）

1. **纯函数与组件边界测试（TDD 先红后绿）**：
   - 在 `frontend/src/copilot-stock-research.test.tsx`（及更新 `copilot.test.tsx`）覆盖：
     - 空自选首页直达研究、自选 A 股预填与 ETF 禁用、编辑返回/重开/双击只产生 1 任务、全程零 `/chat/stream` 调用；
     - 网页授权四路径（新建/旧计划撤销网页授权/另存/续研）真实请求体与回包校验，未授权不传 `public_web_search`；
     - 409 冲突保留本地编辑并双版对照；`AMBIGUOUS_SYMBOL` 409 候选点选；
     - 续研自包含预填、沿用父时点省略 `as_of`、更新时点带 `+08:00`、禁止发送 `section` 键；
     - 版本对照 6 边界：同事实换 `evidence_id`、同单元格改值、仅证据换版、删掉未决问题（标“本版未覆盖”）、一父派生两子、缺 `facts` 旧报告兼容；
     - 并发与恢复 7 边界：断网重连与补充对账、URL 刷新恢复、`sessionStorage` 失效降级、任务 A 迟到响应不覆盖 B、双任务跨页终态通知去重、`cancel` vs `publish` 两种顺序、主聊流中途切页不断流；
     - 安全渲染与异常：XSS/`javascript:`/`data:` 外链拦截、站内行情路径标签、无 `cell` 不出 PDF 下载、下载 404 保留引用、`partial`/`zero_evidence`/`budget_exhausted`/404 可操作反馈、无虚构百分比断言。
2. **前端静态与单测命令**（在 `E:\stockagent\stock-p5-05C\frontend` 执行，长输出写至 `../logs/`）：
   - `npm test -- --run > ../logs/05c-test.log 2>&1`
   - `npm run typecheck > ../logs/05c-typecheck.log 2>&1`
   - `npm run build > ../logs/05c-build.log 2>&1`
3. **真实标的浏览器端到端冒烟（隔离端口 `8107 / 5207`，独立 PG schema + 隔离 Redis DB）**：
   - 启动本地真实后端（端口 `8107`，独立测试 PG schema + 隔离 Redis DB 如 DB 11/12）与前端 Vite（`VITE_API_BASE=http://127.0.0.1:8107`，端口 `5207`）；
   - 按 05B 对照样本执行真实浏览器操作（桌面宽度 + `390px` 窄屏）：空自选搜索 `300750.SZ` → 设截止 `2025-04-16T15:00:00+08:00` → 询问 2024 年报经营现金流原表 → 确认启动并观察进度恢复 → 打开报告核对 PDF 物理第 122/123 页表头、合并表目标行与单位及归档 PDF 下载 → 从该事实发起续研并核对父版保留与版本对照；核对浏览器无控制台报错、主聊未伪造发言；若真实任务完成过快未能运行中补充，由可控延迟组件测试覆盖并在 `05C-SUMMARY.md` 如实注明未测项。
   - 冒烟结束后关闭临时 `8107 / 5207` 进程，清理临时未追踪垃圾文件，在 `feat/p5-05c-stock-research-workbench` 分支提交干净的 git commit。
