# Phase 02 Context — 经典因子库、自进化记忆与多专家风控闭环

> 本文件由主协调者在派工前锁定所有架构与接口拍板边界，开发与审查必须严格遵守。

## 1. 阶段目标与边界

- **业务目标**：在 Phase 1 确定性底座之上引入 Qlib 无量纲安全因子库与回测/模拟盘共享单步引擎、RD-Agent 跨运行假设记忆池、TradingAgents 四角色风控辩论（含 `EvidenceStore` 强制引证防幻觉）以及财搭子式异动雷达与自然语言归因复盘。
- **包含范围**：Spec `docs/specs/0003-alpha-wheels-and-agent-loop.md` 全部 6 张垂直切片（3 个可并发 Wave）。
- **排除范围**：美股 `MarketAdapter` 实装、沪深 300/中证 500 个股池与财报清洗、飞书/邮件定时日报、真实券商实盘执行、高频/做空/杠杆（均留在 `.planning/backlog/`）。

## 2. 已锁定的设计决策（Locked Decisions）

| 编号 | 决策主题 | 最终拍板结论 | 拒绝的替代方案与原因 |
| --- | --- | --- | --- |
| `DEC-01` | 迁移号分段锁死 | Phase 1 Migrations `001`–`005` 不可修改；Phase 2 严格串行分配：`006` 归 `03-research-knowledge-memory`、`007` 归 `04-multi-expert-risk-debate`、`008` 归 `06-paper-stepper-overlay-and-reviews` | 不允许同 Wave 多分支抢占同一迁移号 |
| `DEC-02` | 安全因子沙箱暴露契约 | 受控沙箱通过白名单只读模块 `quant_factors` 暴露预置因子，完整兼容原有 `generate_target_weights(history_df, current_positions, params)` 签名 | 禁止放宽 AST 文件/网络权限或允许全局全量行情透传 |
| `DEC-03` | 统一单步引擎与风控叠加 | 抽取独立 `step_session` 单步推进函数，支持在调仓前叠加可选 `RiskOverlay`（`exposure_scale ∈ [0, 1]` 与 `symbol_caps ∈ [0, 1]`）；回测循环与模拟盘日终共享该函数 | 拒绝回测与模拟盘各自维护两套信号缩放/目标股数推导逻辑 |
| `DEC-04` | 外部证据 Fail-Loud 与引证拦截 | `EvidenceProvider` 异常必须显式返回 `502 EVIDENCE_SOURCE_ERROR`；收紧仓位但缺失有效 `evidence_ids` 返回 `422 EVIDENCE_REQUIRED`；缩放参数越界返回 `422 INVALID_RISK_OVERLAY` | 严禁在检索失败时静默降级为“无利空满仓” |
| `DEC-05` | Phase 1 模拟盘向后兼容 | 日终结算请求新增可选字段 `apply_risk_overlay` 默认 `false`；未启用时所有历史 Phase 1 行为与 65 条后端测试 100% 保持通过 | 避免破坏 Phase 1 既有契约测试 |

## 3. 待确认假设（Open Assumptions）

- 暂无（所有契约边界与并发隔离已经在 `API_CONTRACT.md` 锁定）。
