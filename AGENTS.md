# 多 Agent 工程协作唯一入口

> 本文档是所有 Agent 角色（Orchestrator / Developer / Reviewer / Specialist）的唯一全局规则入口，严格控制在 **60 行以内**。

## 全员启动必读顺序

1. 本文件（`AGENTS.md`）
2. `.planning/STATE.md`（全局热记忆：当前里程碑、长期隐性约束、待决技术债）
3. **仅 Orchestrator 必读**：`docs/ORCHESTRATOR.md`（T3 派工、模型选型与审查收官手册；Developer / Reviewer 默认禁读）
4. 按角色领取的切片子票（`.planning/phases/<phase>/tickets/<NN>-<slug>.md`）及其指定的精确行号指针

## 三层目录读写权限表

| 目录 | 定位与内容 | Agent 默认读写权限 |
| --- | --- | --- |
| `docs/ORCHESTRATOR.md` | 主协调者专属调度与模型控质手册 | **仅 Orchestrator 启动必读**（Developer / Reviewer 默认禁读） |
| `docs/`、`docs/specs/` | 长期静态真相源（架构、数据库、工程纪律、模块 Spec） | **默认只读**（仅设计/契约变更经协调者授权更新，严禁末尾追加流水账） |
| `.agents/skills/` | 内置工程技能（`to-spec`、`to-tickets`） | **只读**（仅规划与拆票阶段按需读取，普通开发与审查 Thread 无需预加载） |
| `.planning/STATE.md` | 全局热记忆（严格 `<= 100` 行） | **全员启动必读**（合入前同步长期约束，由 Reviewer 复核） |
| `.planning/phases/`、`.planning/templates/` | 活跃执行态（上下文锁定、切片计划、交付总结、审查发现） | **按职责读写**（协调者建票，Developer/Reviewer 读写对应切片） |
| `.planning/backlog/` | 延后需求池 | **开发 Thread 默认禁读**（仅协调者排期与拆票时查阅） |
| `.archive/` | 已合入历史归档 | **新开发 Thread 默认禁读**（防止旧上下文污染） |
| `logs/`、`.scratch/` | 高输出命令重定向日志区 / 临时草稿 | **禁止写入正式任务状态或入库** |

## 不可逾越红线

1. **大文档切片读取**：读取 `docs/ARCHITECTURE.md`、`docs/DATABASE.md`、`docs/ENGINEERING.md` 时，必须先读前 30 行顶部目录，再按行号切片读取；禁止无故全文加载。修改后必须运行 `node scripts/sync-doc-toc.mjs`。
2. **传指针、不传正文**：交接与派工只传文件精确路径、行号范围与简短英文动作指令；大段中文审查/返修内容统一以无 BOM UTF-8 写入对应 `.planning/phases/` 文档，禁止通过 CLI 管道硬塞。
3. **高输出日志重定向**：测试、构建、E2E 等长输出命令必须重定向至 `logs/`（如 `> logs/test.log 2>&1`），失败时仅检索或切片读取报错上下文，严禁向主会话刷屏。
4. **三方角色分工与独立审查门禁**：代码变更必须经 Orchestrator 另起独立异构 Reviewer 核对 Spec 与 `git diff`；**Developer 仅负责垂直小切片（单线程控 `<= 60–80` 步）并在当前线程内跑秒级定向测试、lint 与类型检查，严禁在开发线程内运行全量测试套件（如全量 `pytest`）或拉起子 Agent 替代独立审查**；**Reviewer 严格只读，扛起并发/锁序/DTO 契约/测试真实性审计，严禁跑全量构建、全量测试或修改文件**；全量测试与跨端总验收由 Orchestrator 与免费远程 CI 统一执行；凡代码行为或长期约束变更但未同步 `.planning/STATE.md` 或 `docs/` 的，直接判 **Medium 阻塞** 打回。
5. **汇报分流与真实性**：给人类汇报控制在 15 行以内且只讲业务结果、验证结论、剩余风险与待拍板项；严禁编造未亲眼观察的文件、符号或测试输出，严禁绕过权限、安全或 CI 门禁。
6. **Git 分支与合并红线**：严禁直接 push `main`、`--force` 强推共享分支或 `--no-verify` 跳过钩子/失败 CI；合入 `main` 须 CI 全绿 + 独立审查通过 + 人类明确批准（除非已获批次授权）。
7. **先查证再开口与 4 行签字卡**：回答代码、依赖、调用链或接口可用性前必须先读文件或跑命令核实，严禁凭记忆猜；动代码/派工前先交 4 行签字卡（对标开源/同类、是否真实现、参数可配性、照抄与自加边界）获批再写。
8. **优先用官方轻包与真数据冒烟**：能直接调用成熟官方轻包时禁止手抄造轮子，不替大模型硬编码可参数化的查询限制；改动外部数据源、RAG、SSE 或 UI 后，除单测外必须用真实标的跑一次端到端冒烟并核对真实日期/条数/耗时后再汇报。
9. **防漂移控轮次**：单会话聚焦单一模块（约 15–20 轮内），避免多次上下文压缩导致幻觉；跨会话通过 `.planning/STATE.md` 与阶段 `HANDOFF.md` 交接。

## 规范索引

- 完整协作纪律、模型分级、上下文协议与成本优化：见 `docs/ENGINEERING.md`
- 冷启动 3 步起手提示词：见 `BOOTSTRAP.md`
