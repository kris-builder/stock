from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import test_copilot_p4_wave1 as wave
from test_copilot_p5_ticket05a import P, plan, start

stack = wave.stack
BASE = "/api/copilot"


def test_upgrade(stack):
    db = stack[1].database
    with db.connect() as c:
        c.execute("create table copilot_schema_migration(version text primary key)")
        for p in sorted(Path("backend/copilot/migrations").glob("00*.sql")):
            c.execute(p.read_text(encoding="utf8"))
            c.execute("insert into copilot_schema_migration values(%s)", (p.name,))
    assert db.migrate() == ["010_proactive_notifications.sql", "011_wave2_storage_slimming.sql"]


def watch(stack, level=3, authorized=True):
    c, s, *_ = stack
    tid = start(c, plan(c))
    s.research.execute(s.tasks.claim())
    rid = c.get(P + "/tasks/" + tid).json()["report_id"]
    assert rid
    url = P + "/reports/" + rid + "/watch"
    data = {
        "level": level,
        "authorized": authorized,
        "questions": ["公告披露"],
        "hypotheses": [{"hypothesis": "经营现金流改善"}],
    }

    def submit():
        return c.post(url, json=data, headers={"Idempotency-Key": "watch"})

    res = submit()
    if not authorized:
        assert res.status_code == 403
        return
    assert res.status_code == 201, res.text
    assert submit().json() == res.json()
    return res.json()


def disclose(s, precision="timestamp", identity="A"):
    with s.database.connect() as db:
        db.execute(
            """insert into announcement_directory(symbol,title,source_name,detail_url,published_at,published_precision,external_id)
        values('300750.SZ','现金流公告','巨潮资讯',%s,clock_timestamp(),%s,%s)""",
            ("https://example.org/" + identity, precision, identity),
        )


def test_dispatch(stack):
    c, s, *_ = stack
    g = watch(stack)
    s.proactive.scan()
    assert not s.tasks.claim()
    disclose(s)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: s.proactive.scan(), range(2)))
    t = s.tasks.claim()
    res = c.post(P + "/tasks/" + str(t["id"]) + "/supplements", json={"question": "授权外问题"})
    assert res.status_code == 409 and res.json()["error"]["code"] == "WATCH_SCOPE_LOCKED"
    assert str(t["goal_id"]) == g["id"] and not t["conversation_id"]
    assert not s.tasks.claim()
    assert c.patch(BASE + "/goals/" + g["id"], json={"expected_version": 1, "status": "paused"}).is_success
    assert not s.tasks.advance(t)
    assert c.post(P + "/tasks/" + str(t["id"]) + "/retry", json={}).status_code == 409


def test_l4(stack):
    watch(stack, 4, False)


def test_l2(stack):
    watch(stack, 2)
    assert not stack[1].proactive.active()
    disclose(stack[1])
    stack[1].proactive.scan()
    assert not stack[1].tasks.claim()


def test_delivery(stack, monkeypatch):
    from datetime import datetime, timedelta

    from backend.copilot import notifications as n
    from backend.copilot.market import SHANGHAI

    c, s, *_ = stack
    g = watch(stack)
    disclose(s)
    s.proactive.scan()
    t = s.tasks.claim()
    night = (datetime.now(SHANGHAI) + timedelta(days=1)).replace(hour=23, minute=10, second=0, microsecond=0)
    monkeypatch.setattr(n, "now", lambda c: night)
    s.research.execute(t)
    with s.database.connect() as db:
        r = db.execute("select * from research_report where task_id=%s", (t["id"],)).fetchone()
        assert r and str(r["parent_report_id"]) == g["origin_report_id"]
        assert r["content"]["hypothesis_updates"][0]["status"] == "uncertain"
        assert db.execute("select status from proactive_notification").fetchone()["status"] == "deferred"
    assert c.get(BASE + "/notifications").json()["items"] == []
    s.proactive.release_deferred(now=night + timedelta(hours=9))
    result = c.get(BASE + "/notifications").json()
    assert c.get(BASE + "/notifications?status=").json() == result
    assert result["unread_count"] == 1
    url = BASE + "/notifications/" + result["items"][0]["id"]
    for action in ("read", "dismiss", "pause-goal"):
        assert c.post(url + "/" + action).is_success
    assert c.get(BASE + "/notifications").json()["unread_count"] == 0
    assert len(c.get(BASE + "/artifacts").json()["items"]) == 2


