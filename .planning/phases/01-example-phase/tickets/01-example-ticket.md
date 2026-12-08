# 01-example-ticket — 示例切片：核心资源创建与幂等查询

- **所属阶段**：`.planning/phases/01-example-phase/`
- **关联 Spec**：`docs/specs/0001-example-spec.md`
- **Status**：`merged`（示范状态；新切片初始固定为 `ready-for-agent`）
- **Blocked by**：`None`

## 必读文档指针

- **Spec 章节**：`docs/specs/0001-example-spec.md`（`L1–L23`）
- **工程规范**：`docs/ENGINEERING.md`（先读前 30 行目录，再按需切片读取“上下文与按角色最小投喂协议”与“开发验证与自检纪律”行段）
- **架构 / 数据**：`docs/ARCHITECTURE.md`（“事务与并发边界”行段）、`docs/DATABASE.md`（“幂等与审计表约定”行段）

## 并行隔离边界

- **工作树 / 分支**：隔离工作树 `../<project-name>-wt-01`（分支 `feat/01-example-ticket`）
- **独占 / 共享文件**：本切片独占核心资源模块与对应测试目录；不修改全局共享配置文件
- **端口 / 测试库隔离**：使用独立测试端口 `18081` 与独立测试库 `<project_name>_test_01`

## What to build

已认证用户携带 `Idempotency-Key` 创建核心资源，服务端在短事务内校验归属、记录幂等占位并持久化资源；重复请求返回原结果，篡改请求体返回 `409` 冲突；跨用户查询返回与“不存在”完全同构的 `404`。

## Acceptance criteria

- [x] **场景 1（正常创建与幂等重放）**：首次请求返回 `201` 并落库；同键同体重试返回原响应且不新增记录；同键异体返回 `409`。
- [x] **场景 2（跨用户防枚举）**：其他用户查询该资源 ID 返回与“不存在”完全同构的 `404` 响应。
