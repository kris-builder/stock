# 05A 个股研究引擎交付

## 交付边界

单只 A 股可在无会话、无目标时建立和编辑计划。确认后复用 04 任务池。冻结快照、初次入队、运行和事件一起提交。手动重试创建子任务，继承原预算账户和总截止。报告、章节、成功终态和回调共享事务。报告以父引用和分支 ID 续研。独立异构复核返回 PASS WITH MERGE CHECKLIST。四项返修及验证见下文。

| 文件 | 职责 |
| --- | --- |
| `backend/copilot/migrations/008_research_reports.sql` | 九张 UUIDv7 表，初次启动部分唯一索引、只追加触发器、预算与回执 |
| `backend/copilot/tasks.py`, `service.py`, `api.py` | 注册、服务内事务入队、执行期限、发布钩子、产物保护和 owner 绑定 |
| `backend/copilot/research.py`, `research_budget.py` | 计划、进度、报告查询和续研，预算锁、预扣与条件结算 |
| `backend/copilot/research_graph.py`, `research_sources.py` | 独立 LangGraph、步骤恢复、四个只读来源、时点校验、逐问题判定和引证 |
| `backend/tests/test_copilot_p5_ticket05a.py`, `scripts/smoke_p5_05a.py` | 反例、并发、真实 PG 迁移与真实标的冒烟 |
| `backend/tests/test_copilot_p4_wave1.py`, `test_copilot_p4_wave2.py`, `test_copilot_p5_ticket01r.py`, `test_copilot_p5_ticket03b.py`, `test_copilot_p5_ticket04.py` | 精确迁移序列加入 008 |
| `docs/DATABASE.md`, `.planning/STATE.md`, `.planning/phases/05-debate-and-memory/HANDOFF.md` | 表约束、当前状态、03b 已合入 PR #28 |

## 执行与验证

工作目录 `E:\stockagent\stock-p5-05A`。PowerShell 设置 `$env:PYTHONUTF8='1'`，DATABASE_URL 连接本机 5432/copilot，REDIS_URL 与 REDIS_LOCK_URL 分别连接 6379/0 和 6380/0。用例各建独立 schema，Redis 测试库默认 14。并行执行的定向回归和冒烟切分 Redis 库。表中命令均在工作树根目录执行。

