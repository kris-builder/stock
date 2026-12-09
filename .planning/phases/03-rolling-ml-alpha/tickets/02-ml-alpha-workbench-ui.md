# 02-ml-alpha-workbench-ui — 滚动机器学习量化模型工作台

- **所属阶段**：`.planning/phases/03-rolling-ml-alpha/`
- **关联 Spec**：`docs/specs/0004-rolling-ml-alpha-engine.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`None`

## 必读文档指针

- **Spec 章节**：`docs/specs/0004-rolling-ml-alpha-engine.md`（`L1–L81`）
- **锁定契约**：`.planning/phases/03-rolling-ml-alpha/CONTEXT.md`（投资人可见面 vs 内部参数面）、`.planning/phases/03-rolling-ml-alpha/API_CONTRACT.md`（`L1–L184`）

## 并行隔离边界

- **工作树 / 分支**：从 `phase/03-rolling-ml-alpha` 检出独立工作树与分支 `feat/p3-02-ml-alpha-workbench-ui`
- **独占 / 共享文件**：**仅限**修改 `frontend/` 下文件。**严禁**触碰 `backend/`、`pyproject.toml`、`docs/` 或 `.planning/`。
- **端口 / 隔离**：前端独立 dev/test 端口 `15173`，严格依据 `API_CONTRACT.md` 与隔离 HTTP Transport / Demo Transport 开发

## What to build

1. 在 `frontend/` 类型契约、API 客户端与 Demo Transport 中接入 Phase 3 ML 接口（`listMlModels`、`getMlModel`、`trainMlModel`、`evaluateMlModel`、`promoteMlModel`）。
2. 新增主导航页签 **“量化模型”**：
   - **训练配置表单**：支持填写模型名称、选择 `Ridge 线性` 或 `LightGBM 树模型`、多选 ETF 标的池（至少 3 只）、起止日期、滚动窗口模式（`expanding` / `rolling`）与样本长度、持有期/重训间隔、`top_k` 与单标上限。
   - **投资人可见诊断与曲线视图**：展示样本外总收益/年化/夏普/最大回撤（严格遵循既有格式化函数 2 位小数/百分比）、样本外 `RankIC` / `RankICIR`（`null` 时显示 `—`）、内外盘 IC 衰减提醒、复用到既有图表组件的样本外净值 vs 基准对比曲线，以及 Top 中文可读特征贡献水平条。
   - **门禁与晋升操作区**：提供“运行稳健性门禁”与“一键晋升模拟盘”按钮并正确处理幂等键与业务报错（Wave 2 未上线前清晰透传服务端错误提示）。
   - **严格零内部面泄露、零前端账本计算**：禁止显示任何因子原始公式、缩放器参数或自行在前端重算任何绩效指标。
3. 补齐 Vitest 契约与组件渲染测试，通过类型检查、单测与生产构建。

## Acceptance criteria

- [ ] **场景 1（训练与详情展示）**：用户可通过表单提交训练请求，模型列表与详情卡片准确渲染中文状态、2 位小数绩效、样本外净值曲线及 Top 特征贡献榜。
- [ ] **场景 2（真实 `null` 展示与零公式泄露）**：当 `oos_rank_ic_mean` 或 `oos_rank_icir` 为 `null` 时页面明确显示 `—` 而非 `0.00`；页面 DOM 与源码中无任何算子 `formula` 字段展示或前端绩效计算。
- [ ] **场景 3（契约与构建绿灯）**：`npm run typecheck`、`npx vitest run` 与 `npm run build` 全绿，且 API 客户端字段名与 `API_CONTRACT.md` 100% 对齐。
