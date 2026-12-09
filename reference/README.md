# 开源底座与个人投研 Agent 参考资料库（reference/）

> 本目录服务于「个人投资搭子 Agent」重塑与 **Pi Agent / 字节 DeerFlow 源码吃透共研**。旧版量化回测参考已随纯 Python 实验仓库剥离（独立保存在 `E:\stocknode\python-quant-lab\`）。

## 1. 本地一手源码对照仓库（`reference/repos/`，不入 Git 历史）

| 项目 | 仓库地址 | 核心学习重点 | 本地路径 |
| --- | --- | --- | --- |
| **`Pi Agent`** | https://github.com/earendil-works/pi | 极简 Harness 哲学、只留 4 个高内聚核心工具、干净上下文工程、Skills / MCP 扩展模型 | `reference/repos/pi` |
| **字节 `DeerFlow`** | https://github.com/bytedance/deer-flow | `LangGraph` 状态机路由、多子图并行研究取证、MCP 工具接入、结构化引证与长期记忆 | `reference/repos/deer-flow` |

若在干净环境中重拉上游浅克隆源码：

```powershell
git clone --depth 1 https://github.com/earendil-works/pi.git reference/repos/pi
git clone --depth 1 https://github.com/bytedance/deer-flow.git reference/repos/deer-flow
```

## 2. 结构化业务与技术真相沉淀

- [01-investment-copilot-requirements.md](01-investment-copilot-requirements.md)：对标智策/九方「财搭子」与支付宝「支小宝」的业务定位、P0–P2 核心需求与合规红线（整理自 `d:\ai_agent.html`）。
- [02-investment-copilot-tech-architecture.md](02-investment-copilot-tech-architecture.md)：五层解耦架构、四大防坑工程解法、`PostgreSQL(pgvector) + Redis` 选型、`FinS-Pilot` 评测集与 2C2G 云端部署预算（整理自 `d:\ai.html`）。
