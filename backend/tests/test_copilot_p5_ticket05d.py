from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
import test_copilot_p5_ticket05a as a

from backend.copilot.mcp_server import ToolExecutionContext
from backend.copilot.research_sources import TOOLS
from backend.copilot.models import MarketError

stack, redis_urls = a.stack, a.redis_urls
ARGS = {"symbol": "300750.SZ", "objective": "海外竞争优势", "questions": ["行情"]}
START = "start_stock_research"


def context(s, message="宁德时代海外竞争优势能持续吗？"):
    s.ready()
    with s.database.connect() as db:
        assert (
            db.execute("select current_schema() s")
            .fetchone()["s"]
            .startswith("copilot_test_")
        )
    conv = str(uuid4())
    turn = s.runs.begin_turn_with_lease("default", conv, message, None, None)
    return ToolExecutionContext(conv, turn.turn_id, 0, "default", "call")


def test_default(stack):
    _, s, *_ = stack
    ctx = context(s)
    result = s.toolbox.execute(START, ARGS, context=ctx).data
    assert result["status"] == "needs_confirmation"
    assert result["scope"] == list(TOOLS[:-1])
    assert not s.research.list("default", "tasks", 10, 1)["items"]


def test_concurrent(stack, monkeypatch):
    c, s, *_ = stack
    monkeypatch.setenv("COPILOT_RESEARCH_AUTO_ENABLED", "true")
    ctx = context(s)
    url = a.plan(c, **ARGS, scope=list(TOOLS[:-1]))
    with ThreadPoolExecutor(2) as pool:
        page = pool.submit(a.start, c, url)
        chat = s.toolbox.execute(START, ARGS, context=ctx).data
        assert page.result() == chat["task_id"]
    t = s.tasks.claim()
    assert t["conversation_id"] == ctx.conversation_id
    s.research.execute(t)
    assert a.start(c, url, "another") == chat["task_id"]
    assert s.tasks.deliver()
    with s.database.connect() as db:
        s.tasks.consume(db, db.execute("select * from task_callback_outbox").fetchone())
        for table in ("copilot_goal", "memory_document"):
            assert not db.execute("select * from " + table).fetchall()
    cards = [
        x["card"]["research"]
        for x in s.chat_store.list_messages(ctx.conversation_id)["items"]
        if x["card"]
    ]
    assert len(cards) == 1 and cards[0]["report_id"]
    data = s.toolbox.execute(
        "read_research_report",
        {"report_id": cards[0]["report_id"], "section": "key_findings", "page_size": 1},
        context=ctx,
    ).data
    assert len(data["items"]) == 1 and data["evidence_refs"]
    with pytest.raises(MarketError) as ex:
        s.research.read("other", "tasks", chat["task_id"])
    assert ex.value.status == 404


@pytest.mark.parametrize(
    "field",
    [
        "owner_id",
        "conversation_id",
        "turn_id",
        "idempotency_key",
        "auto_enabled",
        "tool_call_id",
    ],
)
def test_forgery(field):
    from backend.copilot.guardrails import _validate_tool_args

    with pytest.raises(ValueError):
        _validate_tool_args(START, {**ARGS, field: "forged"})


def test_permissions_and_route(stack, monkeypatch):
    from dataclasses import replace

    c, s, *_ = stack
    monkeypatch.setenv("COPILOT_RESEARCH_AUTO_ENABLED", "true")
    ctx = context(s)
    with pytest.raises(ValueError):
        s.toolbox.execute(START, ARGS)
    with pytest.raises(MarketError):
        s.tasks.dispatch("default", "stock_research", {}, context=ctx)
    for i, change in enumerate(
        [{"depth": "deep"}, {"scope": ["public_web_search"]}, {"force_refresh": True}]
    ):
        result = s.toolbox.execute(
            START, {**ARGS, **change}, context=replace(ctx, tool_call_id=str(i))
        ).data
        assert result["status"] == "needs_confirmation"
    for message, status in [
        ("AI陪伴会不会是个长期方向？", "clarify"),
        ("调研一下这只股票", "clarify"),
        ("宁德时代昨天收盘多少？", "ordinary"),
        ("宁德时代调研先别跑，只给方案", "needs_confirmation"),
    ]:
        assert (
            s.toolbox.execute(START, ARGS, context=context(s, message)).data["status"]
            == status
        )
    assert not s.research.list("default", "tasks", 10, 1)["items"]
    assert (
        c.post(
            a.P + "/plans", json=ARGS, headers={"Idempotency-Key": "~reserved"}
        ).status_code
        == 400
    )
    assert (
        c.post(
            a.P + "/plans", json={**ARGS, "_origin_conversation_id": "forged"}
        ).status_code
        == 400
    )