| 命令及日志 | 退出码与观察 |
| --- | --- |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket05a.py > logs/05a-test.log 2>&1` | 先红 2，缺少 research_sources。实现后 0，8 项通过，扩展后 20 项通过，DB 12 上再扩展至 24 项通过。该日志后续覆盖 |
| `python -m pytest -q backend/tests > logs/05a-full.log 2>&1` | 0，298 项通过，620.45 秒。全量启动时 05A 有 8 个用例，之后扩充到 24 个并调整报告回读，后续变更按下两行复跑 |
| `$env:COPILOT_TEST_REDIS_DB='12'` 后 `python -m pytest -q backend/tests/test_copilot_p5_ticket05a.py backend/tests/test_copilot_p5_ticket04.py > logs/05a-test.log 2>&1` | 0，42 项通过，108.49 秒 |
| `$env:COPILOT_TEST_REDIS_DB='11'` 后 `python -m pytest -q backend/tests/test_copilot_p5_ticket05a.py > logs/05a-final.log 2>&1` | 0，24 项通过，49.80 秒。包括格式化与缩小来源异常捕获范围后的复跑 |
| `$env:COPILOT_SMOKE_REDIS_DB='13'` 后 `python -m scripts.smoke_p5_05a > logs/05a-smoke.log 2>&1` | 0，见下文。前一次使用 DB 14 与回归并行时曾出现行情锁释放告警，已分库重跑 |
| `node scripts/sync-doc-toc.mjs > logs/05a-docs.log 2>&1` | 0，数据库目录更新两处 |
| `ruff check backend/copilot/research*.py backend/copilot/tasks.py backend/tests/test_copilot_p5_ticket05a.py scripts/smoke_p5_05a.py > logs/05a-lint.log 2>&1` | 0，检查通过 |

## 真实 300750.SZ 冒烟

- 2026-12-23 上海时间 21:01:34 确认时点，计划 `01a2a2fe-2532-72ee-9d87-83224dac725b` v1。主问题为海外业务竞争力，同时核查财务表现和行情。领取后补充海外产能风险。使用进程内 HTTP TestClient 和真实 Tasks.claim / execute，接入 PostgreSQL 16.16 与两套 Redis。保留 schema `smoke_05a_a8ddc028e7e048a198961bece0b9b69e` 供复查。
- 深度预算 420 秒、8 轮，实测 38.61 秒，5 轮取证和 3 轮反证，14 条来源步骤、20 次搜索计量。模型调用和 Token 均为 0，账本 29 条 settled，合计 0.000000 USD。未接通付费向量化或重排，费用异常路径通过测试替身验证。
- 报告 `01a2a2fe-ba91-793c-b6ef-61ecf1499452`，交付 `partial`，停止原因 `source_gap`。查库确认 5 章节、10 份快照、1 条成功回调。快照含 5 条资讯、4 期财报、一组 30 根不复权日线。行情截至 12 月 23 日 15:00，财报期为 2025 年末和 2026 年前三季度，披露日期分别为 3 月 10 日、4 月 16 日、7 月 25 日和 10 月 21 日。
- 引用样例包括 [12 月 23 日 13:23:48 合作报道](http://finance.eastmoney.com/a/202612233962211929.html)、[11 月 27 日 22:02:33 海外基金报道](http://finance.eastmoney.com/a/202611273941999728.html) 和 [新浪财经财务报表](https://vip.stock.finance.sina.com.cn/corp/go.php/vFD_FinanceSummary/stockid/300750.phtml)。报道仅支持部分海外业务线索，无法确定竞争优势。产能风险无可用证据。财报触发归母净利润增、经营现金流降的追问，应收、存货、回款解释未获佐证。
- 初次实测发现每来源扣一轮会挤占补充问题的额度。现按问题与阶段扣轮，来源各扣搜索次数。先过滤再计算，无法证实历史版本的财报排除。公告全文和公开网页留给 05B。

## DeerFlow/Pi Source vs Local Implementation Diff Self-Check Table

| 只读参考路径（相对 reference/repos） | 原版机制 | 本地取舍与新增 |
| --- | --- | --- |
| `deer-flow/backend/packages/harness/deerflow/agents/middlewares/subagent_limit_middleware.py` L105–130 | 限制一次响应与运行的委派数量 | 只借鉴并发和累计上限分离。复用 Tasks 并发槽，来源池受两项配置约束，研究图禁止再委派。按预算账户加锁预扣 |
| `deer-flow/backend/app/subagent_batches/continuation.py` L18–54、126–154 | 准备、派发、取消和来源完成分开处理 | 本地由任务与运行行锁串行裁决补充和发布，版本落后返回下一安全步骤，无第二套调度器 |
| `pi/packages/agent/src/agent-loop.ts` L184–210、518–532 | 在工具执行边界接收新输入，区分串行与并行 | 采用安全边界复查。问题顺序推进，来源调用通过有界线程池，输入版本和正反阶段纳入步骤键 |
| `pi/packages/coding-agent/src/core/session-manager.ts` L1556、1618–1639 | 只追加会话与分支 | 报告、章节、证据快照由 PG 禁改，续研保留父报告和独立分支，不复制主聊天 |

## 剩余边界

规划、相关性、冲突筛选、核验和组装使用确定性规则，复杂语义仍需人工核对。核验和组装不调用模型，扩展前保留一秒时间。向量和重排按版本化输入字节估价，不代表供应商实际账单。截止后停止等待来源，已发出的同步请求可能继续到适配器自身超时，未知费用保留占额。深度 420 秒通过截止时间与模拟重领验证，未实际等待 420 秒。未做独立审查、远程 CI、前端与主 Agent 接入。

## 2026-12-23 独立审查后返修

- 列表与详情的 `id`、`task_id` 均指向后台任务，`run_id` 单列。验证从列表直达详情，并核对标的、时点和冻结版本。计划、任务和报告 GET 通过 PostgreSQL 只读事务验证，写入仍显式锁行。
- 跳过空预扣，外部取证首轮与搜索一起预扣，搜索不足不消耗轮次。财务计算剔除非季末行并复用 quote 格式化经营现金流同比。第 5 项适配器工作留给 05B。
- 沿用上述环境，`$env:COPILOT_TEST_REDIS_DB='12'`。修复前 `python -m pytest -q backend/tests/test_copilot_p5_ticket05a.py -k "test_plan or deny_and_cutoff or poll_read_only or no_search or no_empty" > logs/05a-review-red.log 2>&1` 退出 1，5 项预期失败，22 项未选中。
- 修复后 `python -m pytest -q backend/tests/test_copilot_p5_ticket05a.py backend/tests/test_copilot_p5_ticket04.py > logs/05a-review-tests.log 2>&1` 退出 0，45 项通过，零跳过，95.42 秒。此次未重跑后端全量。
- `ruff check backend/copilot/research*.py backend/tests/test_copilot_p5_ticket05a.py > logs/05a-review-lint.log 2>&1` 退出 0。
- `$env:COPILOT_SMOKE_REDIS_DB='13'` 后执行 `python -m scripts.smoke_p5_05a > logs/05a-review-smoke.log 2>&1` 退出 0。300750.SZ 海外竞争力与在途产能风险补充耗时 38.34 秒，8 轮、20 次搜索、10 条引用，行情截至 2026-12-23 上海时间 15:00。报告 `01a2a30e-4056-76d7-8e85-0a5570971d4f` 为 partial，缺口同上。未调用收费模型，账本 0 USD。查库确认 20 条任务账目中全零记录为 0，最近四期经营现金流同比依次为 -23.60%、2.61%、2.47%、37.35%。