def test_quiet():
    from datetime import datetime

    from backend.copilot.notifications import quiet_until

    for hour, day in [(22, 2), (0, 1), (8, None), (21, None)]:
        result = quiet_until(datetime.fromisoformat(f"2026-01-01T{hour:02}:00:00+08:00"), {})
        assert (result.day if result else None) == day


def test_failed_refresh(stack, monkeypatch):
    c, s, *_ = stack
    g = watch(stack)
    with s.database.connect() as db:
        due = db.execute(
            "update copilot_goal set next_run_at=now()-interval '1 hour' returning next_run_at"
        ).fetchone()
    monkeypatch.setattr(s.proactive, "fetch", lambda *_: 1 / 0)
    s.proactive.refresh()
    with s.database.connect() as db:
        assert db.execute("select next_run_at from copilot_goal").fetchone() == due
    assert "数据未更新" in c.get(BASE + "/goals/" + g["id"]).json()["sync_error"]


def test_revoke_deferred_and_owner(stack, monkeypatch):
    from datetime import datetime, timedelta

    from backend.copilot import notifications
    from backend.copilot.api import get_owner_id

    c, s, *_ = stack
    g = watch(stack)
    disclose(s)
    s.proactive.scan()
    t = s.tasks.claim()
    night = datetime.fromisoformat("2027-01-01T23:10:00+08:00")
    monkeypatch.setattr(notifications, "now", lambda _: night)
    s.research.execute(t)
    with s.database.connect() as db:
        n = db.execute("select * from proactive_notification").fetchone()
        assert n["status"] == "deferred"
    assert c.patch(BASE + "/goals/" + g["id"], json={"expected_version": 1, "status": "paused"}).is_success
    assert c.patch(BASE + "/goals/" + g["id"], json={"expected_version": 2, "status": "active"}).is_success
    with s.database.connect() as db:
        assert db.execute("select status from proactive_notification").fetchone()["status"] == "suppressed"
    s.proactive.release_deferred(now=night + timedelta(hours=9))
    assert c.get(BASE + "/notifications").json()["items"] == []
    c.app.dependency_overrides[get_owner_id] = lambda: "other"
    assert (
        c.post(
            P + "/reports/" + g["origin_report_id"] + "/watch",
            json={"authorized": True},
            headers={"Idempotency-Key": "x"},
        ).status_code
        == 404
    )
    assert c.get(BASE + "/artifacts").json()["items"] == []
    assert c.post(BASE + "/notifications/" + str(n["id"]) + "/read").status_code == 404


def test_midnight_and_budget_replay(stack):
    from datetime import datetime, timedelta

    from backend.copilot.market import SHANGHAI
    from backend.copilot.research_budget import ResearchAutonomyPolicy

    _, s, *_ = stack
    g = watch(stack)
    disclose(s, "date_only")
    s.proactive.scan()
    assert not s.tasks.claim()
    with s.database.connect() as db:
        assert db.execute("select pending_visible_json from copilot_goal").fetchone()["pending_visible_json"]
        db.execute("update announcement_directory set published_at=published_at-interval '1 day'")
    s.research.default_policy = ResearchAutonomyPolicy(tasks=1)
    s.proactive.scan()
    with s.database.connect() as db:
        assert db.execute("select status from proactive_event_log").fetchone()["status"] == "waiting_budget"
    s.research.default_policy = None
    s.proactive.scan()
    t = s.tasks.claim()
    s.research.execute(t)
    s.proactive.scan(datetime.now(SHANGHAI) + timedelta(hours=25))
    assert not s.tasks.claim()
    with s.database.connect() as db:
        assert db.execute("select count(*) n from proactive_event_log").fetchone()["n"] == 1
        db.execute("update announcement_directory set title='现金流更正'")
    s.proactive.scan()
    t = s.tasks.claim()
    assert str(t["goal_id"]) == g["id"]
    with s.database.connect() as db:
        db.execute("update copilot_goal set status='paused'")
    assert not s.tasks.advance(t)


