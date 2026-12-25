# Ticket 06 · 从研究报告到持续跟踪与个人工作台

用户在本人报告上确认观察指标、范围、频率和预算后才开始跟踪。新增披露、收盘异动或到期时的资料变化可触发独立增量研究。结果以不可变报告留痕，用户可核对原观点、证据、判据和待核实事项，也可忽略提醒或暂停目标。

## 文件与职责

| 路径 | 变更 |
| --- | --- |
| `backend/copilot/migrations/010_proactive_notifications.sql` | 扩展目标与任务，新增 UUIDv7 事件表、通知表和去重、队列、额度索引。001–009 无修改。 |
| `backend/copilot/goals.py`、`tasks.py`、`service.py`、`proactive.py` | 从报告建立目标基线，分离用户编辑、授权和扫描水位。现有轮询循环只提交一个有界刷新作业。领取和运行前按目标、事件、任务顺序复核。 |
| `backend/copilot/disclosures.py`、`research_sources.py`、`research_budget.py` | 归档解析表格的物理位置，冻结事件证据，付费调用前重查授权。 |
| `backend/copilot/research.py`、`research_graph.py`、`research_tools.py`、`agent.py` | 新截止与最近成功父版，独立任务不占主聊回调。报告重建和逐项验引，主聊按章节回读。上海收盘前的当日日线不触发旧报告失效。 |
| `backend/copilot/notifications.py`、`api.py` | 假设判定、价值与时段过滤、用户锁内去重与计额、通知操作、产物聚合。 |
| `backend/tests/test_copilot_p5_ticket06.py`、`scripts/smoke_p5_06.py` | 真实数据库边界测试与隔离的端到端验收。 |
| `backend/tests/test_copilot_p4_wave1.py`、`test_copilot_p4_wave2.py`、`test_copilot_p5_ticket01r.py`、`test_copilot_p5_ticket03b.py`、`test_copilot_p5_ticket04.py`、`test_copilot_p5_ticket05b.py` | 仅同步写死迁移名的断言和对应的旧版本起点，保留 05B 文档行号断言。 |
| `frontend/src/copilot-api.ts`、`copilot-workbench.tsx`、`copilot-research.tsx` | 顶栏与 URL、未读数、历史前翻与单次主聊停止。 |
| `frontend/src/copilot-personal.tsx`、`copilot-research-model.ts`、`copilot-research-report.tsx`、`copilot-research-monitor.ts`、`copilot.css` | 个人中心、跟踪授权、假设更新章节、事件任务静默过滤及窄屏布局。 |
| `frontend/src/copilot.test.tsx`、`copilot-stock-research.test.tsx` | 历史跨页、停止、目标、候选、报告与提醒的组件测试。 |
| `docs/DATABASE.md`、`.planning/STATE.md`、本阶段 `HANDOFF.md`、`06-SUMMARY.md` | 010 契约、05D PR #32 和 06 状态、实测记录。随提交纳入工作树原有的定稿 `06-BRIEF.md`，内容未改。 |

## 迁移与执行环境

- 工作树 `E:\stockagent\stock-p5-06`，分支 `feat/p5-06-proactive-service-and-workbench-ui`，起点 `d421d8f`。本机 PostgreSQL 和两套 Redis。PowerShell 进程从运行中 stock-postgres-1 的连接配置构造 DATABASE_URL，PYTHONPATH 为工作树根，PYTHONUTF8=1，COPILOT_TEST_REDIS_DB=11，COPILOT_SMOKE_REDIS_DB=13。密钥只由冒烟进程从相邻主树 .env.local 读取。
- 空库 `test_empty_schema` 在独立 schema 比对完整有序迁移名（含 007b），执行 001→010 后再迁移返回空数组。增量 `test_upgrade` 在另一个 schema 执行全部 00*.sql 并登记版本，009→010 仅返回 010_proactive_notifications.sql。两项均通过，测试结束删除各自 schema。
- 默认在工作树根执行。表中日志均相对于 `logs/`，所有表列命令均追加 `> logs/<日志名> 2>&1`，前端在 `frontend/` 执行并使用 `../logs/`。退出码为命令自身的 LASTEXITCODE。

