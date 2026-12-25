# 05C 独立个股研究工作台交付

2026-12-24，北京时间。基线 41b776b，分支 `feat/p5-05c-stock-research-workbench`，仅在 `E:\stockagent\stock-p5-05C` 开发。用户可以从空自选或已有 A 股进入研究，检查资料授权与预算，确认后独立执行。离开研究页仍能收到任务通知，报告可以按章节回读或发起新分支。本地验收完成，待协调者安排独立审查与远程 CI。

## 文件范围

| 文件（前端路径相对 frontend/src） | 用途 |
| --- | --- |
| api.ts、copilot-api.ts | 保留对象型错误详情，复用幂等键，读写研究对象和下载原件 |
| copilot-workbench.tsx、copilot-research.tsx、copilot-watchlist.tsx | 三个一级入口并列，空自选和个股预填，ETF 禁用，保留主聊挂载 |
| copilot-research-model.ts、copilot-research-common.tsx | 类型与纯函数、对照规则、稳定链接、读写状态与同步锁 |
| copilot-research-editor.tsx | 计划、授权、冲突、另存和续研 |
| copilot-research-monitor.ts | 工作台级前后台链式轮询、断线退避与通知去重 |
| copilot-stock-research.tsx、copilot-stock-research.css | 列表、进度、补充对账、取消重试与响应式布局 |
| copilot-research-report.tsx | 报告章节、证据定位、原件和父子版对照 |
| copilot-stock-research.test.tsx、copilot.test.tsx | 新增 21 项，更新原导航和流式切页断言 |
| .planning/STATE.md、阶段 HANDOFF.md | 05B 已由 PR #30 合入 main，05C 状态及约束。STATE 共 34 行 |
| 阶段 05C-BRIEF.md、05C-SUMMARY.md | 原样纳入工作树预置定稿执行单，新增本交付记录 |

未改 backend、迁移、npm 清单或锁文件。Vite 默认端口仍为 15173。

## 验证与命令

以下命令在 frontend 下执行，日志目录相对工作树根。退出码均取自本地命令。定向日志以末次运行覆盖，红灯另存。

| 命令 | 退出码及观察 |
| --- | --- |
| `npm ci > ../logs/05c-npm-ci.log 2>&1` | 0，安装 237 个包，npm 提示 esbuild 安装脚本 |
| `npm test -- --run src/copilot-stock-research.test.tsx src/copilot.test.tsx > ../logs/05c-red.log 2>&1` | 1，新增模型尚不存在，原套件 7 过 2 败，导航缺项且切页找不到入口 |
| `npm test -- --run src/copilot-stock-research.test.tsx src/copilot.test.tsx > ../logs/05c-focused.log 2>&1` | 迭代中 1（20/25、24/25），补齐简报、自选时间、另存回读替身，按路径定位主聊请求。随后 0（25/25），补测后 0（30/30） |
| `npm test -- --run > ../logs/05c-test.log 2>&1` | 0，5 文件 76/76，2.12 秒 |
| `npm run typecheck > ../logs/05c-typecheck.log 2>&1` | 0，tsc --noEmit |
| `npm run build > ../logs/05c-build.log 2>&1` | 0，2.88 秒。主 JS 642.09 kB，gzip 204.85 kB，Vite 提示超过 500 kB |
| `npm exec --offline --registry=https://registry.npmjs.org --yes --package=prettier@3.6.2 -- prettier --single-quote --print-width 115 --write "src/copilot-research-*.ts*" "src/copilot-stock-research.*" src/copilot-workbench.tsx >> ../logs/05c-format.log 2>&1` | 0，临时格式化工具。首次离线默认镜像未命中缓存返回 1，指定已缓存的官方源后成功。项目无 lint 脚本 |
| 根目录 `git diff --cached --stat`、`git diff --cached --check`、`git diff --cached -- frontend/src/api.ts frontend/src/copilot-api.ts frontend/src/copilot.test.tsx` | 0，核对范围、错误兼容与切页测试 |

## 参考源码差异自查

