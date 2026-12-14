# Wave 2 Ticket 02 验证报告

- 已接通财务指标、公告导入与检索、财报拆解四个 HTTP 接口。财务快照按报告期落库，同期增长率、平均归母权益口径的 ROE、毛利率及现金流背离由 Decimal 计算。拆解正文带净利率和单季净利润环比，接口字段沿用冻结契约。
- 公告 Markdown 整表入库，正文分片保留重叠。检索使用 PostgreSQL 全文及中文词组匹配，配置云端 Embedding 时用 pgvector 余弦距离做 RRF 融合。无 Key 或 Embedding 请求失败时使用全文检索。
- 独立只读审查提出五项问题。已修复成功空响应、缺出处时的财报解读、净利率与单季环比、已有向量的保留、无竖线表格行，并在定向测试复验。
- 定向 pytest 为 10 项通过。运行于本地 PostgreSQL 5432 的临时 schema 和 Redis 6379/6380 的 DB 13。覆盖 001+002 空库并发初始化、001 升级、双 Redis 同步、HTTP DTO、Decimal 手工预期、FTS/混合排序及导入幂等。日志 `logs/p4-02-wave2-pytest.log`。
- 真实 AKShare HTTP 烟测使用临时 schema 及 Redis DB 12。600519.SH、300750.SZ、920799.BJ 分别返回四期财务指标，699999.SH 返回 `NO_EVIDENCE`。日志 `logs/p4-02-live-http.log`。
- 后端全量回归为 184 项通过、1 项失败，启动于审查修复前。修复后重跑 Wave 2 定向测试和 Wave 1 回归，Wave 1 为 10 项通过、1 项失败。两次回归的唯一失败相同。旧迁移断言固定只接收 001，实际一次性应用 001+002，另外两次并发调用均为空。票据范围只允许新增 Wave 2 测试，协调者需在集成时更新旧断言并同步 `.planning/STATE.md`。日志 `logs/p4-02-backend-pytest.log`、`logs/p4-02-wave1-regression.log`。
- Embedding 的真实 PostgreSQL 排序使用注入向量，Embedding HTTP 信封使用测试替身，LLM 使用无 Key 模板及注入模型验证。未使用真实云端模型凭据。
