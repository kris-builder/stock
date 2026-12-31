# Wave 2A · 工具注册表与统一超时

分支 `refactor/w2a-tools-timeouts`，基线 `efc1192`。本地开发完成。票据 05D 筛选式未选中测试，原命令门禁尚未全绿。

## 变更摘要

- 23 个本地工具统一从 `tool_registry.py` 导出 OpenAI schema、中文进度标签与权限集合。普通工具使用严格 Pydantic 模型，拒绝额外字段、NUL 和布尔冒充整数。6 个研究工具从现有签名生成模型，沿用 `research_tools.arguments` 严格校验与回执逻辑。
- 移除进程内 FastMCP 注册和依赖，保留工具箱、执行上下文、结果及护栏导入路径。保留次数上限、同参数循环预警与熔断、策略钩子及 UTF-8 截断。移除旧研究评测脚本、数据集、打包声明和关联测试。
- `COPILOT_TIMEOUT_TURN_SECONDS`、`COPILOT_TIMEOUT_EXTERNAL_SECONDS`、`COPILOT_TIMEOUT_PDF_SECONDS` 分别默认 180、15、60 秒。无效、非有限或非正配置回退到默认值。嵌套期限取较早者，退出时恢复父期限。
- 主聊按轮保存截止时间，跨上下文恢复或关闭生成器时隔离调用方，并将同一绝对期限传入工具线程池。PDF 子进程与财报摘要 HTTP 客户端取对应档位和剩余预算的较小值。预算由读取期限的调用协作执行，无法强制中断未接入的阻塞操作。未改图拓扑及事件内容。

## 测试结果

票据命令均已执行。定向测试合计 82 项通过，未运行全量后端测试。涉及数据库的补测使用本机临时 PostgreSQL 16（pgvector）。

| 检查 | 实测结果 | 本地日志 |
| --- | --- | --- |
| 票据指定的旧标识扫描，另查 mcp 导入与依赖 | 均零匹配，rg 退出 1 | — |
| 11 文件 py_compile、9 文件 Ruff、tomllib 解析、文档目录检查 | 均通过 | `logs/w2a-ruff.log`、`logs/w2a-docs.log` |
| 注册表、参数边界、护栏、超时档位、跨上下文关闭及外部调用预算 | 65 通过 | `logs/w2a-tool-registry.log` |
| 05B 的 `test_deadline or test_original or test_table` | 3 通过 | `logs/w2a-deadline.log` |
| 05D 原命令 `-k "forged or validate"` | 基线和最终均为 26 deselected，退出 5 | `logs/w2a-validate-baseline.log`、`logs/w2a-validate.log` |
| 05D 补跑 `-k "forgery"` | 6 个伪造字段用例通过 | `logs/w2a-forgery.log` |
| Wave 3 工具发现与执行、截断、护栏、循环熔断和流式回归 | 5 通过 | `logs/w2a-wave3-pg.log` |
| 02/03/04 历史、记忆版本及目标任务回归 | 3 通过 | `logs/w2a-personal.log` |

## 交接

- 05D 实际用例为 `backend/tests/test_copilot_p5_ticket05d.py:84-88` 的 `test_forgery`。该文件和票据不在修改范围内，建议协调者将筛选式改为 `-k "test_forgery"` 后复核门禁。
- 票据未授权修改 `.planning/STATE.md` 或 `docs/`，合入前由协调者同步。独立审查、远程 CI 和真实外部服务端到端验证未执行。