| 已读原版切片 | 原版行为 | 本地实现及边界 |
| --- | --- | --- |
| [DeerFlow continuation.py L126–154](https://github.com/bytedance/deer-flow/blob/main/backend/app/subagent_batches/continuation.py#L126-L154) | 校验批次取消权限，查续接运行并请求取消 | 前端只提交任务取消请求，重新读取实际终态。停止中继续观察，发布胜出时读报告。未复制执行和授权逻辑 |
| [Pi session-manager.ts L1618–1639](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/session-manager.ts#L1618-L1639) | 从已有条目设置分支起点，下次追加产生子条目并保留原条目 | 以父报告 ID 创建续研草案，章节只在本地定位，默认省略 as_of。由既有服务追加报告，直接回读父版，不生成连续版本号 |

## 真实浏览器与持久化

- 在根目录启动本地临时入口 `$env:PYTHONPATH=$PWD.Path; $env:PYTHONDONTWRITEBYTECODE='1'; $env:PYTHONUTF8='1'; $env:COPILOT_PUBLIC_DNS='google'; python -u logs/05c-api.py`，前端目录 `$env:VITE_API_BASE='http://127.0.0.1:8107'; node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5207`。实际以 Start-Process 隐藏运行，标准输出与错误分别见 logs/05c-api.log、05c-api.err、05c-vite.log、05c-vite.err。常驻进程主动停止，无自然退出码。
- 真实 CopilotService、后台 worker、内置证券种子目录、AKShare 巨潮同步、PG schema `smoke05c_d10ecd63dfc84441aada48f8097979b9`，缓存 6379/11、锁 6380/12 均可 ping，启动前两库为空。初次系统 DNS 解析到 198.18.1.230，安全校验拒绝原件，界面如实显示部分完成（logs/05c-dns.log）。按 05B 配置切换公共解析并用新 schema 重跑。切换时简报曾出现一次 ECONNREFUSED，服务就绪后刷新恢复。
- T3 preview_open、preview_resize、preview_evaluate 在真浏览器操作表单、刷新、读取 DOM 和下载，preview_status 核查下载，结果见 logs/05c-browser.json。两轮均由空自选搜索并选择宁德时代 300750.SZ，截止 2025-04-16T15:00:00+08:00，问题为“2024年报里经营现金流在哪一页，原表是多少”。草案单独确认后启动，按任务 URL 刷新，阅读来源，从 key_findings 单条事实续研，核对新问题、截止、父报告链接和子分支。下表耗时按 PG 任务创建至终态计算。

| 视口 | 首任务和耗时 | 父版 → 子版及续研耗时 | 观察 |
| --- | --- | --- | --- |
| 1280×800 | 01a2a6fa-18be-71ad-9a4b-03e9c8dd080e，13.732 秒 | 01a2a6fa-4e4b-795d-819b-7a9bc537707f → 01a2a6fa-9be3-72ea-97bd-2f060b2e6110，6.366 秒 | 刷新后运行中，完整交付，2 步、1 个去重链接，父版可读 |
| 390×844 | 01a2a6fa-e341-7f7d-afd0-7b8f2756ef0d，6.468 秒 | 01a2a6fa-fc74-7c7a-bfbf-c2f6b6017c1e → 01a2a6fb-31ff-7803-af83-b0a110702d8d，6.777 秒 | 重用真实归档，完整交付，父版可读。页面滚动宽度 375 或 390，无横向溢出 |

- 两版对照均显示原值和来源不变，原问题本版未覆盖，新问题已回答。390px 另验排队补充与运行中补充，耗时 11.503 和 11.530 秒。末次任务 `01a2a6fe-140b-75cc-b897-47f9a6f13b5e` 在收集证据时提交上期金额问题，刷新后仍待查，最终报告两题均已回答。
- 两次下载均为 229 页、2,070,073 字节。对浏览器下载文件执行 `Get-FileHash -LiteralPath <下载路径>`，两份 SHA-256 均与 PG 快照一致（b4f1713d7b821eb076c102711d177fe942ccc2bc8dd171ae5d7a95799a65b0ad）。用 PyMuPDF 搜索表头及行名并渲染核对 logs/05c-pdf.log、05c-122.png、05c-123.png。2025-03-15 披露，仅精确到日。第 122 页为合并现金流量表、单位千元，第 123 页段落 48 为经营活动产生的现金流量净额，2024 年度 96,990,345，2023 年度 92,826,124。
- `docker exec stock-postgres-1 psql -U copilot -d copilot -v ON_ERROR_STOP=1 -c "set search_path to smoke05c_d10ecd63dfc84441aada48f8097979b9,public;select t.id,t.status,round(extract(epoch from t.finished_at-t.created_at)::numeric,3) seconds,r.id report,r.parent_report_id,r.as_of,r.delivery_status,r.content->'evidence_refs'->0->>'content_sha256' sha from research_report r join background_task t on r.task_id=t.id order by t.created_at;select (select count(*) from chat_entry) chats,(select count(*) from announcement_directory) announcements,(select count(*) from research_report_section) sections,(select count(*) from research_run_step) steps;select page_count,length(raw_bytes) from announcement_document;" > logs/05c-db.log 2>&1` 返回 0。按 task_id 联查 background_task 和 research_report，6 份 complete、全部截止 07:00 UTC，91 条公告、30 章节、16 步、chat_entry 0 行。两份 API 访问日志均无 /chat/stream，浏览器采样未捕获 console.error 或未处理异常。预览标签页已关闭，`Stop-Process -Id 50796,26636` 后 `Get-NetTCPConnection -State Listen -LocalPort 8107,5207` 无监听。

## 剩余边界

- 05B 报告没有完整冻结 scope 字段时仅比较实际记录的问题授权、来源类别和期间，并明确提示。父报告直接读取，子版和同源分支限最近 100 份同标的报告。未知对应关系只并排展示。
- 浏览器使用真实公开年报，未调用公网搜索提供商或真实主聊模型。断网、幂等重试、双击、409、404、跨页多任务、停止发布竞争、XSS 和主聊 SSE 切页由组件测试覆盖。浏览器错误采样在页面脚本注入后生效，未覆盖刷新瞬间的完整控制台历史。
- 未跑后端全套、远程 CI 或独立异构审查。未推送或合并。
