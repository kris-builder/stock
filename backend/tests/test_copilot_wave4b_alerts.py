"""Wave 4B tests: light watchlist alerts, 2-sentence LLM commentary, quiet hours, quota, and deep-research escalation."""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from test_copilot_p4_wave1 import BarsFixture, CatalogFixture

from backend.app import create_app
from backend.copilot.market import SHANGHAI
from backend.copilot.mcp_server import ToolExecutionContext
from backend.copilot.notifications import deliver_or_defer, quiet_until
from backend.copilot.service import CopilotService

BASE = "/api/copilot"
RETIRED_TABLES = (
    "copilot_goal",
    "owner_goal_seq",
    "goal_revision",
    "conversation_goal_cursor",
    "proactive_event_log",
)


@pytest.fixture
def env_stack(tmp_path):
    database_url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not database_url:
        pytest.skip("Wave 4B integration tests require TEST_DATABASE_URL or DATABASE_URL")
    schema = "copilot_w4b_" + uuid4().hex
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        test_database = make_conninfo(database_url, options=f"-c search_path={schema},public")
        primary, fallback = BarsFixture(), BarsFixture()
        service = CopilotService(
            test_database,
            catalog_source=CatalogFixture(),
            bar_sources=(primary, fallback),
        )
        try:
            with TestClient(create_app(tmp_path, copilot=service)) as client:
                yield client, service
        finally:
            service.close()
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def _insert_announcement(service, symbol="300750.SZ", title="2026年海外产能扩建公告", external_id="ann-1", ts=None):
    published = ts or datetime(2026, 12, 15, 10, 30, tzinfo=SHANGHAI)
    with service.database.connect() as conn:
        conn.execute(
            """
            INSERT INTO announcement_directory (
                symbol, title, source_name, detail_url, attachment_url,
                published_at, published_precision, external_id, metadata_json
            )
            VALUES (%s, %s, '巨潮资讯', %s, %s, %s, 'timestamp', %s, '{}'::jsonb)
            """,
            (
                symbol,
                title,
                f"https://www.cninfo.com.cn/detail/{external_id}",
                f"https://static.cninfo.com.cn/finalpage/{external_id}.PDF",
                published,
                external_id,
            ),
        )


def _insert_bars(service, symbol="300750.SZ", *, latest_day=date(2026, 12, 15), pct_chg="4.25", latest_vol=1000, prior_vol=1000):
    with service.database.connect() as conn:
        for offset in range(5, -1, -1):
            day = latest_day - timedelta(days=offset)
            is_latest = offset == 0
            conn.execute(
                """
                INSERT INTO market_bar_cache (symbol, trade_date, adjust, open, high, low, close, volume, pct_chg)
                VALUES (%s, %s, 'raw', 200.0, 210.0, 198.0, %s, %s, %s)
                ON CONFLICT (symbol, trade_date, adjust)
                DO UPDATE SET close = EXCLUDED.close, volume = EXCLUDED.volume, pct_chg = EXCLUDED.pct_chg
                """,
                (
                    symbol,
                    day,
                    Decimal("208.50") if is_latest else Decimal("200.00"),
                    latest_vol if is_latest else prior_vol,
                    Decimal(pct_chg) if is_latest else Decimal("0.50"),
                ),
            )


