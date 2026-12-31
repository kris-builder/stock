# Spec 0005: 个人投资搭子 Agent（Phase 4 初始产品规格 — 已由 0006 与瘦身蓝图替代）

- **Status**：`Superseded`（历史 Phase 4 P0 底座规格，仅作背景参考；**当前活跃契约请以 [0006-agent-runtime-resilience.md](0006-agent-runtime-resilience.md)、[ARCHITECTURE.md](../ARCHITECTURE.md) 及 [repo-wide-slimming-blueprint.md](../../.planning/backlog/repo-wide-slimming-blueprint.md) 为准**）
- **保留不变的产品底线**：
  1. 面向个人投资者，覆盖**任意 A 股个股与 ETF**；
  2. **不荐股、不自动下单**，输出附研究辅助提示；
  3. **零数值幻觉**：硬行情与财务指标由确定性 Python/`Decimal` 计算，严禁 LLM 心算；
  4. **全溯源引证**：结论附真实来源标题、链接与发布时间，无证据如实说明。
- **已废弃的旧设计（禁止再参照）**：
  - 双 Redis 物理隔离（Wave 1 迁出，彻底 0 Redis）；
  - FastMCP 工具壳（Wave 2 改为单一 Pydantic 工具注册表，未来按需外挂 MCP）；
  - 公告默认向量混合 RAG（Wave 2 暂缓，改按需直查 + 本地 PDF 翻页读）；
  - Phase 1–3 遗留量化回测/模拟盘/ML 模块（Wave 1 彻底清理）。
