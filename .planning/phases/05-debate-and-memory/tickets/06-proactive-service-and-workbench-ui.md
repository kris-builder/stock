# 06-proactive-service-and-workbench-ui — 确定性触发主动服务、完整工作台 UI 与真数据端到端冒烟

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`planned`
- **Blocked by**：`05-research-subagents-and-debate`

## 必读文档指针

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L49–L53`）
- **产品规格**：`docs/specs/0005-personal-investment-copilot.md`（`L14–L24`、`L43–L47`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，重点切片 `L24–L29`、`L70–L85`）

## 并行隔离边界

- **工作树 / 分支**：基线已合入 `05` 的 `main`；新分支 `feat/05-06-proactive-service-workbench-ui`
- **独占 / 共享文件**：PG 迁移 `009_proactive_notifications.sql`（`copilot_uuidv7()` 主键）、`backend/copilot/proactive.py`、前端完整单主窗工作台 UI + Vitest 组件测试 + 真实数据端到端冒烟报告

## What to build

完成 Personal Agent 差异化核心能力——“在合适的时候主动找你”以及完整可自用的单主窗工作台闭环：

1. **确定性监控触发 + 历史观点关联（严禁 LLM 常驻轮询盯盘）**：
   - 行情异动阈值、自选新公告与活跃 `Goals` 到期检测 100% 由确定性 Python 调度程序执行；
   - 仅当命中实质事件时才触发研究 Agent 核对事实并检索用户 `Core Memory` / `Daily Memory` 中的相关历史观点，形成候选主动线索。
2. **L1–L4 自主性分级与防骚扰三道门禁（`009_proactive_notifications.sql`）**：
   - L1–L2 自动整理记忆与关联线索，L3 在已授权 `Goals` 范围内发起研究与提醒，L4（新增长期外联/付费/交易操作）硬拦截需显式授权；
   - 主 Agent 做通知价值判定，且叠加三道确定性硬护栏：① 免打扰时段（默认 `22:00–08:00 Asia/Shanghai`，可配）；② 每日主动打扰上限（`COPILOT_PROACTIVE_DAILY_LIMIT=3`，可配）；③ 基于 `(goal_id/symbol, event_fingerprint)` 的 24h 去重冷静期；
   - 值得提醒的消息写入 `proactive_notification`（并可进入主聊天流或待处理建议区，供用户点“展开研究”或“忽略”）。
3. **单主窗完整工作台 UI（React + Vite + Vitest）**：
   - 单一无限滚动主聊天窗（刷新自动恢复 + 按 `before_seq` 上翻历史 + 生成中“停止生成”按钮）；
   - 轻量侧边/抽屉视图：`Memory`（查看/编辑/确认候选/遗忘）、`Goals & Tasks`（查看长期目标与后台研究进度）、`Artifacts & Reports`（查看研究报告与主动建议）；
   - 补齐 Vitest 组件测试、前端 TypeScript 校验与生产构建。
4. **全链路真实数据与真实 DeepSeek 端到端冒烟**：
   - 用真实标的（如 `515880.SH` / `600519.SH`）与真实 DeepSeek 跑通核心主链：**自然交流 → 沉淀记忆 → 无感翻页 → 隔日续聊 → 派发研究子任务 → 确定性事件触发主动关联**，如实记录 5 项成本/延迟指标并落盘至 `SUMMARY.md`。

## Acceptance criteria

- [ ] **场景 1（确定性触发与防骚扰门禁）**：无事件触发时零 LLM 盯盘调用；命中事件且关联到用户历史观点时产出主动建议；重复事件 24h 内去重、免打扰时段延后、超过日频上限被硬拦截、L4 动作未授权被拒绝。
- [ ] **场景 2（完整前端工作台流转）**：Vitest 覆盖主聊天无限上翻、停止生成、Memory 编辑/确认/遗忘、Goals 列表、研究报告查看与主动建议操作；前端 `typecheck`、`vitest` 与 `build` 全绿。
- [ ] **场景 3（全套回归与真数据 5 指标冒烟）**：后端 `pytest`、前端测试与构建、`node scripts/sync-doc-toc.mjs --check` 全绿；真数据冒烟记录单任务成本、调用次数、缓存未命中 Token、TTFT P95 与跨段连续性。
