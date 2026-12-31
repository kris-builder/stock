# 04-three-layer-storage-and-financials-fix — 独立只读审查结论（Wave 2B）

- **结论**：`APPROVED`（一次通过，0 项 P0 阻塞）
- **开发角色**：`codex/gpt-6.3-astra (high)`
- **独立只读审查角色**：`antigravity/gemini-helium (high)`
- **前置确定性门禁**：`ruff=0`、`py_compile=0`、25 项定向单测与 PG16 幂等迁移验证通过、600519.SH 冷启动财报实测通过、`sync-doc-toc=0`、保护文件零越界。

## 审查摘要

- **P0（阻塞）**：无。
  - `011_wave2_storage_slimming.sql` 幂等安全，删除 `raw_bytes` 同时安全移除 SHA-256 `CHECK` 约束，`visible_document()` 完全兼容。
  - 磁盘 PDF 原子落盘 + `resolve(strict=True)` 路径穿越与 SHA-256 校验严密；单写 `announcement_chunk`（`parent_id IS NULL`）与 `announcements.py` 全文检索兼容。
  - 冷启动财报按需拉取生效，移除 `updated_at <= end` 后仍严守 `published_at` 与 15:00 收盘估值口径；公告向量默认关闭且显式注入路径完整保留。
- **P1（非阻塞，顺手在热复用 Wave 2C 线程内处理）**：
  - `research_sources.py:226-230`：`except` 不吞 `TimeoutError`，刷新异常且已有旧 `rows` 时回退旧快照。
  - 同步 6 处既有测试的末版迁移断言至 `011_wave2_storage_slimming.sql`，确保远程全量 CI 一次全绿。
