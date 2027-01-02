# Ticket 03 / 03b 个人记忆与 Dreaming v2 极简重构方案（已拍板定稿）

- **来源**：2026-12-31 盲区盘点与 Dreaming 专题复盘（对应 PR #25 Ticket 03 与 PR #28 Ticket 03b；注：Wave 1 PR #36 已合入 `main`，本方案将在 Wave 4 实施）
- **核心决策（用户拍板定稿）**：本地单人场景下采用 **「备忘录式记忆 + 缓存友好型 Dreaming v2 + Episode 语义回忆」**，并**彻底移除敏感词黑名单**。

## 一、已核实的现状问题

1. **金融审计级重型审批链**：`memory_store.py`（665 行）+ `memory_recovery.py` 维护 4 张表（`memory_document`、`memory_revision`、`memory_consolidation_cursor`、`epoch_memory_snapshot`）+ 幂等回执表、5 种状态、双版本乐观锁与合并预览。
2. **敏感词黑名单与投研场景冲突**：`SENSITIVE` 正则拦截“投资/资金/持仓/仓位/风控/风险/亏损”等高频投研词；且 `actor == "dreaming"` 产出的记忆一律锁在 `candidate` 队列不生效，白烧 Token。
3. **现行 Dreaming 的 5 个结构性缺陷**：
   - 不把现有 `Profile/Core` 记忆传给模型，只能闭眼盲增，越梦越重复/冲突；
   - 默认每 **2 轮**即抢跑，无空闲防抖，既烧 Token 又把未聊完的话题切碎；
   - `combine_summary()` 用 600 字机械拼接截断旧摘要，聊久了前半段核心结论被砍；
   - 把“面向续聊的 Handoff”和“面向未来回忆的经历/决策原因”混在一起；
   - 为全网遗忘子串打码堆砌大量 `revoked_turns` / `redact()` 胶水。

## 二、Dreaming v2 + Episode 回忆定稿设计（Wave 4 实施）

1. **1 张极简记忆表（2+1 结构）**：
   - **`Profile` + `Core`**（常驻偏好与纪律，直接生效，**无敏感词黑名单、无候选审批、无全网遗忘打码**，备忘录随手改删，可选保留 `prev_content` 支持单步撤销）；
   - **`Episode`（取代鸡肋的 `Daily Memory`）**：只把有长期回忆价值的决策/深度讨论沉淀为经历卡（`title` + `content` 含经过/结论/核心原因/关键数字 + 紧凑 **`seq_ranges`** 数组如 `[[start_seq, end_seq]]`），普通查股价闲聊不生成；**禁止跨天强行把多段讨论硬合并为单一长区间**（隔天新讨论直接新建带时间的 Episode 自然排前，避免回读时夹杂中间无关闲聊）。
   - 砍掉 `memory_revision`、`epoch_memory_snapshot`、`memory_recovery.py` 与实时变更通知游标（仅保留极简水位线/草稿存储）。
2. **缓存友好型双时机解耦（保 Prefix Cache，缓存冷了再翻页）**：
   - **后台 Dreaming 整理时机**：默认停聊空闲 **30 分钟**（可配 `COPILOT_DREAMING_IDLE_MINUTES`）且累计新增 ≥ 4–6 个闭合回合，或当前篇章逼近 **75%** 窗口时提前预热 1 次；作为独立后台请求，绝不打断热聊期主对话的 Prefix Cache。
   - **主对话真正翻页时机（Epoch Rotate）**：仅在 **60k 硬上限**，或 **空闲 ≥ 2–4 小时（Prefix Cache 已自然过期）且当前篇章 ≥ 15k–20k Token** 时触发；直接零延迟吃下预热好的 `Handoff Draft` 开启极短新前缀。
3. **Dreaming 单次完整输入与三项清晰产出**：
   - **输入**：`prior_handoff_draft`（上一次草稿） + 现有全部 `Profile/Core` 记忆 + 本次新增闭合回合；
   - **产出 1（重写完整 `Handoff Draft`）**：由模型结合上版草稿直接重写一份干净完整的续聊交接稿覆盖旧稿（彻底删除 600 字机械拼接）；
   - **产出 2（`Profile/Core` 精炼修订）**：对照旧记忆执行结构化 `add / update / delete` 去重消冲突，直接生效（显式忽略一次性查股噪音）；
   - **产出 3（高价值 `Episode` 总结入混合检索库）**：仅对总结提炼后的 `Episode` 算向量（**严禁把原始聊天消息逐条入向量库**）。
4. **两级回忆与确定性直搜闭环（复用已保留的通用 RAG 组件与现有两把历史工具，零新增工具）**：
   - 一级检索：`memory_search` 复用仓库保留的高质量通用 `embeddings.py` + `reranker.py`（Embedding 不可用时自动回退 PostgreSQL 全文检索），按语义+关键词返回对应 `Episode`（含结论、原因、关键数字与 `seq_ranges` 指针）；工具描述明确 **“摘要够用即停”** 门槛，仅当用户追问具体原话、反驳细节或摘要缺失精确数字时才展开原文。
   - 二级溯源与确定性直搜微修（`backend/copilot/chat_store.py`）：
     - `read_chat_history` 增加**闭区间参数（`start_seq` / `end_seq`）或按 `turn_id` 精确读取**，修复现行严格开区间（`seq > after_seq AND seq < before_seq`）直接传区间会切掉首尾两条消息的边界问题；
     - `search_chat_history` 返回字段补上 `seq`，使关键词/日期区间直搜命中后可直接衔接 `read_chat_history` 上下翻读完整上下文。

## 已知边界

- 取消事前候选审批后，偶发改歪一条偏好可通过备忘录编辑或单步撤销修正；高价值 Episode 由模型过滤生成，避免普通闲聊污染向量索引。
