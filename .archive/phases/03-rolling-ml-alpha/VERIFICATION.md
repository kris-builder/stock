# Phase 03 Verification — 独立交叉审查与真实数据验收

## Wave 1 独立交叉审查（`APPROVED`）

- **跨切片文件与迁移隔离**：`01` 仅修改 `pyproject.toml`、`backend/migrations/009_ml_model.sqlite.sql`、`backend/quant/ml_*`、`backend/app.py`、`backend/tests/test_ml_alpha.py`；`02` 仅修改 `frontend/`，Migrations `001`–`008` 零触碰。
- **跨切片 DTO 与契约一致性**：前后端字段、枚举（`ridge`/`lightgbm`、`expanding`/`rolling`、`TRAINED`/`VERIFIED`/`GATE_FAILED`/`PAPER_ACTIVE`）、`Idempotency-Key` 错误码及可空 `null` 语义与 `API_CONTRACT.md` 逐项一致。
- **防泄漏与隐私边界核查**：
  - 每次重训严格满足 `max_label_date <= signal_date`；未来行情扰动测试证实当期权重逐字节不变。
  - `SimpleImputer(strategy="median")` 与 `StandardScaler` 仅在折内 `fit`。
  - 全链路接口与前端 DOM 零 `formula` 或缩放器内部参数外泄；前端零账本计算且缺省 IC 正确显示 `—`。
- **真实 5-ETF 485-Bar Smoke Gate**：`Ridge` 与 `LightGBM` 均在真实日线上完成 18 次严格隔离重训与 360 天样本外净值撮合，输出真实诊断数值并暴露合理风险与过拟合差异。

## Wave 2 独立审查（`APPROVED`）与回归验收

- **跨模型只读审查**：4 项门禁全部通过，确认零修改 `frontend/`、`docs/` 与历史迁移，前后契约（`MLGateReport`、`MLPromoteResponse`）与错误码完全对齐。
- **因果隔离与事务原子性**：
  - 模拟盘 `run-eod` 多日连续重训经未来行情扰动对比证实对结算日之后价格逐字节免疫，周期边界（`retrain_every_days`）、`RiskOverlay`、`/reviews` 与同日重放全部通过实测。
  - `promote` 在 SQLite `BEGIN IMMEDIATE` 内原子校验幂等回执与门禁并并发去重。
- **真实 5 只 ETF Wave 2 Smoke Gate**：实测 `ridge_default`（6 组扰动）、`lgbm_default`（8 组扰动）与 `ridge_conservative`（6 组扰动）均准确产出 `GATE_FAILED` 与详细原因，并触发 `/promote` `422 GATE_NOT_PASSED` 拦截；全程零 `formula` 或缩放器内部信息外泄。
- **全量回归水位**：后端 `165 passed`，前端 `46 passed` 且构建通过。
