# Ticket 06 独立只读审查报告（06-VERIFICATION）

- **审查对象**：`E:\stockagent\stock-p5-06`，分支 `feat/p5-06-proactive-service-and-workbench-ui`（Round 1：`main..4b95312`；Round 2 复核：`4b95312..fba78cc`，当前 HEAD `fba78cc`）
- **基准文档**：`AGENTS.md`、`.planning/STATE.md`、`tickets/06-proactive-service-and-workbench-ui.md`、`06-BRIEF.md`、`06-SUMMARY.md`、`docs/specs/0006-agent-runtime-resilience.md`（L59–69）
- **审查方式**：严格只读核对 `git diff main..HEAD` 与 `4b95312..fba78cc` 全量变更、相关后端/前端源码、SQL 迁移与文档同步（未修改任何代码、迁移、配置或状态文档，未读取 `docs/ORCHESTRATOR.md`）
- **最终结论**：**`PASS WITH MERGE CHECKLIST`**（Round 1 的 3 项阻塞与 4 组非阻塞建议已全部验证闭环；剩余阻塞 **0** 个、剩余非阻塞 **0** 个）

---

## 一、逐项核查结论矩阵（8 大审计维度）

| 审计维度 | 结论 | 核查摘要 |
| --- | --- | --- |
| 1. 迁移 `010_proactive_notifications.sql` 与 `docs/DATABASE.md` | **PASS**（含 1 项低危备注） | `001`–`009` 零改动；两张新表均用 `UUID PRIMARY KEY DEFAULT copilot_uuidv7()`；`proactive_event_log` 具备 `UNIQUE(owner_id,goal_id,event_key)`；`proactive_notification` 具备 `WHERE event_log_id IS NOT NULL` 部分唯一索引、队列/去重/额度索引，且 `delivered_at`/`read_at`/`dismissed_at` 独立；监控水位与 `copilot_goal.version` 隔离；`docs/DATABASE.md` 已同步。 |
| 2. Goal L1–L4 授权与 `Tasks.claim()` / `schedule()` 归属 | **PASS** | `L1–L2` 绝不派发研究；`L3`/`L4` 须显式 `authorized=True`；禁止经 `POST /goals` 或 `PATCH /goals/{id}` 绕过报告确认；无自动交易；`POST /tasks` 仍仅开放 `eod_brief`；`Tasks.schedule()` 仅处理 `eod_brief`；`Tasks._claim()` 对 `stock_research` 走 `guard()` 并在永久失效时直接终态 `cancelled` 释放日额度占额。 |
| 3. 全局单调锁序与撤权全链路 | **PASS** | 核对 `goals.py`、`proactive.py`、`notifications.py`、`research.py`、`research_budget.py`、`tasks.py` 全路径，严格单调遵循 `owner_goal_lock -> research_owner_lock -> copilot_goal -> proactive_event_log -> background_task -> research_run -> research_plan -> proactive_notification`，无死锁环。暂停/取消/改条件递增 `watch_version` 并联动撤销在途任务与 `pending`/`deferred` 通知；单改 `notification_prefs` 不作废在途研究；手工重试与补充均复查 `guard()` 且保留 `goal_id`/`event_log_id`。 |
| 4. 独立有界数据刷新与确定性事件检测 | **BLOCKING（High ×1）** | 刷新在独立 `ThreadPoolExecutor(1)` 中执行且不持 DB 锁发网络 I/O；收盘异动阈值与停牌过滤口径一致；`date_only` 跨日转可见与首次基线基本成立。**但 `proactive.py:fetch()` 存在致命缺陷**：单份 PDF 校验/解析失败会永久污染 `sync_error` 并阻塞该标的全部事件派发，且未排除已解析文档导致每 5 分钟重复下载 PDF；另多目标共享标的时存在旧公告基线误报与 L1–L2 空转刷新。 |
| 5. 增量研究 `as_of` 推进与 `hypothesis_updates` 不可变核验 | **PASS** | 增量任务 `as_of = now(c)` 覆盖触发事件且 `<= now(c)`；保留 `origin_report_id` 并以 `latest_report_id` 为直接 `parent_report_id`；按 `identity()`（来源/哈希/口径/页段/单元格/报告期/发布时间，不含 `evidence_id`）判重；`publish()` 内不可变重建并逐项验引 `hypothesis_updates` 与 `new_evidence`，贯通 05C 报告、05D `read_research_report` 与通知。 |
| 6. 可控主动提醒与静默防泄露 | **BLOCKING（Medium ×1）** | `[22:00, 08:00)` 左闭右开静默窗口、24h 滚动跨午夜去重、上海自然日 3 条上限（已读/忽略仍计额）、`release_deferred()` 用户锁内重查授权/证据/静默/额度、`conversation_id IS NULL` 防 `research_callback` 泄露、05C 顶栏过滤 `event`/`scheduler` 与跨用户同构 404 均成立。**但 `GET /api/copilot/notifications?status=` 传空字符串时误返回空数组**，与 `06-BRIEF.md` 契约不符。 |
| 7. 完整前端工作台集成 | **BLOCKING（Medium ×1）** | DTO 基本对齐，支持 `WatchPanel` 显式确认、Memory 双版本确认/拒绝/遗忘、Goals & Tasks、Artifacts & Reports、通知操作与 05C 同报告直达，零新增 npm 依赖，保留 `15173` 默认端口。**但 `copilot-research.tsx:restore()` 在切回主聊或刷新时将新轮次错序插到旧轮次之前，且跨页合并变更 `TurnCard` React `key`、`停止生成` 重试未清错误态。** |
| 8. 测试真实性与文档同步 | **PASS**（含测试补强建议） | 真实 PG 迁移与并发测试覆盖核心主线；`smoke_p5_06.py` 清晰区分真实 `300750.SZ`/DeepSeek 样本与受控模拟事件并输出 5 项观测指标；`STATE.md` 36 行（`<= 100`）已同步 05D PR #32 与 06；`HANDOFF.md`、`06-SUMMARY.md` 完整；`docs/ORCHESTRATOR.md` 零改动。 |