def test_chat_first_and_cancel(stack, monkeypatch):
    from dataclasses import replace

    c, s, *_ = stack
    monkeypatch.setenv("COPILOT_RESEARCH_AUTO_ENABLED", "true")
    ctx = context(s)
    task = s.toolbox.execute(START, ARGS, context=ctx).data
    assert task == s.toolbox.execute(START, ARGS, context=ctx).data
    tid = task["task_id"]
    url = a.plan(c, **ARGS, scope=list(reversed(TOOLS[:-1])))
    assert a.start(c, url) == tid
    t = s.tasks.claim()
    assert (
        t["source_channel"] == "agent"
        and t["turn_id"] == ctx.turn_id
        and not t["goal_id"]
    )
    stop = context(s, "网页上那个宁德时代任务做完了吗？帮我停掉")
    for name in ("cancel_research", "get_research_status"):
        with pytest.raises(MarketError) as ex:
            s.toolbox.execute(
                name, {"task_id": tid}, context=replace(stop, owner_id="other")
            )
        assert ex.value.status == 404
    assert (
        s.toolbox.execute(
            "get_research_status", {"symbol": "300750.SZ"}, context=stop
        ).data["items"][0]["task_id"]
        == tid
    )
    assert s.toolbox.execute("cancel_research", {"task_id": tid}, context=stop).data[
        "cancel_requested_at"
    ]
    assert not s.tasks.advance_with_publish(t, lambda *_: pytest.fail("cancel lost"))
    assert a.start(c, url, "again") == tid
    assert not s.research.read("default", "tasks", tid)["report_id"]


def test_draft_origin_callback_and_dreaming(stack, monkeypatch):
    from backend.copilot.chat_store import ChatEntry

    c, s, *_ = stack
    ctx = context(s)
    p = s.toolbox.execute(START, ARGS, context=ctx).data
    url = a.P + "/plans/" + p["plan_id"]
    assert "_origin_conversation_id" not in c.get(url).text
    assert (
        c.patch(url, json={"expected_version": 1, "questions": ["行情"]}).status_code
        == 200
    )
    tid = a.start(c, url, v=2)
    s.research.execute(s.tasks.claim())
    assert not any(
        x["card"] for x in s.chat_store.list_messages(ctx.conversation_id)["items"]
    )
    with pytest.raises(RuntimeError), s.database.connect() as db:
        s.tasks.consume(db, db.execute("select * from task_callback_outbox").fetchone())
        raise RuntimeError()
    assert s.tasks.deliver()
    with s.database.connect() as db:
        assert (
            db.execute("select count(*) n from task_callback_receipt").fetchone()["n"]
            == 1
        )
        _, rows = s.chat_store._epoch(db, ctx.conversation_id)
        assert rows[-1]["turn_id"] == "research_callback:" + tid
        assert "研究任务已结束" not in str(s.chat_store._project(None, rows))
        assert "研究任务已结束" not in str(
            s.chat_store._handoff(rows, rows[-1]["seq"], s.chat_store.now_fn())
        )
    s.chat_store.append_batch(
        ctx.conversation_id, ctx.turn_id, [ChatEntry("assistant_final", "答复")]
    )
    prompts = []
    s.memory_store.dreaming_llm = lambda p: (
        prompts.append(p) or {"memories": [], "summary": "摘要"}
    )
    s.memory_store.dreaming(ctx.conversation_id, force=True)
    assert prompts and "研究任务已结束" not in str(prompts)
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
    turn = s.chat_store.begin_turn(ctx.conversation_id, "next", "下一轮", None, None)
    assert turn.epoch_rotated and "研究任务已结束" not in str(turn.messages)