def test_migration_fresh_and_upgrade_from_011_drops_legacy_tables(env_stack):
    _, service = env_stack
    migrations_dir = Path("backend/copilot/migrations")
    all_files = sorted(migrations_dir.glob("*.sql"))

    # 1. Upgrade path: apply 001..011, seed legacy goal + notification, then run migrate() to apply 012.
    with service.database.connect() as conn:
        conn.execute("CREATE TABLE copilot_schema_migration(version text PRIMARY KEY)")
        for path in all_files:
            if path.name.startswith("012_"):
                continue
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO copilot_schema_migration VALUES (%s)", (path.name,))
        goal_id = conn.execute(
            """
            INSERT INTO copilot_goal (
                owner_id, title, objective, status, source_type,
                task_payload_json, schedule_type, schedule_spec_json,
                auth_scope_json, notification_prefs_json
            )
            VALUES ('default', '旧目标', '测试升级', 'active', 'user', '{}', 'none', '{}', '{}', '{}')
            RETURNING id
            """
        ).fetchone()["id"]
        conn.execute(
            """
            INSERT INTO proactive_notification (
                owner_id, goal_id, goal_version, symbol, event_fingerprint,
                autonomy_level, status, value_reason, title, summary, payload_json, delivered_at
            )
            VALUES (
                'default', %s, 1, '300750.SZ', 'legacy-fp',
                3, 'delivered', '旧提醒', '旧标题', '旧摘要', '{}'::jsonb, now()
            )
            """,
            (goal_id,),
        )

    applied = service.database.migrate()
    assert applied == ["012_wave4_schema_slimming.sql"]
    assert service.database.migrate() == []

    with service.database.connect() as conn:
        existing_tables = {
            row["tablename"]
            for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
            ).fetchall()
        }
        for retired in RETIRED_TABLES:
            assert retired not in existing_tables

        watch_cols = {
            row["column_name"]
            for row in conn.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = 'watchlist_item'
                """
            ).fetchall()
        }
        assert {
            "watch_focus",
            "alert_enabled",
            "quiet_start",
            "quiet_end",
            "daily_limit",
            "anomaly_pct_threshold",
            "volume_ratio_threshold",
            "observed_json",
            "last_checked_at",
            "updated_at",
        } <= watch_cols

        notif_cols = {
            row["column_name"]
            for row in conn.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = 'proactive_notification'
                """
            ).fetchall()
        }
        assert {
            "id",
            "symbol",
            "event_type",
            "event_fingerprint",
            "title",
            "summary",
            "source_url",
            "source_title",
            "report_id",
            "status",
            "deliver_after",
            "delivered_at",
            "read_at",
            "dismissed_at",
            "payload_json",
            "created_at",
        } == notif_cols
        # Legacy delivered row preserved across 011->012 upgrade.
        preserved = conn.execute("SELECT title, summary, status FROM proactive_notification").fetchall()
        assert len(preserved) == 1 and preserved[0]["title"] == "旧标题"


def test_watchlist_alert_update_auto_add_and_removed_goals_api(env_stack):
    client, service = env_stack
    service.ready()

    # Legacy /goals endpoints are completely removed.
    assert client.get(f"{BASE}/goals").status_code == 404
    assert client.post(f"{BASE}/goals", json={"title": "x", "objective": "y"}).status_code == 404

    # Auto-adds seeded symbol 300750.SZ to watchlist and enables light alert without auth/version locks.
    resp = client.patch(
        f"{BASE}/watchlist/300750",
        json={
            "watch_focus": "重点盯紧海外储能订单与毛利率变化",
            "alert_enabled": True,
            "anomaly_pct_threshold": 4.0,
            "volume_ratio_threshold": 2.0,
            "quiet_start": "22:30",
            "quiet_end": "07:30",
            "daily_limit": 5,
        },
    )
    assert resp.status_code == 200, resp.text
    item = resp.json()
    assert item["symbol"] == "300750.SZ"
    assert item["watch_focus"] == "重点盯紧海外储能订单与毛利率变化"
    assert item["alert_enabled"] is True
    assert item["quiet_start"] == "22:30" and item["quiet_end"] == "07:30"
    assert item["daily_limit"] == 5
    assert item["anomaly_pct_threshold"] == 4.0
    assert item["volume_ratio_threshold"] == 2.0

    listed = client.get(f"{BASE}/watchlist").json()["items"]
    assert len(listed) == 1 and listed[0]["watch_focus"] == "重点盯紧海外储能订单与毛利率变化"

    # Re-updating watch_focus keeps alert_enabled intact without resetting anything.
    resp2 = client.patch(f"{BASE}/watchlist/300750.SZ", json={"watch_focus": "新增关注碳酸锂成本"})
    assert resp2.status_code == 200
    assert resp2.json()["alert_enabled"] is True
    assert resp2.json()["watch_focus"] == "新增关注碳酸锂成本"

    # Unknown symbol not in catalog is rejected.
    bad = client.patch(f"{BASE}/watchlist/609999.SH", json={"alert_enabled": True})
    assert bad.status_code == 404


