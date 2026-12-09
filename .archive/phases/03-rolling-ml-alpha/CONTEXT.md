# Phase 03 Context — Python 滚动机器学习多因子引擎

> 本文件由主协调者在派工前锁定所有架构与接口拍板边界，开发与审查必须严格遵守。

## 1. 阶段目标与边界

- **业务目标**：在 Phase 1–2 确定性撮合、Qlib 27 因子库与真 LLM 闭环底座上，构建 `Ridge` + `LightGBM` 滚动/扩展机器学习多因子引擎、真实 OOS IC/RankIC/ICIR 诊断、Walk-Forward 与 ±10% 超参稳健性门禁及模拟盘因果重训闭环。
- **测试接缝**：
  - **主接缝**：FastAPI HTTP 入口（仅最外缘 Stub 行情源，后端真实运行 `scikit-learn` / `lightgbm`、DuckDB/SQLite 与 `step_session`）。
  - **次接缝**：前端 Vitest + 隔离 HTTP Transport 契约与渲染测试。
- **投资人可见面 vs 内部参数面**：
  - **可见面**：模型类型与门禁状态、样本外总收益/年化收益/夏普/最大回撤（2 位小数或百分比）、样本外 `RankIC` / `ICIR`（样本不足真实显示 `—`）、IC 衰减提示、Top 中文可读驱动特征贡献榜、净值曲线与一键晋升模拟盘。
  - **内部面（严禁接口暴露或页面展示）**：27 个底层因子数学公式表达式、折内缺失填补中位数与缩放器均值/方差、逐日原始特征矩阵、超参 ±10% 扰动中间折运行细节。

## 2. 已锁定的设计决策（Locked Decisions）

| 编号 | 决策主题 | 最终拍板结论 | 拒绝的替代方案与原因 |
| --- | --- | --- | --- |
| `DEC-01` | 迁移号与目录隔离 | 复用 Migrations `001`–`008` 不可修改；Phase 3 新增 `009_ml_model.sqlite.sql` 独占归属 `01-ml-dataset-and-rolling-engine` | 禁止不同分支共用或修改既有迁移编号 |
| `DEC-02` | 严格标签隔离与折内拟合 | 前瞻持有期 `H ∈ [1, 20]`；重训信号日 `t` 仅使用满足 `label_date <= t` 的完整标签样本；中位数填补与 `StandardScaler` 仅在折内 `fit` | 禁止使用未来截面行做全样本标准化或未封口标签 |
| `DEC-03` | 确定性模型与配置器 | `Ridge(alpha=1.0)` 与 `LGBMRegressor(random_state=42, n_jobs=1, verbosity=-1)`；按 `score > min_score` 取 `top_k` 正值/等权加权且单标的 `<= max_weight`，不满足条件持有现金 | 禁止非确定性随机树、裸做空或绕过 `step_session` |
| `DEC-04` | 真实诊断缺省语义 | 每日截面 `< 3` 只有效标的或预测方差为 0 时该日 IC 不计入；有效日期 `< 2` 或 IC 标准差为 0 时 `IC` / `ICIR` 均返回 `null` | 严禁把零方差或样本不足伪装成 `0` 或极大值 |
| `DEC-05` | Wave 1 真实数据 Smoke 门禁 | Wave 1 收尾即使用本地 5 只真实 ETF 485 根日线（复制到隔离 `.scratch/` 防 DuckDB 写锁）同时验证 `Ridge` 与 `LightGBM` | 禁止等到 Wave 2 才首次接入真实行情数据 |

## 3. 范围之外

- 沪深 300 / 中证 500 个股池、美股适配、深度学习网络与飞书/邮件日报推送（留在 `.planning/backlog/`）。