def test_stale_pending(stack):
    _, s, *_ = stack
    watch(stack)
    disclose(s)
    s.proactive.scan()
    with s.database.connect() as db:
        db.execute("update copilot_goal set watch_version=watch_version+1")
    assert not s.tasks.claim()
    with s.database.connect() as db:
        assert (
            db.execute("select status from background_task where goal_id is not null").fetchone()["status"]
            == "cancelled"
        )


def test_preference_change_and_race(stack):
    from concurrent.futures import ThreadPoolExecutor

    c, s, *_ = stack
    g = watch(stack)
    disclose(s)
    s.proactive.scan()
    url = BASE + "/goals/" + g["id"]
    assert c.patch(url, json={"expected_version": 1, "notification_prefs": {"enabled": False}}).is_success
    t = s.tasks.claim()
    assert t
    with ThreadPoolExecutor(2) as pool:
        result = pool.submit(s.research.execute, t)
        assert c.patch(url, json={"expected_version": 2, "status": "paused"}).is_success
        result.result(10)
    assert not c.get(BASE + "/notifications").json()["items"]


def test_quota_after_dismissal(stack):
    from datetime import datetime

    from backend.copilot.notifications import decide
    from backend.copilot.proactive import owner_locks

    c, s, *_ = stack
    g = watch(stack)
    g2 = s.proactive.watch("default", g["origin_report_id"], {"authorized": True}, "second")
    ts = datetime.fromisoformat("2027-01-01T08:00:00+08:00")

    def send(goal):
        with s.database.connect() as db:
            owner_locks(db, "default")
            row = db.execute("select * from copilot_goal where id=%s for update", (goal["id"],)).fetchone()
            n = db.execute(
                """insert into proactive_notification(owner_id,goal_id,goal_version,symbol,report_id,event_fingerprint,
            autonomy_level,status,value_reason,title,summary,payload_json) values('default',%s,1,'300750.SZ',%s,
            copilot_uuidv7()::text,3,'pending','','','','{"evidence_refs":[{}]}') returning *""",
                (row["id"], row["latest_report_id"]),
            ).fetchone()
            decide(db, row, n, ts)
            return str(n["id"])

    for _ in range(2):
        assert c.post(BASE + "/notifications/" + send(g) + "/dismiss").is_success
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(send, [g, g2]))
    assert c.get(BASE + "/notifications").json()["unread_count"] == 1
    with s.database.connect() as db:
        assert (
            db.execute(
                "select count(*) n from proactive_notification where delivered_at is not null"
            ).fetchone()["n"]
            == 3
        )


def test_empty_schema(stack):
    db = stack[1].database
    names = db.migrate()
    assert names == [p.name for p in sorted(Path("backend/copilot/migrations").glob("*.sql"))]
    assert names[-1] == "011_wave2_storage_slimming.sql"
    assert db.migrate() == []


