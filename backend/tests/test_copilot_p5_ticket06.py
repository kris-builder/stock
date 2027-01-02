"""Slimmed Ticket 06 tests aligned with Wave 4B light watchlist alerts."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import test_copilot_p4_wave1 as wave
from test_copilot_p5_ticket05a import P, start

from backend.copilot.market import SHANGHAI
from backend.copilot.notifications import deliver_or_defer, quiet_until

stack = wave.stack
BASE = "/api/copilot"


def test_upgrade(stack):
    db = stack[1].database
    with db.connect() as c:
        c.execute("create table copilot_schema_migration(version text primary key)")
        for p in sorted(Path("backend/copilot/migrations").glob("00*.sql")):
            c.execute(p.read_text(encoding="utf8"))
            c.execute("insert into copilot_schema_migration values(%s)", (p.name,))
    assert db.migrate() == [
        "010_proactive_notifications.sql",
        "011_wave2_storage_slimming.sql",
        "012_wave4_schema_slimming.sql",
        "013_phase6a_memory_bitemporal.sql",
    ]


def test_empty_schema(stack):
    db = stack[1].database
    names = db.migrate()
    assert names == [p.name for p in sorted(Path("backend/copilot/migrations").glob("*.sql"))]
    assert names[-1] == "013_phase6a_memory_bitemporal.sql"
    assert db.migrate() == []


def test_quiet():
    for hour, day in [(22, 2), (0, 1), (8, None), (21, None)]:
        result = quiet_until(datetime.fromisoformat(f"2026-01-01T{hour:02}:00:00+08:00"), {})
        assert (result.day if result else None) == day


def test_report_watch_bridge_and_delivery(stack):
    c, s, *_ = stack
    tid = start(c)
    s.research.execute(s.tasks.claim())
    rid = c.get(P + "/tasks/" + tid).json()["report_id"]
    assert rid

    res = c.post(
        P + "/reports/" + rid + "/watch",
        json={"watch_focus": "关注经营现金流改善", "alert_enabled": True},
    )
    assert res.status_code == 201, res.text
    watched = res.json()
    assert watched["symbol"] == "300750.SZ"
    assert watched["alert_enabled"] is True
    assert watched["watch_focus"] == "关注经营现金流改善"

    daytime = datetime.now(SHANGHAI).replace(hour=14, minute=0, second=0, microsecond=0)
    with s.database.connect() as db:
        db.execute(
            """insert into announcement_directory(symbol,title,source_name,detail_url,published_at,published_precision,external_id)
        values('300750.SZ','现金流公告','巨潮资讯','https://example.org/A',%s,'timestamp','A')""",
            (daytime - timedelta(minutes=5),),
        )
    s.proactive.poll(instant=daytime, sync=False, baseline_on_first_scan=False)
    # Light alerts do NOT automatically dispatch heavy stock_research tasks.
    assert not s.tasks.claim()

    result = c.get(BASE + "/notifications").json()
    assert c.get(BASE + "/notifications?status=").json() == result
    assert result["unread_count"] == len(result["items"])
    assert {item["event_type"] for item in result["items"]} >= {"announcement"}
    for item in result["items"]:
        nid = item["id"]
        assert c.post(BASE + "/notifications/" + nid + "/read").is_success
        assert c.post(BASE + "/notifications/" + nid + "/dismiss").is_success
    assert c.get(BASE + "/notifications").json()["unread_count"] == 0


def test_quota_after_dismissal_and_concurrency(stack):
    c, s, *_ = stack
    s.ready()
    s.watchlist.update_watch("300750.SZ", {"alert_enabled": True, "daily_limit": 3})
    s.watchlist.update_watch("600519.SH", {"alert_enabled": True, "daily_limit": 3})
    ts = datetime.fromisoformat("2027-01-01T09:00:00+08:00")

    def send(symbol, idx):
        with s.database.connect() as db:
            watch = db.execute("select * from watchlist_item where symbol=%s", (symbol,)).fetchone()
            n = deliver_or_defer(
                db,
                watch,
                {
                    "event_type": "announcement",
                    "event_fingerprint": f"fp-{symbol}-{idx}",
                    "title": f"title-{idx}",
                    "source_url": f"https://example.org/{idx}",
                    "source_title": f"source-{idx}",
                },
                "两句快评摘要。",
                ts,
            )
            return n["id"]

    for i in range(2):
        assert c.post(BASE + "/notifications/" + send("300750.SZ", i) + "/dismiss").is_success
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda args: send(*args), [("300750.SZ", 2), ("600519.SH", 3)]))
    assert c.get(BASE + "/notifications").json()["unread_count"] == 1
    with s.database.connect() as db:
        assert (
            db.execute(
                "select count(*) n from proactive_notification where delivered_at is not null"
            ).fetchone()["n"]
            == 3
        )


def test_cross_midnight_fingerprint(stack):
    _, s, *_ = stack
    s.ready()
    s.watchlist.update_watch("300750.SZ", {"alert_enabled": True, "daily_limit": 5})
    start_ts = datetime.fromisoformat("2027-01-01T21:00:00+08:00")
    with s.database.connect() as db:
        watch = db.execute("select * from watchlist_item where symbol='300750.SZ'").fetchone()
        for hours, expected in [(0, "delivered"), (12, "suppressed"), (24, "delivered")]:
            n = deliver_or_defer(
                db,
                watch,
                {
                    "event_type": "announcement",
                    "event_fingerprint": "same",
                    "title": "同一公告",
                    "source_url": "https://example.org/same",
                    "source_title": "同一公告",
                },
                "两句快评。",
                start_ts + timedelta(hours=hours),
            )
            assert n["status"] == expected


def test_close_anomaly_and_deferred_disable(stack):
    _, s, *_ = stack
    s.ready()
    s.watchlist.update_watch("300750.SZ", {"alert_enabled": True, "watch_focus": "关注放量异动"})
    night = datetime.fromisoformat("2027-01-02T23:00:00+08:00")
    with s.database.connect() as db:
        db.execute(
            """insert into market_bar_cache(symbol,trade_date,adjust,open,high,low,close,volume,pct_chg)
            select '300750.SZ', date '2027-01-02' - i, 'raw', 10, 11, 9, 10, 100, 3.5
            from generate_series(0, 5) i
            on conflict(symbol,trade_date,adjust) do update set volume=100, pct_chg=3.5"""
        )
    outcome = s.proactive.check_symbol("300750.SZ", instant=night, sync=False, baseline_on_first_scan=False)
    assert len(outcome["created"]) == 1 and outcome["created"][0]["status"] == "deferred"

    # Disabling alerts while deferred suppresses it on release.
    s.watchlist.update_watch("300750.SZ", {"alert_enabled": False})
    assert s.proactive.release_deferred(night + timedelta(hours=10)) == 0
    with s.database.connect() as db:
        assert db.execute("select status from proactive_notification").fetchone()["status"] == "suppressed"