---

## 二、阻塞问题清单（BLOCKING — 合并前必须修复）

| Severity | file:line | rationale & exact fix |
| --- | --- | --- |
| **High** | `backend/copilot/proactive.py:459-489`、`backend/copilot/proactive.py:367`、`backend/copilot/proactive.py:451` | **单份 PDF 解析/校验失败导致标的监控永久阻塞（DoS）+ 每 5 分钟重复下载已解析 PDF**：<br>1. `fetch()` 查询 `announcement_directory` 时仅用 `ORDER BY not exists(... parse_status='parsed') DESC` 而未在 `WHERE` 排除已解析/已处理文档，导致每次 5 分钟刷新都重复经网络下载并重跑 PDF 解析；<br>2. 更严重的是，`refresh_document()` 遇到任意非标准公告（如英文版、摘要、扫描件、无 `股票代码：<6位>` 文本或不可信附件链接）直接抛出 `ValueError` 且**不落盘失败记录**（未像 `disclosures.py:251` 调用 `store(..., error=...)`），导致 `fetch()` 中断并给该标的所有活跃 Goal 写入 `sync_error = "数据未更新 ValueError"`；而 `dispatch()` L367 在 `g["sync_error"]` 非空时把**所有事件（含收盘异动与其它有效公告）**一律拦成 `waiting_data`。120 秒重试后 SQL 再次把同一份坏 PDF 排在第一位，形成无限失败死循环，永久瘫痪该股票的全部持续跟踪；<br>3. 若 `self.s.announcements.sync_source` 为 `None`，L451 会抛出 `AttributeError` 污染 `sync_error`。<br>**精确修复**：<br>① `docs` 查询改在 `WHERE` 中排除已对当前 `VERSION` 处理过（`NOT EXISTS (SELECT 1 FROM announcement_document a WHERE a.directory_id=d.id AND a.parser_version=%s)`）的目录行，避免重复下载；<br>② 在 `refresh_document()` 中区分网络瞬时故障与永久文档校验/解析失败（`empty_or_scanned`/`issuer_mismatch`/`unverified_attachment`）：对永久文档失败按 `disclosures.py` 落盘 `parse_status=error`（或记录单文档错误后跳过继续下一份），绝不因单份 PDF 格式不符而中止整批刷新或置 `sync_error` 阻塞其它公告与行情异动；<br>③ 在 L451 前增加 `if self.s.announcements.sync_source:` 判空，并补充单测验证单份坏 PDF 不阻塞行情异动与后续有效公告。 |
| **Medium** | `backend/copilot/api.py:362-372` | **`GET /api/copilot/notifications?status=` 传空字符串返回空数组，违背契约**：<br>`06-BRIEF.md` §4 定义接口为 `GET /api/copilot/notifications?status=&limit=20`（默认返回已送达 `delivered` 列表）。当前 `api.py:364-370` 参数为 `status: str = "delivered"`，SQL 为 `(%s='delivered' or (%s='unread' and read_at is null))`。当调用方显式传 `?status=` 时 FastAPI 绑定 `status = ""`，两个分支均为假，误返回 `items: []`。<br>**精确修复**：在路由内标准化 `effective = status or "delivered"`（或将参数限定为 `Literal["", "delivered", "unread"] = "delivered"` 并将 `""` 视为 `"delivered"`），保持仅查询 `status='delivered' AND dismissed_at IS NULL`，永不暴露 `deferred`/`suppressed`。 |
| **Medium** | `frontend/src/copilot-research.tsx:208-218`、`frontend/src/copilot-research.tsx:407-411` | **主聊历史 `restore()` 在切回页面时错序前置新轮次 + 跨页合并变更 `key` 触发重挂载**：<br>1. `copilot-research.tsx:208-217` 只要 `prepend` 为真，就把所有不在 `prev` 中的 `records` 统一插到 `prev` **最前面**。当用户已有历史/本轮消息，切去个人中心再切回 `投研搭子`（`active` 变 `true` 触发无 `before` 的 `restore(signal, true)`）或后台补入更新轮次时，新 `seq` 轮次会被倒序插到旧轮次之前；<br>2. 当单个跨页轮次（如 `seq=100` 为 `user_message`、`seq=101` 为 `assistant_final`）在点击「加载更早对话」合并时，`records.get(turn_id)` 将 `id` 从 `-101` 改为 `-100`，触发 `<TurnCard key={turn.id}>` 卸载重挂；<br>3. 点击「停止生成」（L407–410）重试时未先 `setStopError(false)`，首次失败提示在重试成功后仍残留在界面。<br>**精确修复**：<br>① 区分 `before` 向上翻页（按 `seq` 升序前插）与最新页同步（仅更新已有轮次或按 `seq` 升序追加到现有已恢复轮次之后、未落盘活跃轮次之前）；<br>② 跨页合并已有 `turn` 时保留原 `turn.id`（`{ ...restored, id: turn.id, card: turn.card ?? restored.card }`）；<br>③ 在「停止生成」点击回调开头调用 `setStopError(false)`，并补前端单测覆盖切回页面不倒序与停止重试清除报错。 |

