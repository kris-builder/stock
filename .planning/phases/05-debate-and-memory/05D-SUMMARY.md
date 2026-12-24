# 05D 主聊委派与报告复用

基线 `5706487`（05C，PR #31），工作树 `E:\stockagent\stock-p5-05D`，分支 `feat/p5-05d-main-agent-research-tools`。本地开发自检，独立审查与远程 CI 待协调者安排。

## 使用与约束

- 默认关闭自主委派。显式设置 `COPILOT_RESEARCH_AUTO_ENABLED=true` 后默认允许 quick。可按服务与用户覆盖策略。默认日上限为 10 个任务、32 步、128 次检索、5 USD。公网、超档、单方面刷新或用户要求仅提方案时保留待确认草案。
- 复用既有队列和报告。聊天写入绑定当前轮租约，独立研究不创建目标。跨入口按用户串行核对计划版本、问题与关注顺序、范围、预算、父报告、补充及截止。已确认版本固化映射。显式新开网页续研分支保留 05A 语义。
- 上海自然日按数据库时刻计账，活跃预算链只计未消耗部分。手动重试计新任务，继承链余额和总截止。主聊与网页读同一终态，用户停止请求与发布按行锁裁决。
- 工作台加载最近一页聊天记录，按任务合并监控终态与迟到回调。回调与消费凭据同事务写入，保留历史序号，排除于模型投影、交接、闲置统计、历史工具及记忆整理。

## 修改文件

| 文件 | 用途 |
| --- | --- |
| `backend/copilot/research_tools.py`、`guardrails.py`、`mcp_server.py` | 六个类型签名共用 FastMCP 注册与严格校验，区分并行读与串行写 |
| `backend/copilot/agent.py`、`evidence.py` | 复杂问题路由、流程回执直出、逐项核对本页事实和出处 |
| `backend/copilot/research.py`、`research_budget.py`、`tasks.py` | 计划来源、复用与幂等、日限额、专用入队、回调及报告分页 |
| `backend/copilot/chat_store.py`、`memory_store.py` | 会话索引、历史卡恢复、回调隔离 |
| `backend/tests/test_copilot_p5_ticket05d.py`、`test_copilot_p4_wave3.py` | 新增边界测试，更新工具发现集合和 17 → 23 的工具数量断言 |
| `frontend/src/copilot-api.ts`、`copilot-contract.ts` | 历史接口与卡片类型 |
| `frontend/src/copilot-research-card.tsx`、`copilot-research.tsx`、`copilot-workbench.tsx` | 方案、任务、报告入口，监控与回调合并，消除重复通知 |
| `frontend/src/copilot-research-card.test.tsx`、`copilot.test.tsx` | 终态优先、迟到回调、刷新与版本冲突 |
| `scripts/smoke_p5_05d.py` | 真实 DeepSeek SSE、研究任务执行、回调、追问及独立现金流样本 |
| `.planning/STATE.md`、阶段 `HANDOFF.md`、`05D-SUMMARY.md`、`05D-BRIEF.md` | 更新 05C 与 05D 状态，记录验证，随交付纳入原有未跟踪定稿简报，简报内容未改 |

## 命令与结果

根目录执行 Python 和 Ruff，npm 在 `frontend`。每条命令以 `> 日志路径 2>&1` 重定向。PG 使用本机容器的连接参数，测试夹具独立 schema，双 Redis 均指定 DB 11（含 `REDIS_URL`、`REDIS_LOCK_URL`、`COPILOT_TEST_REDIS_DB=11`）。冒烟单独建删 schema，`COPILOT_SMOKE_REDIS_DB=13`，`COPILOT_PUBLIC_DNS=google`，`PYTHONUTF8=1`。仅进程读取主工作树的 `.env.local`，未复制密钥。