def test_slow_refresh_and_due(stack, monkeypatch):
    from threading import Event

    _, s, *_ = stack
    g = watch(stack)
    started, release = Event(), Event()

    def slow(*_):
        started.set()
        assert release.wait(5)

    monkeypatch.setattr(s.proactive, "fetch", slow)
    s.proactive.tick()
    try:
        assert started.wait(3)
        with s.database.connect() as db:
            db.execute("update copilot_goal set next_run_at=now()-interval '1 hour'")
        s.tasks.schedule()
        s.proactive.scan()
        assert not s.tasks.claim()
        with s.database.connect() as db:
            assert db.execute(
                "select next_run_at>now() as future,version from copilot_goal where id=%s", (g["id"],)
            ).fetchone() == {"future": True, "version": 1}
            assert not db.execute("select 1 from proactive_event_log").fetchone()
    finally:
        release.set()
        s.proactive.future.result(5)


def test_close_anomaly(stack):
    _, s, *_ = stack
    watch(stack)
    with s.database.connect() as db:
        db.execute("""insert into market_bar_cache(symbol,trade_date,adjust,open,high,low,close,volume,pct_chg)
            select '300750.SZ',(now() at time zone 'Asia/Shanghai')::date-i,'raw',1,1,1,1,100,3 from generate_series(1,6) i
            on conflict(symbol,trade_date,adjust) do update set volume=100,pct_chg=3""")
    s.proactive.scan()
    t = s.tasks.claim()
    assert t and t["source_channel"] == "event"
    s.research.execute(t)
    with s.database.connect() as db:
        assert db.execute("select status from proactive_event_log").fetchone()["status"] == "completed"


def test_cross_midnight_fingerprint(stack):
    from datetime import datetime, timedelta

    from backend.copilot.notifications import decide
    from backend.copilot.proactive import owner_locks

    _, s, *_ = stack
    g = watch(stack)
    start = datetime.fromisoformat("2027-01-01T21:00:00+08:00")
    with s.database.connect() as db:
        owner_locks(db, "default")
        goal = db.execute("select * from copilot_goal where id=%s for update", (g["id"],)).fetchone()
        for hours, status in [(0, "delivered"), (12, "suppressed"), (24, "delivered")]:
            n = db.execute(
                """insert into proactive_notification(owner_id,goal_id,goal_version,symbol,report_id,event_fingerprint,
            autonomy_level,status,value_reason,title,summary,payload_json) values('default',%s,1,'300750.SZ',%s,
            'same',3,'pending','','','','{"evidence_refs":[{}]}') returning *""",
                (goal["id"], goal["latest_report_id"]),
            ).fetchone()
            decide(db, goal, n, start + timedelta(hours=hours))
            assert (
                db.execute("select status from proactive_notification where id=%s", (n["id"],)).fetchone()[
                    "status"
                ]
                == status
            )


def test_immutable_claim_and_retry(stack, monkeypatch):
    from backend.copilot import research_graph

    c, s, *_ = stack
    g = watch(stack)
    disclose(s)
    s.proactive.scan()
    t = s.tasks.claim()
    publish = research_graph.publish

    def tamper(db, run, body):
        body["hypothesis_updates"][0]["status"] = "supported"
        return publish(db, run, body)

    with monkeypatch.context() as m:
        m.setattr(research_graph, "publish", tamper)
        s.research.execute(t)
    with s.database.connect() as db:
        assert not db.execute("select * from research_report where task_id=%s", (t["id"],)).fetchone()
        assert not db.execute("select * from proactive_notification").fetchone()
    res = c.post(P + "/tasks/" + str(t["id"]) + "/retry", json={})
    assert res.status_code == 202, res.text
    retry = s.tasks.claim()
    assert str(retry["goal_id"]) == g["id"] and retry["event_log_id"] == t["event_log_id"]
    s.research.execute(retry)
    with s.database.connect() as db:
        assert db.execute("select count(*) n from proactive_notification").fetchone()["n"] == 1
        assert db.execute("select count(*) n from research_report").fetchone()["n"] == 2


