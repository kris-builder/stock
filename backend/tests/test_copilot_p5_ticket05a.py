from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
import test_copilot_p4_wave1 as wave

from backend.copilot.api import get_owner_id
from backend.copilot.market_intel import AnnouncementSyncItem
from backend.copilot.research_budget import Exhausted, Lost
from backend.copilot.research_graph import publish
from backend.copilot.research_sources import (
    ANN,
    FINANCE,
    MARKET,
    NEWS,
    SH,
    Meter,
    collect,
    divergent,
    financial,
    visible,
)

stack = wave.stack
P = "/api/copilot/research"


def plan(c, **data):
    r = c.post(P + "/plans", json={"symbol": "300750.SZ", "questions": ["行情"], **data})
    assert r.status_code == 201, r.text
    return P + "/plans/" + r.json()["id"]


def start(c, url, key="a", v=1):
    r = c.post(url + "/start", json={"expected_version": v}, headers={"Idempotency-Key": key})
    assert r.status_code == 202, r.text
    return r.json()["task_id"]


def test_plan(stack):
    c, s, *_ = stack
    assert c.post(P + "/plans", json={"symbol": "510300.SH"}).status_code == 400
    s.catalog.refresh(force=True)
    res = c.post(P + "/plans", json={"symbol": "30"})
    assert res.status_code == 409 and len(res.json()["error"]["details"]["candidates"]) >= 2
    assert (
        c.post("/api/copilot/tasks", json={"task_type": "stock_research", "payload": {}}).status_code == 400
    )
    url = plan(c)
    assert c.patch(url, json={"expected_version": 1, "questions": ["行情", "海外竞争力"]}).status_code == 200
    assert c.get(url).json()["version"] == 2
    assert c.post(url + "/start", json={"expected_version": 1}).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda k: start(c, url, k, 2), ["one", "two"])
    assert a == b
    (item,) = c.get(P + "/tasks").json()["items"]
    response = c.get(P + "/tasks/" + item["id"])
    assert response.status_code == 200
    detail = response.json()
    assert detail["id"] == item["id"] == detail["task_id"] == item["task_id"] == a
    assert detail["run_id"] == item["run_id"] != a
    assert detail["symbol"] == item["symbol"] == "300750.SZ"
    assert detail["as_of"] == item["as_of"] == c.get(url).json()["as_of"]
    assert detail["plan_id"] == item["plan_id"] == url.split("/")[-1]
    assert detail["plan_version"] == item["plan_version"] == 2
    path = P + "/tasks/" + a
    c.app.dependency_overrides[get_owner_id] = lambda: "other"
    for u in (url, path):
        assert c.get(u).status_code == 404
    for action in ("cancel", "retry", "supplements"):
        assert c.post(path + "/" + action, json={"question": "风险"}).status_code == 404