def test_daily_transfer_and_rollover(stack, monkeypatch):
    from datetime import timedelta

    from backend.copilot import research_budget as budget

    c, s, *_ = stack
    s.research.default_policy = budget.ResearchAutonomyPolicy(
        tasks=1, steps=4, searches=16, cost_usd=1
    )
    tid = a.start(c, a.plan(c))
    t = s.tasks.claim()
    rid = s.research.reserve(t, steps=1, searches=1, cost_usd=1)
    assert s.research.settle(rid, "unknown_held")
    s.research.reserve(t, steps=1, searches=1)
    s.tasks.advance(t, error="failed", retryable=False)
    path = a.P + "/tasks/" + tid
    assert c.post(path + "/retry").status_code == 409
    assert c.get(path).json()["used"]["cost_usd"] in ("1.000000", 1)
    with s.database.connect() as db:
        tomorrow = budget.now(db) + timedelta(days=1)
    monkeypatch.setattr(budget, "now", lambda _: tomorrow)
    with s.database.connect() as db:
        s.research.check_daily(
            db, "default", {"steps": 4, "searches": 16, "cost_usd": 1}
        )


def test_budget_no_tail_call(stack, monkeypatch):
    from test_copilot_p5_ticket01r import send

    c, s, *_ = stack
    monkeypatch.setenv("COPILOT_RESEARCH_AUTO_ENABLED", "true")
    monkeypatch.setenv("COPILOT_RESEARCH_DAILY_MAX_TASKS", "0")

    class Model:
        calls = 0

        def chat(self, messages, tools):
            self.calls += 1
            return {
                "finish_reason": "tool_calls",
                "tool_calls": [{"id": "start", "name": START, "arguments": ARGS}],
            }

    model = s.agent.chat_llm = Model()
    result = send(c, "宁德时代海外竞争优势能持续吗？")
    assert (
        result["card"]["research"]["status"] == "budget_exhausted" and model.calls == 1
    )
    assert not s.tasks.claim()
    with s.database.connect() as db:
        assert not db.execute("select * from research_budget_ledger").fetchall()


def test_different_and_fresh(stack, monkeypatch):
    c, s, *_ = stack
    from datetime import datetime, timedelta

    cut = (datetime.now(a.SH) - timedelta(seconds=1)).isoformat()
    same = {"questions": ["行情"], "scope": ["get_market_snapshot"], "as_of": cut}
    tid = a.start(c, a.plan(c, **same))
    for i, override in enumerate(
        [
            {"questions": ["A", "B"]},
            {"questions": ["B", "A"]},
            {"scope": ["get_market_news"]},
            {"as_of": "2025-12-02T15:00:00+08:00"},
        ]
    ):
        assert a.start(c, a.plan(c, **{**same, **override}), str(i)) != tid
    assert len(s.research.list("default", "tasks", 10, 1)["items"]) == 5
    s.research.execute(s.tasks.claim())
    monkeypatch.setenv("COPILOT_RESEARCH_DAILY_MAX_TASKS", "0")
    assert a.start(c, a.plan(c, **same), "reuse") == tid


def test_restore_confirmed_plan_and_missing_target(stack):
    from test_copilot_p5_ticket01r import send

    c, s, *_ = stack

    class Model:
        def chat(self, messages, tools):
            return {
                "finish_reason": "tool_calls",
                "tool_calls": [{"id": "draft", "name": START, "arguments": ARGS}],
            }

    s.agent.chat_llm = Model()
    assert send(c, "帮我研究一只股票")["card"]["research"]["status"] == "clarify"
    card = send(c, "请调研宁德时代，只给方案")["card"]["research"]
    tid = a.start(c, a.P + "/plans/" + card["plan_id"])
    history = c.get("/api/copilot/conversations/main/messages").json()["items"]
    assert history[-1]["card"]["research"]["task_id"] == tid


