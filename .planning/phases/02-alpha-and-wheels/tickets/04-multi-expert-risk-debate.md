# 04-multi-expert-risk-debate — TradingAgents 多专家风控辩论与引证防幻觉

- **所属阶段**：`.planning/phases/02-alpha-and-wheels/`
- **关联 Spec**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`03-research-knowledge-memory`

## 必读文档指针

- **Spec 章节**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`（`L24–L26`、`L37–L37`、`L63–L67`、`L76–L87`）
- **工程与架构**：`docs/DATABASE.md`（`L13–L47`）
- **锁定契约**：`.planning/phases/02-alpha-and-wheels/CONTEXT.md`（`DEC-01`, `DEC-04`）、`.planning/phases/02-alpha-and-wheels/API_CONTRACT.md`（`L83–L134`）

## 并行隔离边界

- **工作树 / 分支**：从 Wave 1 合入后的 `phase/02-alpha-and-wheels` 检出分支 `feat/p2-04-multi-expert-risk-debate`（与 `05` 前端切片并行，零目录重叠）
- **独占 / 共享文件**：独占 `backend/migrations/007_risk_debate_and_overlay.sqlite.sql`、多专家风控与 `EvidenceStore` 模块、新增测试文件，以及在 `backend/app.py` 接入风控路由与可选 `evidence_provider` 测试替身注入点（严禁修改 `frontend/` 或 `backend/migrations/008_*`）
- **端口 / 测试库隔离**：独立 `18009` 与隔离临时 SQLite/DuckDB 测试目录

## What to build

1. 新增 SQLite 迁移 `007_risk_debate_and_overlay.sqlite.sql` 创建 `evidence_record`、`risk_debate` 与 `risk_overlay` 表。
2. 定义外部证据防腐接口 `EvidenceProvider`（含默认开源/本地安全兜底实现与清晰异常契约）与 `EvidenceStore` 持久化校验器：
   - 外部检索失败时**必须 Fail-Loud 抛出 `502 EVIDENCE_SOURCE_ERROR`**，禁止静默返回空数组并签发满仓通过；
   - 将有效证据落库生成稳定 `evidence_id` 与 `content_hash`。
3. 构建四角色轻量化多专家风控辩论状态机（量化因子官、宏观情绪官、公告排雷官、首席风控官）：
   - 校验每条涉及外部事件或主张缩减仓位（`exposure_scale < 1.0` 或配置 `symbol_caps`）的观点与最终 `RiskOverlay`，缺失有效持久化 `evidence_ids` 时触发 `422 EVIDENCE_REQUIRED`；
   - 严格校验 `0.0 <= exposure_scale <= 1.0`、`0.0 <= symbol_caps[k] <= 1.0` 与 `expires_at > created_at`，越界触发 `422 INVALID_RISK_OVERLAY`。
4. 暴露 `POST /api/v1/risk/debates`（强制 `Idempotency-Key` 幂等）、`GET /api/v1/risk/debates/{debate_id}/stream`（SSE 支持 `Last-Event-ID` 断点续传与 `404 DEBATE_NOT_FOUND`）和 `GET /api/v1/risk/overlays/latest`。

## Acceptance criteria

- [ ] **场景 1（完整辩论与强制引证）**：通过 `EvidenceProvider` + `LLMProvider` Stub 发起幂等风控辩论，SSE 顺序输出专家节点与最终 `RiskOverlay`，随后 `GET /api/v1/risk/overlays/latest` 返回未过期叠加层与对应 `EvidenceRecord` 详情，Token/USD 成本非零准确落库。
- [ ] **场景 2（防幻觉与 Fail-Loud 边界）**：缺失 `evidence_ids` 的缩仓决议返回或发出 `422 EVIDENCE_REQUIRED` 且不写入有效叠加层；`exposure_scale > 1` 或 `< 0` 触发 `422 INVALID_RISK_OVERLAY`；`EvidenceProvider` 异常触发 `502 EVIDENCE_SOURCE_ERROR`；重复 `Idempotency-Key` 同体返回缓存响应、异体返回 `409 IDEMPOTENCY_KEY_CONFLICT`。
