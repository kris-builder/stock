# 12-frontend-slimming-and-bundle — 前端一键直跑 + 方案 B 研报 + 单通道同步 + 拆包与测试瘦身（Wave 4D）交付总结

## 变更概览

1. **删除 405 行重型草稿编辑器，落地一键直跑研究**（删除 `frontend/src/copilot-research-editor.tsx`，更新 `copilot-stock-research.tsx`、`copilot-research-card.tsx`、`copilot-research-common.tsx`）：
   - 彻底移除两段式草案箱、乐观锁版本冲突比对 UI、“预算只降不升”提示与历史复盘时间选择器。
   - 在 `copilot-stock-research.tsx` 实现极简 `QuickLaunch`：选股票（180ms 防抖搜索、自选 `seed` 预填、`409 AMBIGUOUS_SYMBOL` 消歧、ETF 禁选）+ 一句话研究问题（附常用方向快捷芯片）+ 极简档位（`quick` 快查 / `deep` 深度）+ 可折叠数据来源勾选（默认不含 `public_web_search`），直调 `POST /api/copilot/research/start` 启动并进入实时进度页。
   - 主聊 `ResearchPanel` 移除废弃 `/plans/{id}/start` 逻辑，`needs_confirmation` 卡片直接走 `POST /api/copilot/research/start` 确认启动。
2. **方案 B 高熵减研报阅读器**（`frontend/src/copilot-research-report.tsx`、`copilot-research-model.ts`）：
   - 首屏收敛为 5 个清晰决策板块：① 一句话核心判断 + 上海时间戳 + 轻关注入口 + **「带本报告回主对话继续聊」**；② 关键行情/财务硬指标卡（如有）；③ 高熵减研报正文（优先 `react-markdown` + `remark-gfm` 渲染 `markdown_report`，旧报告无 `markdown_report` 时优雅降级展示事实/解读/问题，绝不白屏）；④ 关键风险与待核对点；⑤ 编号来源清单（**任意含 `document_id` 的证据均统一显示「下载归档 PDF 原件」**，不再强绑定 `cell` 字段）。
   - 砍掉 `branches` / `compareReports` / `followQuestion` / 复制章节稳定链接 / `hypothesis_updates` / 每次拉 100 份报告拼版本树，改为轻量历史报告列表（`limit=10`）+ 按需点击 **「让 AI 对比上一版变化」**（`POST /api/copilot/research/reports/{id}/compare`）展示自然语言差异结论。
3. **个人中心与关注轻提醒极简化**（`frontend/src/copilot-personal.tsx`、`copilot-watchlist.tsx`、`copilot-api.ts`、`copilot-contract.ts`）：
   - **2+1 个人记忆备忘录**：严格对齐后端 `profile` / `core` / `episode` 分组展示，支持随手新建/编辑保存/删除与单步撤销（`POST /api/copilot/memory/{id}/undo`）；彻底移除候选审批队列、确认/拒绝按钮与 `merge-preview`。
   - **2 项轻关注设置**（自选详情页 + 个人中心「关注设置」页 + 研报内 `WatchPanel`）：仅展示一句话自然语言 `watch_focus` + `alert_enabled` 开关，静默时段/单日上限/异动阈值折叠在 `<details>` 默认设置中，调用 `PATCH /api/copilot/watchlist/{symbol}`（及 `POST /api/copilot/research/reports/{id}/watch`）；彻底移除 L1–L4 授权等级、4 指标支持/反证阈值、美元预算与原始 JSON `<pre>`。
   - **轻提醒流**：展示标题、LLM 2 句人话快评、真实来源外链、已读/忽略（`POST /notifications/{nid}/read|dismiss`）与 **「一键展开深研」**（`POST /notifications/{nid}/deep-research` 直达新建研究任务或已有研报）。
4. **单通道状态同步 + 3 个遗留 Bug 修复**（`frontend/src/copilot-workbench.tsx`、`copilot-research.tsx`、`copilot-research-monitor.ts`、`copilot-research-model.ts`）：
   - 移除 `copilot-workbench.tsx` 30 秒独立铃铛 `setInterval`、移除 `copilot-research.tsx` `[1200, 4000, 10000]` 补拉定时器；`copilot-research-monitor.ts` 合并为唯一按需单通道轮询（直接按 `GET /research/tasks/{id}` 跟踪活跃任务，彻底消除“最近 20 条漏捞”，所有任务进入终态即立即停表，空闲零轮询）；未读提醒角标仅在路由切换或任务完成时按需刷新。
   - `label()` 统一 `trim().toLowerCase()` 归一化错误码，修复后端大写 `TIMEOUT` / `DAILY_LIMIT_EXCEEDED` 等状态码回退为通用错误文案的问题；彻底消除 `在第 undefined 页` 拼串逻辑。
5. **按需拆包懒加载与测试瘦身拆分**（`frontend/src/copilot-workbench.tsx`、`copilot-watchlist.tsx`、`frontend/vite.config.ts`、`copilot-stock-research.test.tsx`、`copilot-personal.test.tsx`、`copilot.test.tsx`）：
   - 对 `StockResearch`、`WatchlistPage`、`Personal` 与 `charts`（`lightweight-charts`）启用 `React.lazy` + `Suspense` 按需拆包，并在 `vite.config.ts` 配置 `manualChunks` 拆分 `vendor-react` / `vendor-charts` / `vendor-markdown`，生产构建彻底消除 `> 500 kB` 超大包告警。
   - 瘦身 `copilot-stock-research.test.tsx`（10 项核心测试），新增独立 `copilot-personal.test.tsx`（3 项覆盖 2+1 记忆 CRUD+撤销、2 项关注配置、轻提醒与一键深研），并同步更新 `copilot.test.tsx`（20 项）。

## 验证结果

- **零旧重控件/旧定时器残留核查**（`Select-String -Path frontend/src/copilot-*.ts,frontend/src/copilot-*.tsx -Pattern "compareReports|followQuestion|setInterval|1200, 4000, 10000|merge-preview|hypothesis_updates"`）：**0 matches**
- **TypeScript 类型检查**（`npm run typecheck > ../logs/w4d-tsc.log 2>&1`）：**exit 0**
- **前端单元测试**（`npx vitest run > ../logs/w4d-vitest.log 2>&1`）：**6 test files passed, 46 passed (46)**（2.76s）
  - `api.test.ts` (5)、`format.test.ts` (7)、`copilot-research-card.test.tsx` (1)、`copilot-personal.test.tsx` (3)、`copilot-stock-research.test.tsx` (10)、`copilot.test.tsx` (20)
- **生产构建与拆包检查**（`npm run build > ../logs/w4d-build.log 2>&1`）：**exit 0**，**0 条 `> 500 kB` 告警**：
  - `vendor-react`: `221.81 kB` (gzip `69.00 kB`)
  - `vendor-charts`: `172.51 kB` (gzip `55.75 kB`)
  - `vendor-markdown`: `167.96 kB` (gzip `50.98 kB`)
  - `index` (main entry): `35.65 kB` (gzip `14.37 kB`)
  - `copilot-stock-research`: `18.32 kB` (gzip `6.92 kB`)
  - `copilot-personal`: `11.16 kB` (gzip `3.98 kB`)
  - `copilot-watchlist`: `10.93 kB` (gzip `4.12 kB`)
  - `charts`: `4.33 kB` (gzip `2.09 kB`)

## 严格负边界确认

- 未修改任何 `backend/` 文件。
- 未引入任何新的第三方依赖（`frontend/package.json` 零新增）。
- 未运行后端 `pytest`；全部高输出日志已重定向至 `logs/`。