def test_order_and_parallel_reads(stack, monkeypatch):
    from threading import Barrier

    from test_copilot_p5_ticket01r import send

    from backend.copilot.mcp_server import ToolExecutionResult

    c, s, *_ = stack
    calls = []
    barrier = Barrier(2, timeout=3)

    def run(name, args, *, context):
        calls.append(name)
        if name in ("list_research_reports", "get_research_status"):
            barrier.wait()
        return ToolExecutionResult({}, '{"items":[]}', None, None)

    monkeypatch.setattr(s.toolbox, "execute", run)

    class Model:
        def chat(self, messages, tools):
            available = {tool["function"]["name"] for tool in tools}
            assert {
                "get_research_status",
                "cancel_research",
                "continue_research",
                "get_financial_metrics",
            } <= available
            return {
                "finish_reason": "tool_calls",
                "tool_calls": [
                    {"id": str(i), "name": name, "arguments": args}
                    for i, (name, args) in enumerate(batch)
                ],
            }

    s.agent.chat_llm = Model()
    batch = [("list_research_reports", {}), ("get_research_status", {})]
    assert send(c, "查看任务")["card"]["research"]["items"] == []
    batch = [(START, ARGS), ("cancel_research", {"task_id": "id"})]
    send(c, "宁德时代海外竞争优势的调研取消掉")
    assert calls[2:] == [START, "cancel_research"]


def test_agent_refresh_and_ambiguity(stack, monkeypatch):
    c, s, *_ = stack
    monkeypatch.setenv("COPILOT_RESEARCH_AUTO_ENABLED", "true")
    tid = a.start(c, a.plan(c, **ARGS, scope=list(TOOLS[:-1])))
    reused = s.toolbox.execute(START, ARGS, context=context(s)).data
    assert reused["task_id"] == tid
    refresh = s.toolbox.execute(
        START, {**ARGS, "force_refresh": True}, context=context(s, "重新调研宁德时代")
    ).data
    assert refresh["task_id"] != tid
    cancel = s.toolbox.execute(
        "cancel_research", {"task_id": tid}, context=context(s, "停止宁德时代研究")
    ).data
    assert cancel["status"] == "clarify"
    assert (
        len(s.research.list("default", "tasks", 10, 1, status="pending")["items"]) == 2
    )


def test_bounded_report_pages(stack, monkeypatch):
    import json

    from backend.copilot import research as module
    from backend.copilot.goals import digest

    _, s, *_ = stack
    ctx = context(s)
    refs = [{"evidence_id": str(i)} for i in range(3)]
    body = {
        "stop_reason": "conflicted",
        "summary": "摘要",
        "evidence_refs": refs,
        "gaps": ["a", "b", "x" * 30000],
        "key_findings": [
            {
                "evidence_id": str(i),
                "fact": str(i),
                "fact_id": digest([str(i), str(i)]),
                "excerpt": "x" * 30000,
            }
            for i in range(3)
        ],
    }
    row = {
        "symbol": "300750.SZ",
        "task_id": "t",
        "as_of": "2026-01-01T00:00:00+08:00",
        "delivery_status": "partial",
        "content": body,
        "content_sha256": digest(body),
    }
    monkeypatch.setattr(module, "owned", lambda *_: row)

    def read(**kwargs):
        return s.toolbox.execute(
            "read_research_report", {"report_id": "r", **kwargs}, context=ctx
        ).data

    assert "items" not in read()
    page = read(section="key_findings", page_size=1, page=2)
    assert (
        page["total_items"] == 3
        and page["next_page"] == 3
        and page["evidence_refs"] == refs[1:2]
    )
    assert "excerpt" not in json.dumps(page)
    assert read(section="gaps", page_size=1, page=3)["truncated"]
    row["content_sha256"] = "invalid"
    with pytest.raises(MarketError) as ex:
        read()
    assert ex.value.status == 404