---

## 三、非阻塞改进建议（Non-Blocking / Should-Fix）

| Severity | file:line | rationale & suggested fix |
| --- | --- | --- |
| **Medium** | `backend/copilot/proactive.py:411-419`、`backend/copilot/proactive.py:465` | **同标的多目标共享刷新时，新目标首次同步可能将旧公告误判为新事件**：`fetch()` 按 `min(g["baseline_established_at"])` 拉取 PDF；若老目标 10 天前创建、新目标今天创建，5 天前公告在今天刚完成解析后 `parsed_at > new_goal.baseline_established_at`，`snapshot()` 中 `item["at"] = max(stamp, parsed_at)` 大于新目标基线，导致 `refresh()` L415 不会将其归入 `history` 而触发误报。建议首轮基线回填使用原始披露可见时间 `stamp <= current["baseline_established_at"]`（或按 `d["published_at"]` 判定）。 |
| **Medium** | `backend/copilot/proactive.py:293-303`、`backend/copilot/proactive.py:399` | **`L1–L2` 目标未在 `active()` 过滤，每 5 分钟空跑外部刷新**：`active()` 选出所有 `authorized='true'` 的 `stock_research` 目标（含 L1–L2），导致 `refresh()` 持续拉取行情与巨潮目录，但 `scan()` L302 立即因 `not allowed(g)` 跳过，既浪费外部配额也不推进水位。建议若 L1–L2 仅人工整理关联则在 `active()` 中直接限定 `level IN (3, 4)`，或在 `scan()` 明确记录关联项但不派发研究。 |
| **Low** | `backend/copilot/proactive.py:341-345`、`backend/copilot/notifications.py:128-137`、`backend/copilot/migrations/010_proactive_notifications.sql:7`、`frontend/src/copilot-personal.tsx:551-557` | 1. `proactive.py:341-345`：`sync_error` 非空时到期仍推进 `next_run_at`，建议数据异常期间暂不推进到期点以便恢复后补查；<br>2. `notifications.py:128-137`：无重要变化的计划事件被抑制时 `value_reason` 误标 `"授权或证据已失效"`，建议区分为 `"无重要变化"`；<br>3. `010_proactive_notifications.sql:7`：`watch_version`/`goal_version` 为 `integer` 而 `copilot_goal.version` 为 `bigint`，类型略有不一致；<br>4. `copilot-personal.tsx:551-557`：点击提醒「展开报告」同步调用 `write(...read)` 与 `open({ report })`，路由切换触发的 `GET /notifications` 会与 `POST /read` 竞态导致顶栏未读角标短暂滞后，建议先 `await` 或立即递减 `count`。 |
| **Low** | `backend/tests/test_copilot_p5_ticket06.py` | 建议补充 3 个定向边界用例：① 暂停目标后再恢复，旧 `watch_version` 下的 `deferred` 通知保持 `suppressed` 不复活；② 对跟踪任务调用 `/research/tasks/{id}/supplements` 追加授权范围外问题返回 `409 WATCH_SCOPE_LOCKED`；③ `refresh()` 遇单份坏 PDF 落盘失败后不阻塞同一标的收盘异动与其它有效公告。 |