| 命令 | 退出码和结果 | 日志 |
| --- | --- | --- |
| `npm ci` | 0，237 包 | `../logs/05d-npm-ci.log` |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket05d.py` | 红灯 1，2 项未注册工具。中间 1，1 通过 1 失败。修正初始化后 0，2 通过。扩展后 1，12 通过 2 失败。最终 0，18 通过 | `logs/05d-red.log`、`05d-first.log`、`05d-second.log`、`05d-unit.log`、`05d-final-unit.log` |
| `npm test -- --run copilot-research-card` | 红灯 1，模块未实现，1 文件加载失败 | `../logs/05d-fe-red.log` |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket05d.py backend/tests/test_copilot_p5_ticket05a.py backend/tests/test_copilot_p5_ticket05b.py backend/tests/test_copilot_p5_ticket04.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket03b.py backend/tests/test_copilot_p4_wave3.py` | 首轮 1，147 通过、2 失败。修正续研分支及工具数后 0，161 通过。最终 0，165 通过，0 跳过，245.67 秒 | `logs/05d-regression-first.log`、`05d-regression-161.log`、`05d-regression.log` |
| `ruff check backend/copilot backend/tests/test_copilot_p5_ticket05d.py scripts/smoke_p5_05d.py` | 初次 1，修正后 0 | `logs/05d-lint.log` |
| `ruff check backend/tests/test_copilot_p4_wave3.py` 与 `git show HEAD:backend/tests/test_copilot_p4_wave3.py \| ruff check --stdin-filename backend/tests/test_copilot_p4_wave3.py -` | 额外检查均为 1，基线与当前各 23 条，规则和描述逐条一致，未清理无关旧代码 | `logs/05d-lint-wave3.log`、`logs/05d-lint-wave3-base.log` |
| `npm test -- --run` | 0，6 文件 80 项 | `../logs/05d-fe-test.log` |
| `npm run typecheck` | 初次 1，补充卡片类型收窄后 0 | `../logs/05d-fe-typecheck.log` |
| `npm run build` | 0，保留 Vite 大包提示 | `../logs/05d-fe-build.log` |
| `python -u -m scripts.smoke_p5_05d` | 前三次 1，后两次 0。下表只计最后一次成功运行 | `logs/05d-smoke-first.log`、`05d-smoke-second.log`、`05d-smoke-third.log`、`05d-smoke-verified.log`、`05d-smoke.log` |

隔离纠正：初版测试在服务 ready 前直接开轮，独立 schema 尚无表，PG 回退到 public。核实并按四个随机会话 ID、一个草案 ID 清理本次测试的会话、快照、游标、租约、草案、回执和计划账本。没有创建公共后台任务。复查残留为零。测试已改为先 ready 并断言 schema。冒烟 schema 复查为零。

## 真实模型与标的

2026-12-24 上海时间，`deepseek-flash`，本地进程直接消费主图 SSE，调用真实任务领取、执行和 Outbox 投递。未启动 HTTP/Web 监听器，8108、5208 无监听。主聊按项目 PROFILES 的输入/输出每百万 0.30/1.20 USD 平价估算，未折算缓存优惠。研究按 05A 账本计，非供应商结算金额。

| 场景 | 工具 | 主聊付费调用与估算 USD | 可见首字 / 卡片 |
| --- | --- | --- | --- |
| 海外竞争优势能否持续，结合近期行情及重大披露 | start_stock_research ×1 | 1 / 0.0009420 | 4583 / 4593 ms |
| 执行期间查最近收盘 | get_market_snapshot ×1 | 2 / 0.0016485 | 19559 / 19578 ms |
| 指代刚才报告，读核心发现 | read_research_report ×1 | 1 / 0.0021501 | 1604 / 1625 ms |
| 独立 05B 原表追问 | read_research_report ×1 | 1 / 0.0017730 | 1951 / 1953 ms |