@pytest.mark.parametrize(
    "sql",
    [
        "insert into announcement_directory(symbol,title,source_name,detail_url,published_at,published_precision) values (%s,'披露','test','url',clock_timestamp(),'timestamp')",
        "insert into announcement_parent(symbol,title,source_url,published_at,source_name,parent_index,content_markdown) values (%s,'新公告','url',clock_timestamp(),'test',1,'正文')",
        "insert into financial_metric_revision(source_name,symbol,report_period,revision_seq,content_sha256,payload) values ('test',%s,current_date,1,'hash','{}')",
        "insert into market_bar_cache(symbol,trade_date,adjust,open,high,low,close) values (%s,(now() at time zone 'Asia/Shanghai')::date+1,'raw',1,1,1,1)",
    ],
    ids=["directory", "parent", "revision", "bar"],
)
def test_stale_report(stack, sql):
    c, s, *_ = stack
    first = a.start(c, a.plan(c))
    s.research.execute(s.tasks.claim())
    assert s.research.read("default", "tasks", first)["report_id"]
    assert a.start(c, a.plan(c), "reuse") == first
    with s.database.connect() as db:
        db.execute(sql, ("300750.SZ",))
    assert a.start(c, a.plan(c), "changed") != first


def test_parallel_daily_reserve(stack, monkeypatch):
    from threading import Barrier

    from backend.copilot import research_budget as budget

    c, s, *_ = stack
    s.research.default_policy = budget.ResearchAutonomyPolicy(steps=8, cost_usd=2)
    for i in range(2):
        a.start(c, a.plan(c, objective=str(i)), str(i))
    tasks = [s.tasks.claim(), s.tasks.claim()]
    barrier = Barrier(2, timeout=5)
    original = budget.research_owner_lock
    locks = []

    def synchronized(db, owner):
        barrier.wait()
        original(db, owner)
        assert db.execute(
            "select 1 from pg_locks where pid=pg_backend_pid() and locktype='advisory' and granted"
        ).fetchone()
        locks.append(owner)

    # The daily cap alone can reject execution even with unused per-task allowance.
    s.research.default_policy = budget.ResearchAutonomyPolicy(steps=7, cost_usd=2)
    with pytest.raises(budget.Exhausted):
        s.research.reserve(tasks[0], steps=1)
    s.research.default_policy = budget.ResearchAutonomyPolicy(steps=8, cost_usd=2)
    monkeypatch.setattr(budget, "research_owner_lock", synchronized)
    with ThreadPoolExecutor(2) as pool:
        ids = list(
            pool.map(lambda t: s.research.reserve(t, steps=4, cost_usd=1), tasks)
        )
    assert locks == ["default", "default"] and len(set(ids)) == 2
    monkeypatch.setattr(budget, "research_owner_lock", original)
    with pytest.raises(budget.Exhausted):
        s.research.reserve(tasks[0], steps=1)
    with s.database.connect() as db:
        assert db.execute(
            "select sum(steps) steps,sum(cost_usd) cost from research_budget_ledger where status='reserved'"
        ).fetchone() == {"steps": 8, "cost": 2}