| 命令 | 退出码与结果 | 日志 |
| --- | --- | --- |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket06.py` | 1，首轮 4 失败，缺迁移及跟踪路由。第二段 2 失败、5 通过，缺通知实现。最终 0，18 通过 | 06-red.log、06-red2.log、06-unit.log |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket06.py backend/tests/test_copilot_p5_ticket05d.py::test_stale_report` | 1，15 通过，1 个到期调度字段错误，改用 schedule_spec_json 后定向通过 | 06-regression.log |
| `python -m pytest -q backend/tests` | 首轮 1，395 通过、4 失败。收盘前复用已修正。第二轮 1，406 通过、1 个简报缓存文档行号断言失败，保留原断言并调整文档条目。补齐跨午夜、发布篡改及重试、数据恢复与链式父版测试后，最终 0，410 通过，792.87 秒 | 06-full-initial.log（从首轮 06-full-pytest.log 保存）、06-full-final.log、06-full-pytest.log |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket05b.py::test_review_doc` | 0，1 通过 | 06-doc-test.log |
| `ruff check backend/copilot backend/tests/test_copilot_p5_ticket06.py scripts/smoke_p5_06.py` | 0，通过 | 06-lint.log |
| `npm ci` | 0，未变更依赖、锁文件和 15173 默认端口 | 06-npm-ci.log |
| `npm test -- --run src/copilot.test.tsx src/copilot-stock-research.test.tsx` | 1，39 通过、5 项新交互失败 | 06-fe-red.log |
| `npm test -- --run src/copilot-stock-research.test.tsx` | 1，通知偏好和章节锚点分别先观察到失败 | 06-fe-red2.log、06-fe-red3.log |
| `npm test -- --run` | 0，6 文件 97 通过 | 06-fe-test.log |
| `npm run typecheck`、`npm run build` | 均为 0，Vite 提醒主 JS 超过 500 kB | 06-fe-typecheck.log、06-fe-build.log |
| `node logs/06-viewport.cjs` | 0，本地缓存的 Playwright 驱动无头 Edge，拦截网络并返回构建产物和模拟接口。390×900、1366×900 两档各 5 页未溢出，无页面异常，提醒可打开同一报告 | 06-viewport.log |
| `node scripts/sync-doc-toc.mjs`、`node scripts/sync-doc-toc.mjs --check` | 均为 0。通用脚本会读取 docs 下所有 Markdown，故仅这两次运行设置 NODE_OPTIONS=--require=./logs/06-doc-scope.cjs，在目录枚举时排除协调者专属手册。三份工程文档均参与同步，docs 仅 DATABASE.md 有差异 | 06-docs.log、06-docs-check.log |
| `python -u scripts/smoke_p5_06.py` | 0，真实外部调用、受控事件及跨段回读均通过，见下表 | 06-smoke.log |

## Phase 5 验收

2026-12-25 本机进程内执行服务与流式主聊，不启动常驻 HTTP 服务。独立入口调用页面使用的同一计划确认服务，主聊入口通过真实 DeepSeek 工具委派。浏览器布局验证另用模拟响应。每轮的服务关闭和临时 schema 清理由 finally 执行。

| 样本 | 观察结果 |
| --- | --- |
| 真实 300750.SZ | 120 条不复权日线，最新交易日 2026-12-24。跟踪刷新耗时 3.125 秒，隔离库目录共 87 条，最新披露 2026-12-24 17:42:08 上海时间。该数含研究期间已入库资料。建立基线后重扫未派单。 |
| 独立与主聊两入口 | 独立行情报告 1 步 1 次检索，完成。主聊海外竞争力报告 4 步 8 次检索，达到预算上限，仅部分完成。回读明确显示资料缺口。 |
| 跨段 | 将 COPILOT_EPOCH_MAX_TOKENS 暂时调为 1 触发真实 handoff，下一轮不提供报告 ID，回读相同报告，连续性 1/1。恢复阈值后单独强制执行一次真实记忆整理，状态 ok。 |
| 受控模拟披露 | 在隔离库写入模拟目录、原件和合并现金流表，数值仅为测试样本。生产取证、发布和核验路径生成一份增量报告，1 步 1 次本地检索，三项分别支持、削弱、存疑。主窗回读 hypothesis_updates，没有新开研究。 |
| 送达 | 使用模拟时钟，23:10 首次观察，静默期 deferred，次日 08:00 delivered，差值 8 小时 50 分钟。执行墙钟 0.516 秒，不代表线上等待或行情发布延迟。 |
| 可见 TTFT | 从发起到首个非空主聊 token，3.656、2.047、2.172 秒。最近秩 P95 为 3.656 秒，N=3，第三轮使用模拟报告、真实模型。 |

| 费用分项 | 调用与估计费用（USD） | 缓存未命中 Token |
| --- | --- | --- |
| 主聊 | DeepSeek 3 次，0.0062889 | 1375 |
| 研究 | 3 份报告，取证账本 3 次嵌入调用，0.000094。研究图本地组装，无另计生成式调用 | 嵌入接口无该字段，未按零计 |
| 记忆 | DeepSeek 1 次，0.0014466 | 458 |
| 合计 | 7 次，0.0078295 | 可观测合计 1833 |

主聊、记忆按 PROFILES.deepseek 输入每百万 0.30 USD、输出每百万 1.20 USD 估算，缓存未命中读 usage 字段，不推算缓存折扣。研究按 research-v1-byte-bound 对输入字节上界计价，每百万 1 USD。最后一次冒烟后仅补充收盘异动快照的指标口径和原始日线指纹，相关用例由最终全量回归覆盖，未再调用外部模型。仅统计最后一次完整冒烟，非供应商账单，调试重跑不计入本样本。

## 对标自查

| 参照与核对范围 | 本票采用 | 本地差异 |
| --- | --- | --- |
| [DeerFlow continuation.py L129–142](https://github.com/bytedance/deer-flow/blob/main/backend/app/subagent_batches/continuation.py#L129-L142) | 取消前检查权限并定位实际运行 | 主聊只取消当前 run_id。目标的撤权通过 PostgreSQL 版本、任务、事件和通知联动，无第二套调度器。 |
| Meta Muse，按项目 ARCHITECTURE 的产品对标矩阵，未获得私有实现源码 | 持久主窗、可编辑记忆、授权目标、产物与可控提醒 | 仅提供站内提醒，按上海时间与实际送达计额，不授权交易或桌面接管。 |
| [Pi 2411087 session-manager.ts L1222–1255](https://github.com/badlogic/pi-mono/blob/2411087/packages/coding-agent/src/core/session-manager.ts#L1222-L1255) | 追加消息后按需投影 | 延续 PostgreSQL chat_entry，以 seq 分页、turn_id 合并和 task_id 去重，未复制文件会话树。 |

## 边界

- 只对已确认的目标执行。通知上限默认每用户每日 3 条，目标可收紧。定量方向仅支持同单位收盘价、涨跌幅、量比及合并经营现金流判据，定性信息保留存疑。收盘数据不代表盘中监控。
- 公告刷新取 30 日重叠窗口，每批最多 120 条，默认每标的每次处理 2 份原件。未在真实交易所等待新更正或跨夜投递，未测大规模积压、长时间断网、扫描件 OCR、真实多主机故障或生产并发负载。浏览器未直接连接真实模型。
- 本地自检不替代异构独立审查。未推送、未跑远程 CI、未合并。

## 2026-12-25 独立审查返修验证

- 按 06-VERIFICATION.md 修复 3 项阻塞和 4 组建议。按解析器版本跳过已处理原件，永久解析失败单独留痕，网络异常保留重试，无目录源时跳过。空状态仅返回已投递通知。主聊区分向上翻页和重新激活，保留组件身份，重试停止时清除旧错误。
- 共享标的按披露可见时间建立基线，L1、L2 跳过刷新，同步异常保留到期时间。区分无变化和授权或证据失效，已读成功再跳转。010 的版本列改为 bigint，已应用旧版 010 的开发库需另行扩列。补测暂停恢复后旧提醒继续受抑制及越界补研返回 409 WATCH_SCOPE_LOCKED。
- 红测退出 1，后端 4 失败、16 通过，前端 3 失败、18 通过，见 logs/06-rework-red.log 和 logs/06-rework-fe-red.log。
- 以下验证均退出 0，日志在 logs/06-rework-*.log。隔离 PostgreSQL 和 Redis DB 11 下，python -m pytest -q backend/tests/test_copilot_p5_ticket06.py 通过 20 项（unit），同命令追加 05d、05b、05a、04 对应测试文件共通过 140 项（reg，206.62 秒，含上述 20 项）。ruff check backend/copilot backend/tests/test_copilot_p5_ticket06.py scripts/smoke_p5_06.py 通过（lint）。
- frontend 下 npm test -- --run 通过 6 文件 100 项（fe-test），npm run typecheck 和 npm run build 通过（fe-typecheck、fe-build），保留 Vite 分块体积警告。
- python logs/06-rework-live.py（live，隔离库、Redis DB 13）实测 300750.SZ 订阅首次刷新 10.08 秒，行情 120 条、公告目录 15 条，最新日期均为 2026-12-24，无同步错误或事件。坏 PDF 和跨目标补解析由测试模拟。本轮未重跑全量后端或模型链路，待独立复核与远程 CI。
