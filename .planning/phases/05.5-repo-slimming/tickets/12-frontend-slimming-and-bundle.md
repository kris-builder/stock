# 12-frontend-slimming-and-bundle — 前端一键直跑 + 方案 B 研报 + 单通道同步 + 拆包与测试瘦身（Wave 4D）

- **所属波次**：`.planning/phases/05.5-repo-slimming/`（Wave 4D）
- **关联文档**：`.planning/backlog/ticket05c-research-launch-simplification.md`、`.planning/backlog/ticket05c-report-reader-simplification.md`、`.planning/backlog/ticket05c-frontend-tests-bundle-and-bugfixes.md`、`.planning/backlog/ticket06-proactive-and-personal-simplification.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`11-db-table-consolidation`（Wave 4C）

## 必读指针（按需切片，禁止全仓乱翻）

- `AGENTS.md`、`.planning/STATE.md`
- `.planning/backlog/ticket05c-research-launch-simplification.md`、`.planning/backlog/ticket05c-report-reader-simplification.md`、`.planning/backlog/ticket05c-frontend-tests-bundle-and-bugfixes.md`、`.planning/backlog/ticket06-proactive-and-personal-simplification.md`
- `backend/copilot/api.py`（核对 4A/4B/4C 落地后的最终接口路径与字段）
- `frontend/src/copilot-api.ts`、`frontend/src/copilot-workbench.tsx`、`frontend/src/copilot-research-monitor.ts`、`frontend/src/copilot-stock-research.tsx`、`frontend/src/copilot-research-editor.tsx`、`frontend/src/copilot-research-report.tsx`、`frontend/src/copilot-research-model.ts`、`frontend/src/copilot-research.tsx`、`frontend/src/copilot-personal.tsx`、`frontend/src/copilot-watchlist.tsx`、`frontend/vite.config.ts`、`frontend/package.json`

## 修改范围与负边界

- **工作树**：独立 Wave 4 工作树（分支 `refactor/p5.5-wave4-slimming`）
- **允许修改/新增/删除的文件**：
  - `frontend/src/copilot-*.{ts,tsx,css}`、`frontend/src/*.test.tsx`、`frontend/vite.config.ts`、`frontend/package.json`
  - 删除已废弃的 `frontend/src/copilot-research-editor.tsx`（405 行乐观锁草稿计划编辑器）
  - 新增独立个人中心/提醒测试 `frontend/src/copilot-personal.test.tsx`，瘦身 `frontend/src/copilot-stock-research.test.tsx`
- **严禁触碰（负边界）**：
  - 严禁修改任何 `backend/` 文件（如发现后端契约缺口先汇报协调者，不要私改后端）
  - 严禁引入新的第三方重依赖（复用已有 `react` / `react-markdown` / `remark-gfm` / `lightweight-charts`）
  - 严禁在开发线程跑后端 `pytest`

## What to build

1. **一键直跑 + 极简档位（删除 `copilot-research-editor.tsx`）**：
   - 删除 405 行重型草稿编辑器（乐观锁版本冲突比对 UI、“预算只降不升”提示、常驻秒级历史复盘时间选择器、教用户写“网页/公开搜索”的文案补丁、重复的 3 个大文本框）。
   - 在 `copilot-stock-research.tsx` 实现极简一键直跑表单：选股票（复用搜索/自选跳转 `seed`）+ 一句话研究问题 + 极简档位选择（`快查 quick` / `深度 deep`）+ 可选数据源简单勾选 → 直接调用 `POST /api/copilot/research/start` 一键启动并进入实时任务进度视图。

2. **方案 B 高熵减研报阅读器（`copilot-research-report.tsx` + `copilot-research-model.ts`）**：
   - 首屏收敛为 4–5 个清晰决策板块：
     1. **一句话核心判断** + 截止/生成上海时间；
     2. **关键行情/财务硬指标卡**（如有）；
     3. **高熵减研报正文**（优先用 `react-markdown` + `remark-gfm` 渲染 `markdown_report`；若旧报告无 `markdown_report` 则优雅降级渲染 `summary` / 论点 / 风险，绝不白屏）；
     4. **关键风险与待核对点**；
     5. **编号来源清单**（只要证据有 `document_id` 即统一显示“下载归档 PDF 原件”，不再强绑定 `cell` 字段）。
   - 极简追问与历史对比：
     - 砍掉“复制本章节稳定链接”和复杂追查拼串模板（彻底消灭 `在第 undefined 页` Bug），保留清晰的一键 **“带本报告回主对话继续聊”** 入口；
     - 砍掉每次拉 100 份报告拼版本树与前端规则 Diff（删除 `branches` / `compareReports` / `followQuestion`），改为轻量 **历史报告时间列表** + 按需点击 **“让 AI 对比上一版变化”**（调用 `POST /api/copilot/research/reports/{id}/compare` 展示自然语言差异结论）。

3. **个人中心与关注轻提醒极简化（`copilot-personal.tsx` + `copilot-watchlist.tsx`）**：
   - **个人记忆（2+1 备忘录）**：按 `画像 profile` / `核心偏好 core` / `历史经历 episode` 分组展示，随手新建/编辑/删除 + 单步撤销按钮（调 `/memory/{id}/undo`）；彻底移除候选审批队列、确认/拒绝按钮与合并预览弹窗。
   - **关注清单与提醒流**：
     - 合并进自选/个人中心：对任意标的只需 2 项操作——填写一句话自然语言“关注要点” + 开关“开启异动/公告提醒”（调 `PATCH /watchlist/{symbol}`；静默时段/日上限折叠在“默认设置”里不占主屏）；彻底删除 L1–L4 自主等级表单、4 指标支持/反证阈值表单、美元预算框与原始 JSON `<pre>` 预览；
     - 站内提醒流展示：标题 + **LLM 2 句人话快评** + 真实来源外链 + 已读/忽略 + **“一键展开深研”**按钮（调 `POST /notifications/{id}/deep-research` 直接跳转至新建研究任务）。

4. **单通道状态同步 + 3 个遗留小 Bug 收口**：
   - 砍掉 3 套冲突定时器：
     - 删除 `copilot-workbench.tsx` 30 秒独立铃铛 `setInterval`；
     - 删除 `copilot-research.tsx` `[1200, 4000, 10000]` 延迟补拉定时器；
     - 将 `copilot-research-monitor.ts` 的 2s + 5s 双轮询合并为**唯一按需单通道轮询**（仅当存在活跃研究任务时轮询，所有任务进入终态后立即停表，零空转）；切换页面或任务状态变化时顺带刷新未读提醒角标。
   - 修复 3 个遗留 Bug：
     - 错误码统一 `toLowerCase()` 归一化映射（修复后端大写 `TIMEOUT` 显示为通用“执行失败”的问题）；
     - 移除 `在第 undefined 页` 与“最近 20 条漏捞”逻辑。

5. **按需拆包懒加载 + 测试瘦身拆分**：
   - 使用 React 原生 `React.lazy` + `Suspense` 对重型视图和图表（`charts.tsx` / `StockResearch` / `Personal` / `WatchlistPage`）做按需代码拆分，配合 `vite.config.ts` `manualChunks`（如将 `lightweight-charts`、`react-markdown` 拆分），确保 `npm run build` **彻底消除 Vite `> 500 kB` 超大包告警**！
   - 测试瘦身与拆分：
     - 精简 `frontend/src/copilot-stock-research.test.tsx`，删除绑死在草稿编辑器、版本冲突、预算只降不升与规则 Diff 的旧断言，围绕“一键直跑 + 单通道任务监控 + 方案 B 研报 + AI 对比上一版 + 错误码归一化”写薄核心测试；
     - 新增独立 `frontend/src/copilot-personal.test.tsx`，覆盖 2+1 备忘录增改删撤销、关注清单 2 项配置、轻提醒 2 句快评展示与“一键展开深研”；
     - 同步检查并确保 `frontend/src/copilot.test.tsx`、`api.test.ts`、`format.test.ts` 全部绿灯。
   - 写入 `.planning/phases/05.5-repo-slimming/12-SUMMARY.md`（无 BOM UTF-8）并 `git commit`。

## 确定性前置验证命令（秒级，全绿后才准交付审查）

1. 零旧重控件/旧定时器残留核查：`Select-String -Path frontend/src/copilot-*.ts,frontend/src/copilot-*.tsx -Pattern "compareReports|followQuestion|setInterval|1200, 4000, 10000|merge-preview|hypothesis_updates"`（零匹配）
2. 前端 TypeScript 类型检查 + 单测 + 生产构建（输出重定向至 `logs/`）：
   - `Set-Location frontend; npm run typecheck > ../logs/w4d-tsc.log 2>&1`
   - `Set-Location frontend; npx vitest run > ../logs/w4d-vitest.log 2>&1`
   - `Set-Location frontend; npm run build > ../logs/w4d-build.log 2>&1`
3. 确认 `logs/w4d-build.log` **无任何 `Some chunks are larger than 500 kB` 告警**。

## Acceptance criteria

- [ ] 405 行草稿编辑器已删除，个股深度研究实现“选股 + 一句话问题 + 极简档位”一键直跑。
- [ ] 方案 B 高熵减研报优先渲染 `markdown_report` + 来源统一 PDF 下载 + AI 对比上一版；个人中心收敛为 2+1 备忘录 + 2 项轻关注 + 2 句快评轻提醒（含“一键展开深研”）。
- [ ] 消除 3 套冲突轮询与 3 个遗留 Bug，`npm run typecheck`、`npx vitest run`、`npm run build` 全绿且无 `> 500 kB` 告警。