def test_announcement_and_price_anomaly_llm_and_fallback_no_auto_research(env_stack, monkeypatch):
    client, service = env_stack
    service.ready()
    daytime = datetime(2026, 12, 15, 15, 30, tzinfo=SHANGHAI)

    # Mock LLM commentary.
    prompts: list[dict] = []

    def fake_llm(prompt: dict) -> str:
        prompts.append(prompt)
        return f"【快评】{prompt['symbol']}出现{prompt['event_type']}新动态，与关注要点直接相关。建议查看原文核实核心数据。"

    service.proactive.alert_llm = fake_llm
    client.patch(
        f"{BASE}/watchlist/300750.SZ",
        json={"watch_focus": "海外产能与毛利率", "alert_enabled": True},
    )
    _insert_announcement(service, "300750.SZ", "匈牙利工厂投产进展公告", "ann-hu", ts=daytime - timedelta(hours=1))
    _insert_bars(service, "300750.SZ", latest_day=date(2026, 12, 15), pct_chg="3.85", latest_vol=2200, prior_vol=1000)

    outcome = service.proactive.check_symbol(
        "300750.SZ", instant=daytime, sync=False, baseline_on_first_scan=False
    )
    assert outcome["checked"] is True
    assert len(outcome["created"]) == 2
    assert len(prompts) == 2
    types = {item["event_type"] for item in outcome["created"]}
    assert types == {"announcement", "price_anomaly"}
    for item in outcome["created"]:
        assert item["status"] == "delivered"
        assert item["summary"].startswith("【快评】")
        assert item["source_url"] and item["source_title"]

    # Default does NOT auto-dispatch heavy stock_research background tasks.
    with service.database.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM background_task").fetchone()["n"] == 0

    # Second check produces 0 new alerts (observed_json dedup).
    second = service.proactive.check_symbol("300750.SZ", instant=daytime + timedelta(minutes=5), sync=False)
    assert second["created"] == []

    # Fallback deterministic 2-sentence Chinese summary when LLM fails or is unconfigured.
    def broken_llm(_prompt):
        raise RuntimeError("upstream down")

    service.proactive.alert_llm = broken_llm
    _insert_announcement(service, "300750.SZ", "2026年三季度业绩预告", "ann-q3", ts=daytime + timedelta(minutes=10))
    third = service.proactive.check_symbol("300750.SZ", instant=daytime + timedelta(minutes=15), sync=False)
    assert len(third["created"]) == 1
    fallback_summary = third["created"][0]["summary"]
    assert "宁德时代" in fallback_summary and "2026年三季度业绩预告" in fallback_summary and "海外产能与毛利率" in fallback_summary

    # Also verify unconfigured DeepSeek client falls back cleanly.
    service.proactive.alert_llm = None
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)
    _insert_bars(service, "300750.SZ", latest_day=date(2026, 12, 16), pct_chg="1.00", latest_vol=2100, prior_vol=1000)
    fourth = service.proactive.check_symbol(
        "300750.SZ",
        instant=datetime(2026, 12, 16, 15, 30, tzinfo=SHANGHAI),
        sync=False,
    )
    assert len(fourth["created"]) == 1
    assert fourth["created"][0]["event_type"] == "price_anomaly"
    assert "量比 2.10 倍" in fourth["created"][0]["summary"]