---

## 四、复核通过要点（供返修后快速复验）

- **数据库与迁移**：`001`–`009` 完整未动；`010_proactive_notifications.sql` 约束、索引与 `UUIDv7` 全部符合 Spec 0006 与 `06-BRIEF.md`；`docs/DATABASE.md` 目录行号与表说明已同步。
- **锁序与并发**：经逐函数核查，`Goals.write`、`Proactive.scan/dispatch/refresh`、`Notifications.release`、`Tasks._claim/advance/recover/read`、`Research.write/change/reserve/lock_run` 均严格遵守 `owner_goal_lock -> research_owner_lock -> copilot_goal -> proactive_event_log -> background_task -> research_run -> research_plan -> proactive_notification`，无反向锁环。
- **防静默泄露与越权**：事件/定时任务固定 `conversation_id = NULL` 且被 `Research.candidate()` 排除，杜绝写入 `chat_entry` 回调卡；`useTaskMonitor` 过滤 `event`/`scheduler` 阻止 05C 顶栏绕过静默期；`notifications`/`goals`/`artifacts`/`watch` 均按 `owner_id` 隔离并返回同构 404。
- **前端与文档**：零新增 npm 依赖，`vite.config.ts` 默认端口 `15173` 未改动；`STATE.md`（36 行）、`HANDOFF.md`、`06-SUMMARY.md` 均已更新且未触碰 `docs/ORCHESTRATOR.md`。

---

## 五、Round 2 返修定向复核（`4b95312..fba78cc`）

### 1. Round 1 阻塞项闭环核验（3/3 已解决）

| 原编号与严重度 | 核验文件与行号 | 复核结论 |
| --- | --- | --- |
| **B1 · High**（坏 PDF 永久污染 `sync_error` + 每 5 分钟重下已解析 PDF + `sync_source` 判空） | `backend/copilot/proactive.py:486-557`、`backend/tests/test_copilot_p5_ticket06.py:417-469` | **RESOLVED**。`fetch()` 新增 `self.s.announcements.sync_source` 判空；`docs` SQL 在 `WHERE` 中以 `NOT EXISTS (SELECT 1 FROM announcement_document a WHERE a.directory_id=d.id AND a.parser_version=%s)` 跳过当前 `VERSION` 已处理原件；`refresh_document()` 捕获永久文档校验/解析 `ValueError`（`unverified_attachment` / `empty_or_scanned` / `issuer_mismatch`）并经 `store(..., error=...)` 落盘留痕（满足 `009` 的 `sha256(raw_bytes)` 校验），仅让瞬时传输/超时异常上抛重试。`test_pdf_failure_is_local` 实证坏 PDF 不污染 `sync_error`、二次刷新 0 次重复下载且同标的公告与收盘异动均正常完成。 |
| **B2 · Medium**（`GET /notifications?status=` 传空串返回空数组） | `backend/copilot/api.py:363-373`、`backend/tests/test_copilot_p5_ticket06.py:107` | **RESOLVED**。新增 `effective = status or "delivered"` 并绑定 SQL，空串与缺省均返回已送达未忽略列表，仍严格隔离 `deferred` 与 `suppressed`；`test_delivery` 已加断言。 |
| **B3 · Medium**（主聊 `restore()` 切回倒序、跨页换 `key` 与停止重试未清错） | `frontend/src/copilot-research.tsx:208-230, 419`、`frontend/src/copilot.test.tsx:557-602` | **RESOLVED**。`restore()` 严格区分 `before` 向上前插与重新激活按 `activeIndex` 顺次插入（并用 `settled` 过滤未闭合的在途流式轮次防止重复）；合并跨页已恢复轮次时保留原 `turn.id` 稳定组件身份（单测核验 DOM 节点引用不变）；「停止生成」点击开头调用 `setStopError(false)`，三项前端新单测均覆盖。 |

