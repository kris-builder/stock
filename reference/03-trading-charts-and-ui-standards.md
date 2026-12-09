# 03 — 专业金融 K 线图表与数值展示规范

> 源码实证来源：
> - `freqtrade/frequi`（`src/components/charts/CandleChart.vue` 759 行专业行情与交易标记渲染）
> - 本项目实盘浏览器验收与源码审计（`frontend/src/charts.tsx`、`frontend/src/diagnostics.tsx`、`frontend/src/paper.tsx`、`frontend/src/ui.tsx`）

---

## 1. 对当前 Phase 1 前端展示的 7 项具体缺陷诊断

对照 `frequi/CandleChart.vue` 及主流金融终端（同花顺/东方财富/TradingView）实测，我们当前 `frontend/src/charts.tsx` 等文件存在以下具体问题：

1. **只有裸蜡烛，没有成交量子图（Volume Pane）**：A 股 ETF 轮动与趋势判断高度依赖量价配合，目前 `charts.tsx` 只创建了单个 `CandlestickSeries`，完全丢弃了后端已经返回的 `volume` 字段。
2. **缺少均线系统叠加（MA5 / MA10 / MA20 / MA60）**：策略本身都在用均线和动量，但 K 线图上没有任何可开关均线参考，肉眼无法直观判断趋势与买卖时机是否合理。
3. **485 根 K 线被 `fitContent()` 压死成一团**：`charts.tsx:71` 无脑调用 `chart.timeScale().fitContent()`，把 2 年 485 根日线全部挤在一个屏幕宽度内，蜡烛变成细针，完全看不清实体、影线和跳空缺口，也没有 `1M / 3M / 6M / 1Y / ALL` 范围快捷切换与右侧留白。
4. **买卖点标记全量铺满文本导致严重遮挡**：`makeMarkers` 对 745 笔历史交易全部渲染 `text: trade.side` / `REJECTED · ...`，在权益曲线或 K 线上堆叠成一团文字糊块，而 `frequi` 仅在开启开关时绘制紧凑几何图形（三角/菱形）且详细原因放入悬停提示与下方明细表。
5. **水下回撤图（Underwater Plot）方向画反**：目前回撤以正数 `0.0516` 向上面积填充（看起来像上涨收益图），专业量化界水下回撤必须从 `0.00%` 顶部向下绘制负面积（`-5.17%`），视觉直观体现“水下深潜与修复过程”。
6. **配色未符合 A 股直觉且缺乏十字线联动 HUD**：当前采用低饱和粉红/青绿暗色，缺少 A 股清晰的红涨绿跌与涨跌幅百分比、成交量实时读取。
7. **未格式化高精度小数导致卡片换行与表格溢屏**：后端为资金精度返回 `0.179192053593433`、`98764.737531705000` 等十进制字符串，前端未做展示格式化，直接挤爆 KPI 卡片与持仓表格；此外诊断页还存在一处 React `key` 重复控制台报错。

---

## 2. 借鉴 `frequi/CandleChart.vue` 的成熟图表设计规范

在 `frequi/src/components/charts/CandleChart.vue` 中，值得直接吸收到我们 Lightweight Charts 工作台的 6 个核心模式：

1. **主图 + 副图垂直分区（`grid` / `scaleMargins`）**：
   - `frequi` 主图占上方 ~75–80%，成交量柱状图占底部固定副区（`SUBPLOTHEIGHT`），共用时间轴与十字光标。
   - 在 Lightweight Charts v5 中，可使用双 Pane（`addPane()` 或同一图表的 `priceScale('volume')` 设置 `scaleMargins: { top: 0.80, bottom: 0 }`，主图 `scaleMargins: { top: 0.06, bottom: 0.24 }`）实现零错位量价联动，成交量柱颜色严格随当日涨跌（`close >= open` 红涨、`close < open` 绿跌）。