def test_retry_inherits_chain(stack):
    from backend.copilot.research_budget import ResearchAutonomyPolicy

    c, s, *_ = stack
    s.research.default_policy = ResearchAutonomyPolicy(tasks=2, steps=4, cost_usd=1)
    first = a.start(c, a.plan(c))
    task = s.tasks.claim()
    s.research.settle(s.research.reserve(task, steps=1), "settled")
    s.tasks.advance(task, error="failed", retryable=False)
    before = s.research.read("default", "tasks", first)
    retry = c.post(
        a.P + "/tasks/" + first + "/retry", headers={"Idempotency-Key": "manual"}
    ).json()["task_id"]
    assert retry != first
    new = s.tasks.claim()
    with s.database.connect() as db:
        old = s.research.run(db, first)
        run = s.research.run(db, new["id"])
        assert run["budget_id"] == old["budget_id"]
        assert run["total_deadline_at"] == before["total_deadline_at"] is not None
    assert s.research.read("default", "tasks", retry)["remaining"]["steps"] == 3
    s.research.execute(new)
    assert s.research.read("default", "tasks", retry)["status"] == "succeeded"


def test_cell_publication(stack, monkeypatch):
    from psycopg.types.json import Jsonb

    from backend.copilot.evidence import REFUSAL, publish_text
    from backend.copilot.goals import digest
    from backend.copilot.research_tools import receipt

    c, s, *_ = stack
    ctx = context(s, "宁德时代刚才那份报告的原表呢？")
    fact = "第123页 经营现金流 2024年度 300千元，2023年度 200千元"
    cell = {
        "current": 300,
        "prior": 200,
        "row": "经营现金流",
        "page_number": 123,
        "unit": "千元",
    }
    for i in range(2):
        tid = a.start(c, a.plan(c, objective=str(i)), str(i))
        ref = {
            "evidence_id": "e",
            "published_at": "2025-03-15T10:00:00+08:00",
            "published_precision": "timestamp",
            "title": "年报",
            "source_url": "https://example.org/report",
            "report_period": "2024-12-31",
        }
        if not i:
            ref["cell"] = cell
        body = {
            "stop_reason": "conflicted",
            "evidence_refs": [ref],
            "key_findings": [
                {"fact_id": digest(["e", f]), "fact": f, "evidence_id": "e"}
                for f in (fact, "另页事实")
            ],
        }
        with s.database.connect() as db:
            rid = db.execute(
                """insert into research_report(owner_id,task_id,run_id,symbol,as_of,delivery_status,content,content_sha256)
             select owner_id,task_id,id,symbol,as_of,'partial',%s,%s from research_run where task_id=%s returning id""",
                (Jsonb(body), digest(body), tid),
            ).fetchone()["id"]
        # Only the security name in this turn distinguishes two recent reports.
        choices = [
            {"symbol": "300750.SZ", "report_id": rid},
            {"symbol": "600519.SH", "report_id": uuid4()},
        ]
        monkeypatch.setattr(
            s.chat_store, "recent_research", lambda *_args, rows=choices: rows
        )
        result = s.toolbox.execute(
            "read_research_report",
            {"report_id": str(rid), "section": "key_findings", "page_size": 1},
            context=ctx,
        ).data
        assert len(result["verified_findings"]) == 1
        assert "部分" in receipt(result, "") and "冲突" in receipt(result, "")
        facts, refs = [], []
        s.agent._collect_evidence("read_research_report", result, facts, refs)
        assert refs[0]["page"] == 1 and refs[0]["report_id"] == str(rid)

        def answer(year, symbol="300750.SZ", facts=facts, refs=refs):
            return publish_text(
                year + "年报经营现金流原表在哪一页", "", facts, symbol, refs
            )[0]

        assert answer("2024") == (REFUSAL if i else fact)
        assert answer("2022") == answer("2024", "600519.SH") == REFUSAL


def test_research_discovery_loop():
    import json

    from backend.copilot.research_tools import batch_receipt

    def call(name, data, message):
        return batch_receipt([{"name": name, "content": json.dumps(data)}], message)

    assert not call(
        "list_research_reports", {"items": [{}]}, "看看最近报告里写了什么风险"
    )
    assert not call(
        "get_research_status", {"items": [{"status": "running"}]}, "宁德时代别跑了"
    )
    assert not call(START, {"status": "blocked"}, "调研")
    assert call(
        "get_research_status", {"items": []}, "宁德时代海外竞争优势的调研进度到哪了？"
    )