def test_dedup_quiet_hours_release_quota_and_read_dismiss(env_stack, monkeypatch):
    client, service = env_stack
    service.ready()
    monkeypatch.setenv("COPILOT_NOTIFICATION_DAILY_LIMIT", "3")

    assert quiet_until(datetime.fromisoformat("2026-12-15T22:00:00+08:00"), {}).day == 16
    assert quiet_until(datetime.fromisoformat("2026-12-15T07:59:00+08:00"), {}).day == 15
    assert quiet_until(datetime.fromisoformat("2026-12-15T08:00:00+08:00"), {}) is None

    service.watchlist.update_watch("300750.SZ", {"alert_enabled": True, "watch_focus": "关注现金流", "daily_limit": 3})
    service.watchlist.update_watch("600519.SH", {"alert_enabled": True, "watch_focus": "关注批价", "daily_limit": 3})

    # 1. Quiet hours defer -> release after 08:00.
    night = datetime(2026, 12, 15, 23, 10, tzinfo=SHANGHAI)
    _insert_announcement(service, "300750.SZ", "晚间公告A", "ann-night", ts=night - timedelta(minutes=5))
    res_night = service.proactive.check_symbol(
        "300750.SZ", instant=night, sync=False, baseline_on_first_scan=False
    )
    assert len(res_night["created"]) == 1
    assert res_night["created"][0]["status"] == "deferred"
    assert client.get(f"{BASE}/notifications").json()["items"] == []

    released = service.proactive.release_deferred(datetime(2026, 12, 16, 8, 5, tzinfo=SHANGHAI))
    assert released == 1
    listed = client.get(f"{BASE}/notifications").json()
    assert listed["unread_count"] == 1
    nid = listed["items"][0]["id"]

    # Read & dismiss.
    assert client.post(f"{BASE}/notifications/{nid}/read").status_code == 200
    assert client.get(f"{BASE}/notifications?status=unread").json()["items"] == []
    assert client.get(f"{BASE}/notifications").json()["unread_count"] == 0
    assert client.post(f"{BASE}/notifications/{nid}/dismiss").status_code == 200
    assert client.get(f"{BASE}/notifications").json()["items"] == []

    # 2. Global daily quota (3/day, already 1 delivered today even after dismiss).
    day_ts = datetime(2026, 12, 16, 10, 0, tzinfo=SHANGHAI)
    with service.database.connect() as conn:
        watch = conn.execute("SELECT * FROM watchlist_item WHERE symbol='600519.SH'").fetchone()
        r1 = deliver_or_defer(
            conn,
            watch,
            {"event_type": "announcement", "event_fingerprint": "fp-1", "title": "T1", "source_url": "u1", "source_title": "S1"},
            "摘要1",
            day_ts,
        )
        r2 = deliver_or_defer(
            conn,
            watch,
            {"event_type": "announcement", "event_fingerprint": "fp-2", "title": "T2", "source_url": "u2", "source_title": "S2"},
            "摘要2",
            day_ts + timedelta(minutes=1),
        )
        r3 = deliver_or_defer(
            conn,
            watch,
            {"event_type": "announcement", "event_fingerprint": "fp-3", "title": "T3", "source_url": "u3", "source_title": "S3"},
            "摘要3",
            day_ts + timedelta(minutes=2),
        )
        assert r1["status"] == "delivered"
        assert r2["status"] == "delivered"
        assert r3["status"] == "suppressed"

        # 3. 24-hour rolling fingerprint dedup across days.
        dup_within_24h = deliver_or_defer(
            conn,
            watch,
            {"event_type": "announcement", "event_fingerprint": "fp-1", "title": "T1", "source_url": "u1", "source_title": "S1"},
            "重复摘要",
            day_ts + timedelta(hours=12),
        )
        assert dup_within_24h["status"] == "suppressed"
        after_24h = deliver_or_defer(
            conn,
            watch,
            {"event_type": "announcement", "event_fingerprint": "fp-1", "title": "T1", "source_url": "u1", "source_title": "S1"},
            "24小时后摘要",
            day_ts + timedelta(hours=24),
        )
        assert after_24h["status"] == "delivered"