- 主场景主聊 4 次、0.0047406 USD。独立追问计入后共 5 次、0.0065136 USD。以上只统计最后一次脚本，排障及先前运行也有付费请求。模型首响应与用户可见首字分开，卡片计脚本收到 SSE 的时间。
- `300750.SZ`，截止 21:03:07 +08:00。task_id `01a2a825-ee7c-72cf-89cc-355ba9d09adc`，report_id `01a2a826-4baa-7b96-be08-a69a6cc47d85`。研究执行与并发查询合计 23.829 秒，4 步、7 次检索、2 次嵌入、账本估算 0.000058 USD，研究侧 DeepSeek 0 次。主聊可继续，行情耗时偏长，未新增研究。日线缓存 125 行，最新 2026-12-24。报告 2 条证据，仅覆盖收盘数据与中期分红实施公告的披露，预算耗尽。市场份额和客户、海外产能、政策贸易影响、技术成本及持续性未核实，不能据此判断竞争优势。
- 同会话回读 `key_findings`，主场景 PG 只有 1 条最终回调、0 个目标、0 条记忆。最长工具内容 1743 字节，最终回答最长 140 字节。未将报告整体写入日常上下文。
- **独立验收**，task_id `01a2a826-5270-740a-92d8-7327ab926402`，report_id `01a2a826-8a95-7ddc-b058-537ff0ee12a9`。截止 2025-04-16 15:00 +08:00，1 步、4 检索、研究付费 0 次、0 USD。核对[巨潮 2024 年年度报告第 123 页](https://static.cninfo.com.cn/finalpage/2025-03-15/1222806982.PDF#page=123)合并现金流量表，经营活动产生的现金流量净额为 2024 年 96,990,345 千元、2023 年 92,826,124 千元，响应有引用。未将此样本拼入海外分析。

## 源码差异自查

| 已读参考源码（主工作树 reference/repos 下只读） | 原版 | 本地取舍 |
| --- | --- | --- |
| `deer-flow/backend/app/subagent_batches/continuation.py` L126–144 | 按请求身份校验批次取消权限并定位续接运行 | 服务端校验本人任务、轮租约与取消意图，歧义要求明确编号。复用既有任务行锁、报告发布和 Outbox，不引入批次执行器 |
| `pi/packages/agent/src/agent-loop.ts` L518–532 | 任一顺序工具使整批顺序执行，否则并行 | 沿用主图已有批处理器，三写进入 WRITE_TOOLS，三读可并行。另加 PG 用户锁与计划版本回执，处理跨入口并发 |

## 剩余边界

- 新鲜度依赖本地已同步公告、财务修订和日线。外部尚未同步的更新无法证明，复用提示原截止及未核实项。等价判断为结构化比较，问题改写不会做语义合并。超大章节缩至单条，单条仍超限时提示打开原报告。
- 首轮模型混用普通查询与研究，随后模型曾自行填无时区截止及扩大来源，已调整路由和提示，仍由后端拒绝无效参数。系统 DNS 首轮被地址安全检查拒绝，后续按 05B 显式公共解析，保留逐跳检查。第三轮在主聊自动 Dreaming 启用时出现额外模型调用，零写入断言失败，未单独记录当轮受影响的行类型，最终脚本仅将其触发阈值调至 10 轮以隔离计费，另用定向测试强制整理和翻页验证回调不参与。
- 真实冒烟覆盖进程内主图与后台 worker，前端以 Vitest/jsdom 验证，未跑浏览器及代理链路。最后一次冒烟后调整了取消目标筛选、历史草案版本映射、章节引用选择代码和前端切页恢复，最终回归覆盖这些文件，未重复付费冒烟。未做独立审查、远程 CI、推送或合并。无新增迁移、表、调度器或 npm 依赖，Vite 默认端口仍为 15173。

## 2026-12-24 首审返修

对应 [首审记录](05D-VERIFICATION.md) 的 4 项阻塞与 5 项 Low。任务卡仅投影必要字段，按服务端状态处理停止和确认启动。回调补拉不插入历史轮，章节卡保留在追问轮。主图保留工具全集，发现调用和可纠正的拦截继续交给模型，统一识别“别跑”。补查公告正文新鲜度、股票名消歧和目录空值，核心发现按当前页核验。

- 先红后绿。后端定向首跑 3 败、5 过，前端首跑 5 败、12 过（退出 1，见 `logs/05d-rework-red.log`、`logs/05d-rework-fe-red.log`）。新增披露、修订和行情失效、并发日预扣、原表引用与拒答、部分及冲突保留、同日重试继承预算与截止测试。
- Redis 13 独立 schema 运行 `python -u -m scripts.smoke_p5_05d`（退出 0，`logs/05d-rework-smoke.log`）。宁德时代任务 `01a2a838-6f64-75e3-94cf-ddabb4bc4460`、报告 `01a2a838-a920-7865-b6b0-842f2259e600`，可见首字 3695 ms、卡片 3703 ms、任务 14.766 s。主聊 4 次估算 USD 0.0084657，研究 2 次 USD 0.000051。行情缓存已热，PG 行情新增 0，覆盖 12 月 24 日行情和分红公告两条，预算耗尽，海外份额、产能、盈利及竞争仍缺证据。
- 独立 05B 追问报告 `01a2a838-f83f-758a-8c41-66382ce13dd7`，核对合并现金流量表第 123 页经营现金流净额 2024 年 96,990,345 千元、2023 年 92,826,124 千元。主聊 1 次估算 USD 0.0017739，研究 0 次。
- 以下命令均退出 0，日志位于 `logs/`。后端使用独立 PG schema 和 Redis DB 11。七文件回归后补强测试断言，另跑 05D，计数不叠加。前端仍有 Vite 大分块提示。待独立复审及 CI。

| 返修验证命令 | 结果 | 日志 |
| --- | --- | --- |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket05d.py backend/tests/test_copilot_p5_ticket05a.py backend/tests/test_copilot_p5_ticket05b.py backend/tests/test_copilot_p5_ticket04.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p5_ticket03b.py backend/tests/test_copilot_p4_wave3.py` | 173 过 | 05d-rework-reg.log |
| `python -m pytest -q backend/tests/test_copilot_p5_ticket05d.py` | 26 过 | 05d-rework-unit.log |
| `ruff check backend/copilot backend/tests/test_copilot_p5_ticket05d.py scripts/smoke_p5_05d.py` | 通过 | 05d-rework-lint.log |
| frontend 下 `npm test -- --run` | 6 文件 86 过 | 05d-rework-fe-test.log |
| frontend 下 `npm run typecheck` | 通过 | 05d-rework-fe-typecheck.log |
| frontend 下 `npm run build` | 通过 | 05d-rework-fe-build.log |
