# 02-market-anomaly-radar — 财搭子式量价与回撤异动雷达

- **所属阶段**：`.planning/phases/02-alpha-and-wheels/`
- **关联 Spec**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`
- **Status**：`ready-for-agent`
- **Blocked by**：`None`

## 必读文档指针

- **Spec 章节**：`docs/specs/0003-alpha-wheels-and-agent-loop.md`（`L27–L30`、`L38–L39`、`L68–L71`、`L78–L79`）
- **工程与架构**：`docs/ARCHITECTURE.md`（`L20–L35`）
- **锁定契约**：`.planning/phases/02-alpha-and-wheels/API_CONTRACT.md`（`L22–L50`）

## 并行隔离边界

- **工作树 / 分支**：从 `phase/02-alpha-and-wheels` 检出独立工作树与分支 `feat/p2-02-market-anomaly-radar`
- **独占 / 共享文件**：独占 `backend/market/` 异动扫描逻辑与新增测试文件；允许在 `backend/app.py` 仅追加 `GET /api/v1/market/anomalies` 路由（严禁改动同步/写队列/`backend/migrations/`）
- **端口 / 测试库隔离**：独立 `18007` 与隔离临时 DuckDB/SQLite 测试目录

## What to build

1. 在 `backend/market/` 实现只读异动雷达分析器：
   - 根据 `symbols`（缺省时优先取指定 `portfolio_id` 对应策略标的池或本地已有活跃标的）及 `as_of_date`（缺省取最近已同步交易日）扫描 DuckDB 前复权日线；
   - 检测单日涨跌幅绝对值 `>= 2.0%`（区分 `PRICE_SPIKE` 与 `PRICE_DROP`）、当日成交量相对前 20 个交易日均量比 `>= 1.8x`（`VOLUME_SURGE`），以及在传入 `portfolio_id` 时检测账户当前累计回撤 `>= 10.0%`（`DRAWDOWN_ALERT`）；
   - 每条异动附带 `severity`（`MEDIUM` / `HIGH`，如涨跌 `>= 4%` 或放量 `>= 2.5x` 或回撤 `>= 12%` 记 `HIGH`）、实测值与阈值对比、`summary` 及可直接点进研发对话的中文 `suggested_prompt`。
2. 在 `backend/app.py` 暴露 `GET /api/v1/market/anomalies` 路由，若指定 `portfolio_id` 不存在返回 `404 PORTFOLIO_NOT_FOUND`。

## Acceptance criteria

- [ ] **场景 1（多维异动精准命中）**：使用确定性行情与账户快照测试数据验证大涨 `PRICE_SPIKE`、大跌 `PRICE_DROP`、倍量放量 `VOLUME_SURGE` 与回撤超阈 `DRAWDOWN_ALERT` 均准确触发并按 `API_CONTRACT.md` 输出。
- [ ] **场景 2（边界与空窗处理）**：历史不足 20 日均量窗口时安全跳过 `VOLUME_SURGE` 不报错；无异常时返回空 `items: []` 与阈值说明；不存在的 `portfolio_id` 返回 `404 PORTFOLIO_NOT_FOUND`。
