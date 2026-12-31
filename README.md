# Personal Investment Copilot（个人投研搭子）

面向**本地单人投资者**的个人投研助手（单永久主对话 + 双入口个股深度研究），覆盖任意 A 股个股与 ETF。

## 核心设计理念

- **单一主对话 + 按需深研**：日常交流像个人搭子一样流畅直出；复杂个股分析一键启动后台深度研究（检索 → LLM 反思缺口 → 高熵减结构化研报），并可在主对话中随时追问。
- **精确数据与泛化推理分层**：行情日线、确定性 `Decimal` 财报、ETF 重仓权重与法定公告目录走 4–5 个通用只读数据原语；一切长尾、非结构化投研问题统一交给「独立 AI 搜索 API + 通用本地 PDF 翻页读 + 大模型推理」，不做点对点公司特判。
- **本地极简架构**：`FastAPI` + `LangGraph 1.x` + 官方 `openai` SDK + `React 19` + 单一 `PostgreSQL 16`（Phase 5.5 瘦身目标：彻底 0 Redis，核心表收敛至 ~8–10 张）。
- **合规底线**：不输出确定性荐股/目标价，不接入自动下单；所有结论附来源链接与披露时间。

## 仓库导览

```text
.
├── AGENTS.md                  # 多 Agent 协作唯一入口（<= 60 行）
├── docs/                      # 静态真相源（ARCHITECTURE / DATABASE / ENGINEERING / specs）
├── .planning/                 # 当前热记忆（STATE / ROADMAP / PROJECT / REQUIREMENTS / backlog）
├── backend/copilot/           # 后端主服务（FastAPI + LangGraph + 投研数据与研究引擎）
├── frontend/                  # Vite + React 19 单主窗工作台
├── scripts/                   # 开发启动、文档 TOC 同步与冒烟脚本
└── .github/workflows/         # CI 门禁（后端 pytest / 前端构建与单测 / 文档规范校验）
```

## 快速开发与规范校验

- 同步与校验文档目录索引：`node scripts/sync-doc-toc.mjs --check`
- 后端测试：`pytest backend/tests/ -v`
- 前端检查：`cd frontend && npm run typecheck && npx vitest run && npm run build`
- 详细演进蓝图见 [.planning/backlog/repo-wide-slimming-blueprint.md](.planning/backlog/repo-wide-slimming-blueprint.md) 与 [.planning/ROADMAP.md](.planning/ROADMAP.md)。
