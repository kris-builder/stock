# Ticket 01R 交付总结

## 变更摘要

- 投研对话按会话和轮次持久化到 PostgreSQL 单表 `chat_entry`。用户提问的模型文本冻结北京时间，请求幂等冲突返回已有 `turn_id`，历史接口通过 `before_seq` 查询跨段的可见对话。
- 新轮接收前检查当前段预算和空闲时长。满足门槛且已有完整轮次时，记录结构化交接。无状态 LangGraph 回放最新段，保留段内 DeepSeek 思考内容与工具协议。卡片、证据和引用按轮次组装。
- 交接从最近一个有时间和证据的工具轮次提取已确认事实。假设、反证和待验证问题识别对话里显式标注的字段。近期问答按轮数和序列化字符数截取。
- 每轮 `done.usage` 和终态记录保存汇总的调用用量。TTFT 取首个返回生成内容的模型调用，流式计时可由思考、工具或正文首块触发。同步 SDK 只可观测完整响应耗时，测试替身缺失用量时使用确定性估算。

## 文件

| 文件 | 变化 |
| --- | --- |
| `pyproject.toml`、`backend/copilot/db.py`、`backend/copilot/service.py` | LangGraph 1.x、SQLite checkpoint 3.x、单一事务连接池和服务关闭。遗留行情与财务同步持有会话级锁，继续使用独立的 autocommit 连接，离开作用域即断开并释放锁。 |
| `backend/copilot/migrations/005_copilot_p5_runtime.sql`、`backend/copilot/chat_store.py` | 事件表及 FTS、会话内序号锁分配、幂等、同段投影、结构化交接、预算检查、历史分页。 |
| `backend/copilot/agent.py`、`backend/copilot/mcp_server.py`、`backend/copilot/api.py` | SSE 启动及用量协议、终态落库、断线关闭、SDK 思考内容和缓存用量采集、工具 Schema 递归键排序、历史接口。 |
| `backend/tests/test_copilot_p5_ticket01r.py`、`backend/tests/test_copilot_p4_wave{1,2}.py` | 01R 合同覆盖和 Phase 4 三处迁移断言同步。 |

## 测试结果

| 验证 | 命令 | 退出码和结果 | 日志 |
| --- | --- | --- | --- |
| RED | `python -m pytest backend/tests/test_copilot_p5_ticket01r.py -q` | 1，目标行为缺失导致 21 项按预期失败 | `logs/p5_t01r_red.log` |
| 依赖同步 | `python -m pip install -e ".[test]"` | 0，LangGraph 1.3.4、SQLite checkpoint 3.0.3、psycopg-pool 3.3.4 | `logs/p5_t01r_pip.log` |
| 首次 GREEN | `python -m pytest backend/tests/test_copilot_p5_ticket01r.py -q` | 0，21 通过 | `logs/p5_t01r_green.log` |
| 审查返修回归 | `pytest backend/tests/test_copilot_p5_ticket01r.py -q` | 0，26 通过 | `logs/p5_t01r_green_final.log` |
| 全量后端 | `pytest backend/tests/ -v` | 0，226 通过，0 失败（503.92 秒） | `logs/p5_t01r_full_pytest.log` |
| 真实行情与 DeepSeek | `python .scratch/p5_t01r_real_smoke.py` | 0，1 次端到端冒烟通过（3 轮、4 次真实调用） | `logs/p5_t01r_real_smoke.log` |

PostgreSQL 使用独立 schema，全量回归使用两套 Redis 的 DB 15，终版定向回归和真实冒烟分别使用 DB 14、DB 12。迁移测试覆盖空库、仅有 001 的旧数据和严格的 001–004 增量升级。

## 真实 DeepSeek 冒烟

北京时间 2026-12-18 13:40，FastAPI HTTP/SSE 连接真实 PostgreSQL、双 Redis 和 DeepSeek Flash。`515880.SH` 行情返回 5 条日线，最新日期 2026-12-17，工具耗时 1,056 ms。三轮耗时分别为 3,774 / 606 / 971 ms，共落库 9 条事件，其中 2 条含思考内容。首两轮使用默认 60,000 门槛，第三轮将门槛调为当时的 2,030 投影 Token，确认 `epoch_seq` 从 0 变为 7。三轮累计输入 8,735 Token，其中缓存命中 5,632，输出 235。每轮 SSE `done.usage` 和最终行 `usage_json` 一致。

| 指标 | 结果 |
| --- | --- |
| 三轮完整任务估算成本 | USD 0.000623346，按 05:40 UTC 非高峰公开单价和实测用量估算。 [DeepSeek 定价](https://api-docs.deepseek.com/quick_start/pricing/) |
| 模型调用次数 | 4 次，首轮工具查询与回答各一次，其余每轮各一次。 |
| 缓存未命中 Token | 3,103。 |
| 首 Token 延迟 P95 | 1,097 ms，按 4 次调用取最近秩 P95。 |
| 跨段连续性 | 同段后续与翻页后的回答均复述原研究代号，历史游标可从新段查回旧段。 |

## Pi 与 P3 实现自查

| 维度 | Pi 源码行为 | 本票的 P3 实现 |
| --- | --- | --- |
| 会话持久化 | JSONL 追加式会话树，基于条目 ID 和父节点选择分支。 | PostgreSQL 单表事件，按会话 `seq` 记录可见和内部事件。 |
| 上下文投影 | `buildSessionContext` 从规范投影提取模型消息，保留选定分支、压缩信息及近期内容。 | 查询最新交接后的事件，用普通历史背景消息承载交接；段内按轮回放完整的冻结输入和工具协议。 |
| 预算与交接 | `shouldCompact` 按模型上下文窗口减预留量判定，`generateSummaryWithUsage` 调用模型生成摘要。 | 完整轮次边界按输入预算和空闲门槛翻页，每次模型调用另有硬预算校验，交接由证据和对话确定性生成。 |

参考实现见 [Pi 会话管理](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/session-manager.ts) 和 [Pi 压缩逻辑](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/compaction/compaction.ts)。SDK 协议依据 [DeepSeek Thinking Mode 文档](https://api-docs.deepseek.com/guides/thinking_mode/)。

## 独立审查及交接

独立审查指出了流式输出后的重复重试、首帧前断开、含斜线会话 ID、长回答挤掉同轮问题，以及交接事实受近期问答轮数限制。已修复这些问题，定向回归覆盖前四项。测试替身和单标的真测覆盖已交付范围；中断后残缺工具组的修复由 Ticket 02 接续，本票落终态并保留原始事件。