def test_crash(stack, monkeypatch):
    from backend.copilot import tasks

    c, s, bars, _ = stack
    url = plan(c)
    with monkeypatch.context() as m:
        m.setattr(tasks, "event", lambda *_: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            start(c, url)
    with s.database.connect() as db:
        for table in ("research_plan_version", "background_task", "research_run"):
            assert not db.execute("select * from " + table).fetchall()
    tid = start(c, url)
    t = s.tasks.claim()
    with monkeypatch.context() as m:
        m.setattr(tasks, "terminal", lambda *_: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            s.research.execute(t)
    with s.database.connect() as db:
        assert not db.execute("select * from research_report").fetchall()
    s.research.execute(t)
    assert len(bars.calls) == 1
    assert c.get("/api/copilot/tasks/" + tid + "/artifact").status_code == 404
    assert len(c.get("/api/copilot/tasks/" + tid + "/callbacks").json()["items"]) == 1
    assert c.get(P + "/tasks/" + tid).json()["report_id"]


@pytest.mark.parametrize(
    "profit,prior,basis,expected",
    [
        (2, 1, "cumulative", True),
        (None, 1, "cumulative", False),
        (1, 0, "cumulative", False),
        (1, -1, "cumulative", False),
        (2, 1, "quarter", False),
    ],
)
def test_divergence(profit, prior, basis, expected):
    def row(year, p, c, b):
        return {"report_period": date(year, 3, 31), "net_profit": p, "operating_cash_flow": c, "basis": b}

    assert divergent(row(2025, profit, 2, basis), row(2024, prior, 3, "cumulative")) is expected


def test_cutoff():
    end = datetime(2025, 1, 1, 15, tzinfo=SH)
    for ts in (end.replace(hour=0), end + timedelta(hours=1), end + timedelta(days=1)):
        assert not visible(ts, end)
    assert visible(end, end)


@pytest.mark.parametrize("base", ["", "007_", "007b"])
def test_migrations(stack, base):
    db = stack[1].database
    paths = sorted(Path("backend/copilot/migrations").glob("*.sql"))
    n = next(i + 1 for i, p in enumerate(paths) if p.name.startswith(base)) if base else 0
    with db.connect() as c:
        c.execute("create table copilot_schema_migration(version text primary key)")
        for p in paths[:n]:
            c.execute(p.read_text(encoding="utf8"))
            c.execute("insert into copilot_schema_migration values(%s)", (p.name,))
    assert db.migrate() == [p.name for p in paths[n:]]
    assert db.migrate() == []
    with db.connect() as c:
        rows = c.execute("""select column_default from information_schema.columns where table_schema=current_schema()
  and table_name like 'research_%' and column_name='id'""").fetchall()
        assert len(rows) == 9 and all("copilot_uuidv7" in r["column_default"] for r in rows)


def test_budget_race_and_retry(stack):
    c, s, *_ = stack
    path = P + "/tasks/" + start(c, plan(c, budget={"max_model_calls": 1, "max_cost_usd": 0.1}))
    t = s.tasks.claim()

    def reserve(_):
        try:
            return s.research.reserve(t, model_calls=1, cost_usd=Decimal(".1"))
        except Exhausted:
            return None

    with ThreadPoolExecutor(2) as pool:
        ids = list(filter(None, pool.map(reserve, range(2))))
    assert len(ids) == 1
    s.tasks.advance(t, error="invalid_plan", retryable=False)
    assert not s.research.settle(ids[0], "settled")
    h = {"Idempotency-Key": "again"}
    new = c.post(path + "/retry", headers=h).json()
    assert new == c.post(path + "/retry", headers=h).json()
    assert c.get(path).json()["status"] == "failed"
    t = s.tasks.claim()
    assert str(t["id"]) == new["task_id"]
    with pytest.raises(Exhausted):
        s.research.reserve(t, model_calls=1)
    with s.database.connect() as db:
        assert (
            db.execute("select status from research_budget_ledger where scope_type='task'").fetchone()[
                "status"
            ]
            == "unknown_held"
        )
        assert (
            db.execute("select count(*) as n from research_budget_ledger where scope_type='plan'").fetchone()[
                "n"
            ]
            == 1
        )
    rid = s.research.reserve(t, steps=1)
    assert s.research.settle(rid, "settled") == 1
    assert s.research.settle(rid, "released") == 0


def test_timeout_and_meter(stack, monkeypatch):
    c, s, *_ = stack
    path = P + "/tasks/" + start(c, plan(c, depth="deep"))
    t = s.tasks.claim()
    assert 419 < (t["execution_deadline_at"] - t["started_at"]).total_seconds() <= 420
    m = Meter(s.research, t)

    class Paid:
        def embed(self, texts):
            raise TimeoutError()

        def rerank(self, *args):
            return [(0, 1)]

    s.announcements.embeddings = s.announcements.reranker = Paid()
    with pytest.raises(TimeoutError):
        m.embed(["海外"])
    m.rerank("海外", ["产能"], 1)
    with s.database.connect() as db:
        assert (
            db.execute("select cost_usd from research_budget_ledger where status='unknown_held'").fetchone()[
                "cost_usd"
            ]
            > 0
        )
        db.execute(
            "update background_task set lease_expires_at=now()-interval '1 minute',started_at=now()-interval '301 seconds'"
        )
    s.tasks.recover()
    with s.database.connect() as db:
        db.execute("update background_task set next_retry_at=null")
    fresh = s.tasks.claim()
    assert fresh["execution_deadline_at"] == t["execution_deadline_at"]
    assert c.get(path).json()["used"]["model_calls"] == 2
    with pytest.raises(Lost):
        s.research.reserve(t, steps=1)
    assert not s.tasks.advance_with_publish(t, lambda *_: 1 / 0)
    assert c.post(path + "/cancel").status_code == 200
    assert not s.tasks.advance_with_publish(fresh, lambda *_: 1 / 0)
    assert c.get(path).json()["status"] == "cancelled"
    assert not c.get(P + "/reports").json()["items"]


def test_supplements_and_lineage(stack, monkeypatch):
    c, s, *_ = stack
    path = P + "/tasks/" + start(c, plan(c, budget={"max_steps": 1}))
    original = s.tasks.advance_with_publish

    def race(token, fn):
        if not token["handled_supplement_version"]:
            assert c.post(path + "/supplements", json={"question": "海外产能风险"}).status_code == 200
        return original(token, fn)

    monkeypatch.setattr(s.tasks, "advance_with_publish", race)
    s.research.execute(s.tasks.claim())
    task = c.get(path).json()
    url = P + "/reports/" + task["report_id"]
    report = c.get(url).json()
    section = c.get(url + "?section=questions").json()
    assert report["delivery_status"] == "partial" and "海外产能风险" in report["gaps"]
    assert len(section["sections"]) == 1 and section["sections"][0]["content"] == report["questions"]
    assert c.post(path + "/supplements", json={"question": "a"}).status_code == 409
    monkeypatch.setattr(s.tasks, "advance_with_publish", original)

    def branch(i):
        return c.post(
            url + "/continue", json={"questions": ["行情"]}, headers={"Idempotency-Key": str(i)}
        ).json()["id"]

    with ThreadPoolExecutor(2) as pool:
        children = list(pool.map(branch, [1, 2]))
    for i, x in enumerate(children):
        start(c, P + "/plans/" + x, "child" + str(i))
        s.research.execute(s.tasks.claim())
    reports = c.get(P + "/reports?symbol=300750.SZ&from_date=2000-01-01").json()["items"]
    assert len({x["branch_id"] for x in reports if x["parent_report_id"] == task["report_id"]}) == 2
    assert len(c.get(P + "/tasks?status=succeeded").json()["items"]) == 3
    with s.database.connect() as db:
        for table in ("research_report", "research_report_section", "research_evidence_snapshot"):
            with pytest.raises(psycopg.errors.RaiseException), db.transaction():
                db.execute("delete from " + table)
        with pytest.raises(PermissionError):
            publish(db, s.research.run(db, reports[0]["task_id"]), report)
    c.app.dependency_overrides[get_owner_id] = lambda: "other"
    assert c.get(url).status_code == 404
    assert c.post(url + "/continue").status_code == 404


@pytest.mark.parametrize(
    "questions,scope,stop",
    [
        (["海外业务竞争力"], [MARKET], "zero_evidence"),
        (["行情", "行情"], [MARKET], "duplicate_question"),
        (["行情"], [MARKET], "sufficient_evidence"),
        (["海外竞争力"], [ANN], "conflicted"),
    ],
)
def test_quality(stack, questions, scope, stop):
    c, s, *_ = stack

    class Sync:
        def fetch(self, *args, **kwargs):
            return [
                AnnouncementSyncItem(
                    "海外" + word,
                    datetime.now(SH) + timedelta(days=days),
                    "source",
                    "https://example.com/" + word,
                    "海外销量" + word,
                )
                for word, days in [("增长", -1), ("下滑", -1), ("未来", 1)]
            ]

    s.announcements.sync_source = Sync()
    tid = start(c, plan(c, questions=questions, scope=scope))
    s.research.execute(s.tasks.claim())
    task = c.get(P + "/tasks/" + tid).json()
    assert task["stop_reason"] == stop and task["retry_count"] == 0
    if stop == "zero_evidence":
        assert not task["report_id"] and task["status"] == "failed"
    elif stop == "conflicted":
        assert [x["phase"] for x in task["steps"]] == ["gather"]
        assert "未来" not in c.get(P + "/reports/" + task["report_id"]).text


def test_deny_and_cutoff(stack):
    c, s, *_ = stack
    for tool in ("memory_write", "search_chat_history", "dispatch_task", "trade"):
        with pytest.raises(PermissionError):
            collect(None, None, {}, tool, "", "")
    end = datetime(2025, 4, 30, 15, tzinfo=SH)

    def row(y, updated):
        return {
            "source_url": "url",
            "source_title": str(y),
            "report_period": date(y, 3, 31),
            "published_at": datetime(y, 4, 10, tzinfo=SH),
            "updated_at": updated,
            "net_profit": Decimal(y),
            "operating_cash_flow": Decimal(3000 - y),
            "equity": None,
            "revenue": None,
            "operating_cost": None,
            "pe_ttm": None,
            "pb": None,
        }

    rows = [row(2025, end), row(2024, end + timedelta(days=1))]
    future_pub = [{**rows[0]}, {**rows[1], "published_at": end + timedelta(days=1)}]
    assert financial(future_pub, end)[0]["metric"]["net_profit_yoy_pct"] is None
    assert financial(rows, end)[0]["metric"]["divergent"]

    odd = {**rows[0], "report_period": date(2025, 3, 30)}
    metrics = financial([odd, *rows], end)
    assert len(metrics) == 2
    assert metrics[0]["metric"]["operating_cashflow_yoy_pct"] == "-0.10"
    assert metrics[1]["metric"]["operating_cashflow_yoy_pct"] is None

    class News:
        def fetch(self, limit, query):
            return {
                "items": [
                    {
                        "title": "宁德时代海外",
                        "summary": "海外",
                        "source_url": "example",
                        "published_at": (end + timedelta(days=d)).isoformat(),
                    }
                    for d in [1] * 12 + [-1]
                ]
            }

    s.market_news.source = News()
    path = P + "/tasks/" + start(c, plan(c, questions=["海外"], scope=[NEWS], as_of=end.isoformat()))
    s.research.execute(s.tasks.claim())
    assert c.get(path).json()["source_count"] == 1


def test_derived(stack, monkeypatch):
    c, s, *_ = stack
    import backend.copilot.research_graph as graph

    raw = graph.collect

    def retrieve(e, t, r, tool, q, phase, *, steps):
        if tool == FINANCE:
            ts=r["as_of"]-timedelta(days=1)
            return financial([{"report_period":date(year,3,31),"published_at":ts,"updated_at":ts,
                "source_url":"url","source_title":"test","net_profit":Decimal(profit),"operating_cash_flow":Decimal(cash),
                "revenue":None,"equity":None,"operating_cost":None,"pe_ttm":None,"pb":None}
                for year,profit,cash in [(2024,1,4),(2025,2,3)]],r["as_of"])
        return raw(e, t, r, tool, q, phase, steps=steps)

    monkeypatch.setattr(graph, "collect", retrieve)
    path = P + "/tasks/" + start(c, plan(c, questions=["财务"], scope=[FINANCE, ANN]))
    s.research.execute(s.tasks.claim())
    task = c.get(path).json()
    assert [x["question"] for x in task["steps"]] == ["财务"]
    report = c.get(P + "/reports/" + task["report_id"]).json()
    assert "经营现金流减少" in report["summary"]
    assert report["reflection_notes"] == []


def test_receipts_and_limits(stack, monkeypatch):
    c, s, *_ = stack
    monkeypatch.setenv("COPILOT_RESEARCH_TIMEOUT_SECONDS", "350")
    monkeypatch.setenv("COPILOT_RESEARCH_ATTEMPT_SECONDS", "200")
    h = {"Idempotency-Key": "draft"}
    data = {"symbol": "300750", "depth": "deep"}
    result = c.post(P + "/plans", headers=h, json=data).json()
    assert result == c.post(P + "/plans", headers=h, json=data).json()
    assert result["effective_budget"]["max_duration_seconds"] == 350
    assert c.post(P + "/plans", headers=h, json={**data, "depth": "quick"}).status_code == 409
    url = P + "/plans/" + result["id"]
    assert c.patch(url, json={"budget": {"max_steps": 9}, "expected_version": 1}).status_code == 400
    assert c.patch(url, json={"budget": {"max_steps": 1}, "expected_version": 1}).status_code == 200
    assert c.patch(url, json={"budget": {"max_steps": 2}, "expected_version": 2}).status_code == 400
    tid = start(c, url, v=2)
    path = P + "/tasks/" + tid
    token = s.tasks.claim()
    assert 199 < (token["execution_deadline_at"] - token["started_at"]).total_seconds() <= 200
    assert c.post(path + "/supplements", json={"question": "海外", "budget": {}}).status_code == 400
    assert c.post(path + "/supplements", json={"question": "海外", "symbol": "600519.SH"}).status_code == 400
    rid = s.research.reserve(token, steps=1)
    s.research.settle(rid, "settled")
    s.research.execute(token)
    task = c.get(path).json()
    assert task["stop_reason"] == "budget_exhausted" and task["retry_count"] == 0
    assert c.post(path + "/retry").status_code == 409


def test_reclaim_after_publish_failure(stack, monkeypatch):
    c, s, bars, _ = stack
    tid = start(c, plan(c))
    token = s.tasks.claim()
    from backend.copilot import tasks

    with monkeypatch.context() as m:
        m.setattr(tasks, "terminal", lambda *_: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            s.research.execute(token)
    s.tasks.advance(token, error="crash")
    with s.database.connect() as db:
        db.execute("update background_task set next_retry_at=null")
    replacement = s.tasks.claim()
    assert replacement["lease_epoch"] > token["lease_epoch"]
    s.research.execute(replacement)
    with s.database.connect() as db:
        assert (
            db.execute("select count(*) n from task_event where event_type='succeeded'").fetchone()["n"] == 1
        )
        assert (
            db.execute("select count(*) n from research_report where task_id=%s", (tid,)).fetchone()["n"] == 1
        )
        assert db.execute("select count(*) n from task_callback_outbox").fetchone()["n"] == 1
    assert len(bars.calls) == 1


def test_unauthorized_and_invalid(stack):
    c, s, *_ = stack
    for i, reason in enumerate(("invalid_plan", "unauthorized")):
        start(c, plan(c), str(i))
        t = s.tasks.claim()
        if i:
            with s.database.connect() as db:
                db.execute("update research_run set owner_id='other' where task_id=%s", (t["id"],))
        else:
            t["payload_json"]["plan_version"] = 999
        s.research.execute(t)
        assert s.tasks.read("default", t["id"])["error_code"] == reason


def test_market_time_window(stack, monkeypatch):
    c, s, *_ = stack
    end = datetime(2025, 5, 1, 14, tzinfo=SH)

    def bars(*_):
        return {
            "adjust": "raw",
            "bars": [
                {"trade_date": d, "high": v, "low": v, "close": v, "volume": int(v)}
                for d, v in [("2025-04-30", "1"), ("2025-05-01", "2"), ("2025-05-02", "3")]
            ],
        }

    monkeypatch.setattr(s.market, "bars", bars)
    start(c, plan(c, as_of=end.isoformat()))
    s.research.execute(s.tasks.claim())
    with s.database.connect() as db:
        snapshot = db.execute("select content from research_evidence_snapshot").fetchone()["content"]
        assert snapshot["high"] == snapshot["low"] == snapshot["mean_volume"] == "1"


def test_poll_read_only(stack, monkeypatch):
    from contextlib import contextmanager

    c, s, *_ = stack
    url = plan(c)
    task = P + "/tasks/" + start(c, url)
    s.research.execute(s.tasks.claim())
    report = P + "/reports/" + c.get(task).json()["report_id"]
    connect = s.database.connect

    @contextmanager
    def read_only():
        with connect() as db:
            db.execute("SET TRANSACTION READ ONLY")
            yield db

    monkeypatch.setattr(s.database, "connect", read_only)
    for path in (url, task, report):
        assert c.get(path).status_code == 200


def test_no_search_no_step(stack):
    c, s, bars, _ = stack
    tid = start(c, plan(c, budget={"max_searches": 0}))
    s.research.execute(s.tasks.claim())
    task = c.get(P + "/tasks/" + tid).json()
    assert not bars.calls and task["stop_reason"] == "budget_exhausted"
    assert task["used"]["steps"] == task["used"]["searches"] == 0


def test_no_empty_task_reservation(stack):
    c, s, *_ = stack
    tid = start(c, plan(c, questions=["海外"], scope=[ANN, NEWS]))
    s.research.execute(s.tasks.claim())
    with s.database.connect() as db:
        rows = db.execute(
            "select * from research_budget_ledger where scope_type='task' and scope_id=%s", (tid,)
        ).fetchall()
    assert sum(r["steps"] for r in rows) == 2
    assert all(any(r[k] for k in ("steps", "searches", "model_calls", "tokens", "cost_usd")) for r in rows)