### 2. Round 1 非阻塞建议核验（4/4 已采纳）

| 建议项 | 核验文件与行号 | 复核结论 |
| --- | --- | --- |
| 多目标共享标的旧公告基线 | `backend/copilot/proactive.py:188, 463`、`backend/tests/test_copilot_p5_ticket06.py:472-494` | **RESOLVED**。`snapshot()` 记录原始披露可见时间 `visible_at`，首次同步回填按 `item.get("visible_at", item["at"]) <= current["baseline_established_at"]` 覆盖更新 `observed_json`，`test_shared_symbol_baseline` 实证新目标不误报老公告。 |
| L1–L2 避免空转外部刷新 | `backend/copilot/proactive.py:323`、`backend/tests/test_copilot_p5_ticket06.py:80` | **RESOLVED**。`active()` 过滤 `auth_scope_json->>'level' in ('3','4')`，`test_l2` 断言 `active()` 为空。 |
| 细节与竞态打磨 | `backend/copilot/proactive.py:336`、`backend/copilot/notifications.py:118`、`backend/copilot/migrations/010_proactive_notifications.sql:7,11,22,26`、`frontend/src/copilot-personal.tsx:328,394-397,673-675` | **RESOLVED**。`sync_error` 期间保留 `next_run_at`；无重要变化抑制改标 `"无重要变化"`；`010` 中 `watch_version`/`goal_version` 统一为 `bigint`；「展开报告」先 `await` 已读写入再跳转并刷新角标（已补前端单测）。 |
| 定向边界测试补齐 | `backend/tests/test_copilot_p5_ticket06.py:65-66, 158-160, 417-494` | **RESOLVED**。已补暂停→恢复旧 `deferred` 通知不复活、跟踪任务越界 `supplements` 返回 `409 WATCH_SCOPE_LOCKED`、单 PDF 失败隔离与共享标的基线测试。 |

### 3. 回归、锁序与禁碰边界复查

- **锁序与并发**：`4b95312..fba78cc` 未引入任何新的写锁路径或锁序变更；`refresh_document()` 仍运行在 Goal/Task DB 锁外，`store()` 仅短锁 `announcement_directory`，全局单调锁序无环。
- **禁碰文件与文档**：`001`–`009` 迁移、`frontend/package.json`、`frontend/package-lock.json`、`frontend/vite.config.ts`、`docs/ORCHESTRATOR.md` 均零改动；`.planning/STATE.md` 仍为 36 行（`<= 100`）；`06-SUMMARY.md` 已诚实记录本轮返修验证日志、覆盖范围与 `010` 扩列提示。

### 4. Merge Checklist（合并前确认）

1. 推送 `feat/p5-06-proactive-service-and-workbench-ui` 并创建 `--base main` PR，确保远程 CI 全量后端 `pytest`、前端 `typecheck / test / build` 与文档检查全绿（本轮返修后仅本地跑了 140 项关联后端回归与 100 项前端全量测试，需由远程 CI 覆盖全量后端套件）。
2. 如任何本地/测试库曾提前执行过旧版 `010_proactive_notifications.sql`（`integer` 版本列），合入前重建 schema 或手工 `ALTER COLUMN ... TYPE bigint`（新库与 `009→010` 升级无影响）。
3. 合并前获得人类明确批准。