def test_deep_research_escalation_backfills_report_id(env_stack):
    client, service = env_stack
    service.ready()
    daytime = datetime(2026, 12, 15, 14, 0, tzinfo=SHANGHAI)

    service.watchlist.update_watch("300750.SZ", {"alert_enabled": True, "watch_focus": "储能出货"})
    _insert_announcement(service, "300750.SZ", "海外储能大单公告", "ann-deep", ts=daytime - timedelta(minutes=10))
    _insert_bars(service, "300750.SZ", latest_day=date(2026, 12, 15), pct_chg="1.20", latest_vol=1000, prior_vol=1000)

    created = service.proactive.check_symbol(
        "300750.SZ", instant=daytime, sync=False, baseline_on_first_scan=False
    )["created"]
    assert len(created) == 1
    nid = created[0]["id"]

    # Click "一键展开深研".
    escalate = client.post(f"{BASE}/notifications/{nid}/deep-research")
    assert escalate.status_code == 202, escalate.text
    body = escalate.json()
    assert body["symbol"] == "300750.SZ"
    assert body["task_id"]
    assert body["report_id"] is None

    # Idempotent repeat click returns the same in-flight task_id.
    again = client.post(f"{BASE}/notifications/{nid}/deep-research")
    assert again.status_code == 202
    assert again.json()["task_id"] == body["task_id"]

    # Execute the queued research task and verify report_id backfills on proactive_notification.
    task = service.tasks.claim()
    assert task and str(task["id"]) == body["task_id"]
    service.research.execute(task)

    with service.database.connect() as conn:
        notif = conn.execute("SELECT report_id FROM proactive_notification WHERE id = %s", (nid,)).fetchone()
        run = conn.execute("SELECT published_report_id FROM background_task WHERE id = %s", (task["id"],)).fetchone()
    assert run["published_report_id"] is not None
    assert notif["report_id"] == run["published_report_id"]

    # Follow-up deep-research call reports completed with backfilled report_id.
    done = client.post(f"{BASE}/notifications/{nid}/deep-research")
    assert done.status_code == 202
    assert done.json()["report_id"] == str(run["published_report_id"])


def test_chat_tool_and_epoch_snapshot_use_light_watchlist(env_stack, monkeypatch):
    client, service = env_stack
    service.ready()

    ctx = ToolExecutionContext("conv-1", "turn-1", 0, "default", "call-1")
    result = service.toolbox.execute(
        "update_watchlist_alert",
        {"symbol": "600519", "watch_focus": "关注直营占比与批价", "alert_enabled": True},
        context=ctx,
    )
    assert result.data["symbol"] == "600519.SH"
    assert result.data["alert_enabled"] is True
    assert result.data["watch_focus"] == "关注直营占比与批价"

    turn1 = service.chat_store.begin_turn("conv-1", "t1", "你好", None, None)
    assert "目标实时" not in turn1.messages[-1]["content"]
    assert "关注直营占比与批价" in turn1.messages[1]["content"]
    service.chat_store.append(turn1.conversation_id, "t1", "assistant_final", "好的")

    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
    turn2 = service.chat_store.begin_turn("conv-1", "t2", "继续", None, None)
    assert turn2.epoch_rotated is True
    assert "关注直营占比与批价" in turn2.messages[1]["content"]
    assert "active_watchlist" in turn2.messages[1]["content"]

    # Manual POST /watchlist/check endpoint works cleanly.
    check_resp = client.post(f"{BASE}/watchlist/check?sync=false")
    assert check_resp.status_code == 200
    assert "600519.SH" in check_resp.json()["checked_symbols"]