2. **默认可视蜡烛数 + 右侧呼吸留白（`startCandleCount` + `scrollPastLength`）**：
   - `frequi` 默认仅聚焦展示最近 `startCandleCount` 根 K 线，并在最右侧预留 `scrollPastLength = 5` 根空白，避免最新 K 线贴死右轴。
   - 我们的工作台默认展示最近 **100 个交易日**（`setVisibleLogicalRange({ from: bars.length - 100, to: bars.length + 6 })`），顶部提供 `1M (22日) / 3M (66日) / 6M (132日) / 1Y (250日) / ALL` 一键切换，用户也可自由滚轮缩放与拖拽平移。
3. **可开关移动平均线（MA5 / MA10 / MA20 / MA60）**：
   - 在图例栏提供轻量复选开关，纯展示叠加计算由前端图表层对已加载 K 线收盘价生成展示级曲线（严禁涉及任何资金/收益计算）。
4. **紧凑信号标记与交互过滤**：
   - 图表顶部提供 `显示买卖点（仅成交 / 含拒单 / 隐藏）` 开关；标记使用精简图形（买入红色/青色向上箭头、卖出向下箭头、拒单橙色圆点）+ 简短缩写（`B` / `S` / `R`），当可见范围内交易数过多时避免渲染长文案遮挡 K 线；支持点击下方交易表行直接定位并高亮图表到对应交易日。
5. **专业水下回撤图（负轴向下）**：
   - 后端仍保持 `drawdown >= 0` 的契约字符串不变；图表层绘制时取负值 `-Number(point.drawdown) * 100`，`0.00%` 在顶部基准线，面积向下填充至 `-max_drawdown%`，图例与坐标轴格式化为 `-5.17%`。
6. **悬浮十字线交易员 HUD 信息栏**：
   - 图表顶部单行固定显示：`日期 · 开 · 高 · 低 · 收 · 涨跌幅(+1.23%) · 成交量(1.25亿/万手)` 及当前开启的 `MA5 / MA10 / MA20` 读数，涨跌动态着色，不因位数变化而左右跳动（`font-variant-numeric: tabular-nums`）。

---

## 3. 金融数值展示格式化统一标准（纯显示层，严禁篡改精度）

前端必须保留**零资金计算铁律**：格式化函数仅用于 UI 显示，同时在 DOM 元素设置 `title={rawDecimalString}` 以便鼠标悬停随时核对后端原始精确值：

| 数据类别 | 字段示例 | 格式化规则 | 展示示例 |
| --- | --- | --- | --- |
| **收益率 / 回撤 / 胜率 / 降幅** | `total_return`, `annualized_return`, `excess_annualized_return`, `max_drawdown`, `win_rate`, `return_pct` | 乘 100 转百分比，保留 **2 位小数**，涨跌带 `+`/`-` 号（回撤显式标 `-`） | `+17.92%` / `-5.17%` |
| **人民币金额** | `cash`, `equity`, `total_equity`, `market_value`, `total_commission`, `unrealized_pnl`, `slippage` | 千分位逗号分隔，保留 **2 位小数** | `¥117,919.21` / `-¥843.74` |
| **A 股 ETF 价格 / 成本** | `open`, `high`, `low`, `close`, `avg_cost`, `last_price`, `price` | A 股 ETF 最小变动价位 `0.001` 元，统一保留 **3 位小数** | `4.630` / `7.603` |
| **比率类指标** | `sharpe_ratio`, `turnover_annualized` | 保留 **2 位小数** | `1.32` / `24.52x` |
| **股数 / 天数 / 笔数** | `total_qty`, `available_qty`, `frozen_qty`, `total_trades`, `max_underwater_days` | 千分位整数 | `2,900` / `182 天` |
| **成交量（K 线 HUD）** | `volume` | 智能缩写（万 / 亿） | `1,245.6万` |
| **大模型成本（USD）** | `estimated_cost_usd` | 保留 **4–6 位小数**（小额不丢失精度） | `$0.0004` |
| **表格分页与精简** | 745 行历史成交明细 | 默认分页（每页 25–50 条）+ 按标的/状态（全部/仅成交/仅拒单）筛选，避免单页 DOM 撑爆 | — |
