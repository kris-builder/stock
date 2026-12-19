# Phase 5 Ticket 02 交付记录

工具结果支持按会话回读。单轮预算先按原工具调用顺序结算，再写入最终模型投影，后续模型请求沿用该投影。历史工具支持上海日期和关键词检索，并区分用户原话与助手观点。模型终态异常时整批拦截，连续异常触发无工具收尾。读侧修复断开的工具协议组，并按校准后的上下文水位追加掩码事件。

## 变更文件

| 文件 | 变更 |
| --- | --- |
| `backend/copilot/artifacts.py`、`.gitignore` | 内容寻址落盘、预览器及版本、UTF-8 分页、引用保护和宽限清理，忽略本地数据目录 |
| `backend/copilot/chat_store.py` | UUIDv7 单次插入、结果投影、会话历史查询、引用集合、掩码游标和校准倍率恢复 |
| `backend/copilot/agent.py`、`backend/copilot/guardrails.py` | 终态和参数校验、按序预算、工具熔断、SSE 回退和真实用量校准 |
| `backend/copilot/mcp_server.py`、`backend/copilot/service.py` | 注册三只只读工具，注入会话上下文，通过工厂安装 ArtifactStore |
| `backend/tests/test_copilot_p5_ticket02.py` | 五类验收场景，以及实际 SDK 的异常 SSE 帧和预览格式回归 |
| `backend/tests/test_copilot_p4_wave3.py`、`backend/tests/test_copilot_p5_ticket01r.py` | 旧工具调用替身显式提供 `finish_reason="tool_calls"` |

## 测试结果

集成测试使用隔离 PostgreSQL schema 和测试 Redis DB。日志位于本地 `logs/`。

| 命令 | 退出码 | 结果 | 日志 |
| --- | ---: | --- | --- |
| `python -m pytest backend/tests/test_copilot_p5_ticket02.py -q` | 1 | TDD RED，首批 14 项按预期失败 | `logs/p5_t02_red.log` |
| `python -m pytest backend/tests/test_copilot_p5_ticket02.py backend/tests/test_copilot_p5_ticket01r.py backend/tests/test_copilot_p4_wave3.py -q` | 1 | 53 通过，Wave 3 两个旧断言仍要求恰好 6 只工具 | `logs/p5_t02_targeted_final.log` |
| `python -m pytest backend/tests/test_copilot_p5_ticket02.py backend/tests/test_copilot_p5_ticket01r.py -q` | 0 | 45 通过 | `logs/p5_t02_green.log` |
| `python .scratch/p5_t02_real_smoke.py` | 0 | 真实 DeepSeek SSE、PostgreSQL、原文落盘、跨 Epoch 历史检索和绑定 FastMCP 回读通过 | `logs/p5_t02_real_smoke.log` |
| `python -m compileall -q backend/copilot backend/tests/test_copilot_p5_ticket02.py`、`git diff --check` | 0 | 编译与 diff 检查通过 | `logs/p5_t02_compile.log` |

真实行情使用 `515880.SH`，数据源返回 `postgres_cache`，日期 2026-12-18，5 条，行情工具耗时 1,257 ms。冒烟将落盘阈值设为 700 B，实际产物 1,239 B。行情轮和跨 Epoch 历史轮端到端分别耗时 3,796 ms 和 1,062 ms。大于默认 20 KB 的产物由集成测试覆盖。

## Reference Source vs Our Implementation

| 原版源码 | 沿用机制 | 本票实现差异 |
| --- | --- | --- |
| DeerFlow `tool_output_budget_middleware.py:203–266` | 同目录独占临时文件、关闭后原子替换、字节一致性 | 以原文 SHA-256 去重并触碰 mtime，按 PostgreSQL 引用集合和宽限期清理，按工具调用顺序结算模型投影 |
| DeerFlow `dangling_tool_call_middleware.py:194–201,473–548` | JSON 对象投影消毒、合成缺失结果、丢弃孤儿结果 | 在 `chat_entry` 回放中按 turn 和工具组配对，并保留原始调用审计与 reasoning 字段 |
| DeerFlow `model_length_finish_reason_middleware.py:142–218` | 根据模型终态阻止不完整工具调用 | 扩展为严格终态白名单与调用 ID 批检，逐条生成可恢复结果并熔断至无工具收尾 |
| Pi `apps/p2/docs/history-tool.md:18–56` | 服务端会话绑定、历史材料标注、按边界翻阅 | PostgreSQL FTS 加 CJK 字面与二元组，上海自然日筛选，按 turn 去重并补齐双方内容，支持独立工具原文回读 |

Wave 3 失败断言位于 `test_copilot_p4_wave3.py:202` 和 `:670`，本票授权仅允许编辑旧替身的终态字段。独立代码审查、CI 和长期状态同步属于合入前门禁，当前交付为开发分支提交。