def test_data_retry_and_chained_parent(stack, monkeypatch):
    _, s, *_ = stack
    g = watch(stack, 4)
    disclose(s)
    with s.database.connect() as db:
        db.execute("update copilot_goal set sync_error='数据未更新'")
    s.proactive.scan()
    assert not s.tasks.claim()
    with s.database.connect() as db:
        assert db.execute("select status from proactive_event_log").fetchone()["status"] == "waiting_data"
        db.execute("update copilot_goal set sync_error=null")
    s.proactive.scan()
    t = s.tasks.claim()
    s.research.execute(t)
    disclose(s, identity="B")
    s.proactive.scan()
    t2 = s.tasks.claim()
    with s.database.connect() as db:
        parent = db.execute("select * from research_report where task_id=%s", (t["id"],)).fetchone()
        run = s.research.run(db, t2["id"])
        assert run["parent_report_id"] == parent["id"] and run["as_of"] > parent["as_of"]
        assert str(parent["parent_report_id"]) == g["origin_report_id"]


def test_pdf_failure_is_local(stack, monkeypatch):
    from types import SimpleNamespace

    from backend.copilot import disclosures

    _, s, *_ = stack
    watch(stack)
    s.proactive.scan()
    monkeypatch.setattr(s.announcements, "sync_source", SimpleNamespace(fetch=lambda *a, **kw: []))
    monkeypatch.setattr(s.market, "bars", lambda *_: None)
    calls = []

    def download(url):
        calls.append(url)
        return url.encode(), url

    def extract(raw, year):
        if raw.endswith(b"bad"):
            raise ValueError("empty_or_scanned")
        return [{"text": "股票代码：300750", "tables": []}]

    monkeypatch.setattr(disclosures, "download", download)
    monkeypatch.setattr(disclosures, "extract", extract)
    disclose(s, identity="good")
    disclose(s, identity="bad")
    with s.database.connect() as db:
        db.execute("update copilot_goal set baseline_established_at=now()-interval '7 days'")
        db.execute(
            "update announcement_directory set attachment_url='https://static.cninfo.com.cn/'||external_id"
        )
        db.execute("""insert into market_bar_cache(symbol,trade_date,adjust,open,high,low,close,volume,pct_chg)
            select '300750.SZ',(now() at time zone 'Asia/Shanghai')::date-i,'raw',1,1,1,1,100,3 from generate_series(1,6) i
            on conflict(symbol,trade_date,adjust) do update set volume=100,pct_chg=3""")
    s.proactive.refresh()
    with s.database.connect() as db:
        assert not db.execute("select sync_error from copilot_goal").fetchone()["sync_error"]
        assert {d["parse_status"] for d in db.execute("select parse_status from announcement_document")} == {
            "empty_or_scanned",
            "parsed",
        }
        db.execute("update copilot_goal set next_sync_retry_at=null")
    s.proactive.refresh()
    assert len(calls) == 2
    for _ in range(3):
        t = s.tasks.claim()
        assert t
        s.research.execute(t)
        s.proactive.scan()
    with s.database.connect() as db:
        assert {
            x["event_type"]
            for x in db.execute("select event_type from proactive_event_log where status='completed'")
        } == {"announcement", "price_anomaly"}


def test_shared_symbol_baseline(stack, monkeypatch):
    from backend.copilot.disclosures import store

    _, s, *_ = stack
    old = watch(stack)
    with s.database.connect() as db:
        db.execute("update copilot_goal set baseline_established_at=now()-interval '10 days'")
    s.proactive.watch("default", old["origin_report_id"], {"authorized": True}, "next")

    def fetch(*_):
        disclose(s)
        with s.database.connect() as db:
            row = db.execute(
                "update announcement_directory set published_at=now()-interval '5 days' returning *"
            ).fetchone()
        store(s.database, row, "url", "url", b"pdf", [])

    monkeypatch.setattr(s.proactive, "fetch", fetch)
    s.proactive.refresh()
    with s.database.connect() as db:
        assert [str(r["goal_id"]) for r in db.execute("select goal_id from proactive_event_log")] == [
            old["id"]
        ]
