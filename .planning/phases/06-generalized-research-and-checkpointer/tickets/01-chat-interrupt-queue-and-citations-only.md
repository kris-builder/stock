# 01-chat-interrupt-queue-and-citations-only — 主聊回答中插话（排队/打断）+ 清理 `evidence` 仅留 `citations`（Phase 6A-1）

- **所属阶段**：`.planning/phases/06-generalized-research-and-checkpointer/`（Phase 6A-1）
- **关联文档**：`docs/specs/0007-phase6-generalized-research-and-checkpointer.md`（§2.1、§2.2）
- **Status**：`ready-for-agent`
- **Blocked by**：无（基线分支 `feat/phase6-generalized-research`）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`、`docs/specs/0007-phase6-generalized-research-and-checkpointer.md`（§2.1–§2.2）
- `backend/copilot/agent.py`（`AgentState`、`_extract_symbol_from_text`、`_collect_evidence`、`_build_card` 及 `card`/`done` SSE 组装处）
- `backend/copilot/evidence.py`（删除仅服务主聊的 `public_facts` / `report_facts`，保留研究侧确定性工具函数）
- `frontend/src/copilot-research.tsx`、`frontend/src/copilot-contract.ts`
- `backend/tests/test_copilot_wave3a_chat.py`、`backend/tests/test_copilot_p5_ticket05b.py`、`backend/tests/test_copilot_p4_wave3.py`、`frontend/src/copilot.test.tsx`

## 修改范围与负边界

- **工作树**：独立 Phase 6A 工作树（分支 `feat/p6a-dev`）
- **允许修改/新增的文件**：
  - 后端：`backend/copilot/agent.py`、`backend/copilot/evidence.py`
  - 前端：`frontend/src/copilot-research.tsx`、`frontend/src/copilot-contract.ts`、`frontend/src/copilot.css`（按需少量队列标签样式）
  - 测试：新增 `backend/tests/test_copilot_p6a1_citations.py`；更新 `backend/tests/test_copilot_wave3a_chat.py`、`backend/tests/test_copilot_p5_ticket05b.py`、`backend/tests/test_copilot_p4_wave3.py`、`frontend/src/copilot.test.tsx` 中断言 `card.facts` / `card.headline` / `public_facts` / `report_facts` 的旧用例
- **严禁触碰（负边界）**：
  - 严禁修改 `backend/copilot/migrations/*.sql`、`backend/copilot/memory_store.py`、`backend/copilot/research_graph.py`、`pyproject.toml`（留待 6A-2 / 6A-3 / 6B）
  - 严禁删掉研究侧仍在使用的 `evidence.py` 函数：`session_window`、`decimal_match`、`period_matches`、`DIMENSIONS`、`supported_claim`、`LABELS`、`render_metrics`
  - 严禁在开发线程运行全量后端 `pytest` 套件

## What to build

1. **后端清理主聊半废弃 `evidence` 尾巴，仅保留 `citations`（`backend/copilot/agent.py` + `evidence.py`）**：
   - 删除 `AgentState.evidence`；
   - 删除 `evidence.py` 中仅服务主聊的 `public_facts(...)` 与 `report_facts(...)`（先核实全仓无其他调用方）；
   - 将 `agent.py` 中的 `_collect_evidence(...)` 替换为精简的 `_collect_citations(tool_name, data, citations)`：直接提取真实可展示的 `citations`（`title`、`published_at`、`source_name`、`source_url`，含去重与时间戳/可见性基本校验；支持 `read_research_report`、`get_market_snapshot`、`get_financial_metrics`（含 ETF 持仓与个股财报）、`get_market_news`、`search_announcements`、`get_watchlist_brief`、`web_search`），不再拼凑无人渲染的中文事实句列表；
   - **修复多股对比漏掉第二只股票引用的缺陷**：新增 `_extract_symbols_from_text(text) -> list[str]`（提取文本中全部去重规范证券代码；保留 `_extract_symbol_from_text` 返回首只兼容），在过滤或保留多股对比的引用时不再按单只 `symbol` 误丢第二只股票的 `citations`；
   - 瘦身主聊 `card` 载荷：只输出前端真实渲染的 `citations`、`follow_ups`、`disclaimer`、`research`（删除 `headline`、`facts` 字段）；`done` 事件中的 `evidence_count` 改为 `len(citations)`（保持数字字段兼容）。

2. **前端契约瘦身 + 主聊支持“回答中插话”（`frontend/src/copilot-contract.ts` + `copilot-research.tsx`）**：
   - `copilot-contract.ts`：`ChatCard` 移除必填 `headline` 与 `facts`（可删或标可选兼容历史已落盘 `chat_entry` 卡片，校验器 `chatValidators.card` 仅强制校验 `disclaimer`、`citations` 与可选 `follow_ups` 数组，不再因缺 `headline`/`facts` 拒收新卡片！）；
   - `copilot-research.tsx` 回答中插话双模式：
     - **排队发送（Queue）**：当 `busy === true` 时，输入框保持可输入，主按钮变为 **“加入排队”**（或提交表单自动入队，支持展示待发队列条数/预览与单条移除，队列上限默认可配如 `MAX_QUEUED_MESSAGES = 5`）；当前流式回答结束（`finally` 收尾且未被用户显式取消清空队列）后自动按 FIFO 顺序发出下一条排队消息；
     - **一键打断并发送（Interrupt & Steer）**：当 `busy === true` 且输入框有内容时，提供 **“打断并发送”** 按钮：点击后先清空或保留队列按直觉优先发送当前插话（清空待插队或插入队首），先调用 `api.cancelChat(activeRunId)`（如存在 `sessionTurn`）并等待当前流收口释放会话锁（若后端短暂返回 `409 RUN_IN_PROGRESS` 自动做短退避如 `150ms / 300ms` 最多重试 2 次），再无缝发起新消息流；
     - 保留原有纯“停止生成”按钮（纯停止时清空待发队列避免意外续发，或给出清晰状态反馈）。

3. **测试覆盖与交付总结**：
   - 新增 `backend/tests/test_copilot_p6a1_citations.py`（全离线 mock）：验证 `AgentState` 无 `evidence` 字段、`card` 仅含 `citations`/`disclaimer`（无 `facts`/`headline`）、`web_search`/`get_market_snapshot`/`get_financial_metrics`/`read_research_report` 引用提取、**多股对比（如 `300750.SZ` vs `002594.SZ`）两只股票引用全部保留不丢**；
   - 更新 `frontend/src/copilot.test.tsx`：新增测试覆盖 ① 回答中“加入排队”并在上一轮结束后自动发送下一条、② 回答中“打断并发送”先调 `cancelChat` 等旧流结束再无缝发送新消息（含 1 次 409 短重试恢复）、③ `parseChatEvent('card', ...)` 放行无 `headline`/`facts` 的新精简卡片；
   - 同步更新 `test_copilot_wave3a_chat.py` / `test_copilot_p5_ticket05b.py` / `test_copilot_p4_wave3.py` 中旧 `facts`/`headline`/`public_facts` 断言；
   - 写入 `.planning/phases/06-generalized-research-and-checkpointer/01-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零废弃符号残留：`Select-String -Path backend/copilot/*.py -Pattern "def public_facts|def report_facts|def _collect_evidence"`（零匹配）
2. 后端语法、Lint 与定向单测（注意环境变量用 `DATABASE_URL`）：
   - `python -m py_compile backend/copilot/agent.py backend/copilot/evidence.py backend/tests/test_copilot_p6a1_citations.py`
   - `ruff check backend/copilot/agent.py backend/copilot/evidence.py backend/tests/test_copilot_p6a1_citations.py backend/tests/test_copilot_wave3a_chat.py`
   - `$env:DATABASE_URL="postgresql://copilot:copilot@127.0.0.1:5432/copilot"; python -m pytest -q backend/tests/test_copilot_p6a1_citations.py backend/tests/test_copilot_wave3a_chat.py backend/tests/test_copilot_p5_ticket05b.py > logs/p6a1-be.log 2>&1`
3. 前端类型检查、单测与构建：
   - `Set-Location frontend; npm run typecheck > ../logs/p6a1-tsc.log 2>&1`
   - `Set-Location frontend; npx vitest run src/copilot.test.tsx > ../logs/p6a1-vitest.log 2>&1`
   - `Set-Location frontend; npm run build > ../logs/p6a1-build.log 2>&1`（确认无 `> 500 kB` 告警）

## Acceptance criteria

- [ ] 主聊前端支持回答中“加入排队”与“打断并发送”，无 `409` 竞态崩溃，纯“停止生成”不误发排队消息。
- [ ] 主聊彻底删除 `AgentState.evidence`、`public_facts`、`report_facts` 与未渲染的 `card.facts`/`card.headline`，多股对比完整保留全部标的引用。
- [ ] 研究侧 `evidence.py` 确定性函数完整保留，前后端定向门禁全绿。
