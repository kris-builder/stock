# 04-workbench-runtime-ui-and-e2e-smoke — 投研工作台最小交互联动与真数据端到端冒烟

- **所属阶段**：`.planning/phases/05-debate-and-memory/`
- **关联 Spec**：`docs/specs/0006-agent-runtime-resilience.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`03-run-control-cancel-mutex-and-dual-queues`

## 必读文档指针

> 仅填 `docs/` 与 `docs/specs/` 的精准章节行号，不写易过期的源码路径。

- **Spec 章节**：`docs/specs/0006-agent-runtime-resilience.md`（`L125–L165`）
- **产品规格**：`docs/specs/0005-personal-investment-copilot.md`（`L14–L24`、`L43–L47`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，重点切片 `L24–L29`、`L70–L85`）

## 并行隔离边界

- **工作树 / 分支**：基线已合入 `03` 的 `main`；新分支 `feat/05-04-workbench-runtime-ui-smoke`
- **独占 / 共享文件**：独占前端投研工作台契约、API 客户端、交互组件、样式与 Vitest 组件测试，以及 Phase 5 Wave 1 阶段验证文档更新（`SUMMARY.md`、`STATE.md`、`docs/` 同步检查）
- **端口 / 测试库隔离**：端到端冒烟使用本地运行中的 PG16、双 Redis 与后端服务，日志重定向至 `logs/`

## What to build

打通 Phase 5 Wave 1 的前端极简可见面与全链路真实数据验证，完成从底层运行时到用户手边交互的端到端闭环：

1. **前端接口与 SSE 事件适配**：对接 `GET /api/copilot/conversations/{conversation_id}/messages`、`POST /api/copilot/chat/cancel/{run_id}`、`POST /api/copilot/chat/{run_id}/steer` 与 `POST /api/copilot/chat/{run_id}/follow-up`，正确解析并渲染 `turn_start`、`steer_applied`、`run_cancelled` 及 `409 (SESSION_BUSY)` 提示。
2. **单主窗无限滚动工作台交互**：
   - 投研页保持单一连续主搭子聊天窗（刷新自动拉取 `/conversations/main/messages` 并支持按 `before_seq` 游标无限向上加载历史，不暴露强制“开新对话”或多聊天窗切换负担），提供轻量投研场景快捷提问胶囊（财报拆解 / 盘面异动 / 自选日报）降低空白页门槛。
   - 生成过程中显示“停止生成”按钮（触发 `cancel/{run_id}`），运行中输入框支持选择“插话纠偏（`steer`）”或“排队续问（`follow-up`）”直接提交，无需干等当前流结束。
3. **真实数据与真实大模型端到端冒烟**：在全部后端单测、前端 Vitest 测试与前端构建全绿后，用真实 A 股/ETF 标的（如 `515880` / `600519`）与真实 DeepSeek 流式接口跑通多轮追问、成本/延迟 5 项观测指标（单任务成本、模型调用次数、缓存未命中 Token、TTFT、跨 Epoch 连续性）、运行中取消与排队续问实测，核对真实日期、条数、事件流与耗时并记录到阶段 `SUMMARY.md`。

## Acceptance criteria

- [ ] **场景 1（单主窗历史恢复与场景胶囊）**：前端组件测试验证页面加载与刷新后自动拉取 `/conversations/main/messages` 连续恢复历史记录，点击场景快捷胶囊可一键发起投研提问。
- [ ] **场景 2（运行中停止、插话与续问 UI 流转）**：前端组件测试验证流式生成期间可点击停止调用 `cancel/{run_id}` 并展示已中止状态；可提交 `steer` 与 `follow-up` 并在收到 `steer_applied` / `turn_start` 时正确更新气泡与卡片；遇 `409` 时给出清晰提示而非白屏报错。
- [ ] **场景 3（全套构建与回归）**：后端 `pytest`、前端 `vitest` 与生产构建、`node scripts/sync-doc-toc.mjs --check` 全部通过（高输出日志重定向至 `logs/`）。
- [ ] **场景 4（真数据端到端冒烟门禁）**：以真实标的（`515880` / `600519`）与真实 DeepSeek 跑通端到端验证，在阶段 `SUMMARY.md` 如实记录真实返回日期、事件序列、耗时及“原版源码 vs 本项目实现差异自查表”。
