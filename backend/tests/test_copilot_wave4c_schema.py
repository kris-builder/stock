"""Wave 4C tests: schema consolidation (<=14 core tables), one-click research, in-process runs, and Wave 4B P1 fixes."""
from __future__ import annotations

import json
import os
import threading
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from test_copilot_p4_wave1 import BarsFixture, CatalogFixture

from backend.app import create_app
from backend.copilot.chat_store import ChatEntry
from backend.copilot.market import SHANGHAI
from backend.copilot.models import MarketError
from backend.copilot.runs import RunRegistry, conversation_for
from backend.copilot.service import CopilotService

BASE = "/api/copilot"

EXPECTED_CORE_TABLES = {
    "symbol_catalog",
    "watchlist_item",
    "market_bar_cache",
    "market_bar_sync",
    "financial_metric_snapshot",
    "announcement_directory",
    "announcement_document",
    "announcement_chunk",
    "chat_entry",
    "memory_document",
    "kv_cache",
    "background_task",
    "research_report",
    "proactive_notification",
}

ALL_22_DROPPED_TABLES = (
    # Wave 4A (3)
    "memory_revision",
    "epoch_memory_snapshot",
    "memory_consolidation_cursor",
    # Wave 4B (5)
    "copilot_goal",
    "owner_goal_seq",
    "goal_revision",
    "conversation_goal_cursor",
    "proactive_event_log",
    # Wave 4C (14)
    "announcement_parent",
    "operation_receipt",
    "research_receipt",
    "research_budget_ledger",
    "research_report_section",
    "research_evidence_snapshot",
    "research_run_step",
    "research_run",
    "research_plan_version",
    "research_plan",
    "task_callback_receipt",
    "task_callback_outbox",
    "task_event",
    "chat_run_lease",
)


def _db_url() -> str:
    url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("Wave 4C PG16 tests require TEST_DATABASE_URL or DATABASE_URL")
    return url


@pytest.fixture
def env_stack(tmp_path):
    database_url = _db_url()
    schema = "copilot_w4c_" + uuid4().hex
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
            admin.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema + "_ckpt")))
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def _insert_announcement(
    service,
    symbol: str = "300750.SZ",
    title: str = "2026年海外产能扩建公告",
    external_id: str = "ann-1",
    ts: datetime | None = None,
):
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


def _insert_bars(
    service,
    symbol: str = "300750.SZ",
    *,
    latest_day: date = date(2026, 12, 15),
    pct_chg: str = "4.25",
    latest_vol: int = 1000,
    prior_vol: int = 1000,
):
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


def _query_schema_tables(conn) -> set[str]:
    rows = conn.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_type = 'BASE TABLE'
        """
    ).fetchall()
    return {row["table_name"] for row in rows}


def test_fresh_001_to_012_migration_table_count_and_dropped_tables(env_stack):
    _, service = env_stack
    service.database.migrate()
    assert service.database.migrate() == []

    with service.database.connect() as conn:
        all_tables = _query_schema_tables(conn)
        core_tables = all_tables - {"copilot_schema_migration"}
        assert len(core_tables) <= 14
        assert core_tables == EXPECTED_CORE_TABLES
        for dropped in ALL_22_DROPPED_TABLES:
            assert dropped not in all_tables


def test_upgrade_011_to_012_preserves_research_data_and_drops_22_tables(env_stack):
    _, service = env_stack
    migrations_dir = Path("backend/copilot/migrations")
    all_files = sorted(migrations_dir.glob("*.sql"))

    with service.database.connect() as conn:
        conn.execute("CREATE TABLE copilot_schema_migration(version text PRIMARY KEY)")
        for path in all_files:
            if path.name.startswith("012_"):
                continue
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO copilot_schema_migration VALUES (%s)", (path.name,))

        # Seed legacy rows across tables that 012 consolidates or drops.
        parent_id = conn.execute(
            """
            INSERT INTO announcement_parent (
                symbol, title, source_url, published_at, source_name, parent_index, content_markdown
            )
            VALUES (
                '300750.SZ', '旧公告', 'https://example.org/a.pdf',
                '2026-12-01T10:00:00+08:00', '巨潮资讯', 0, '父段落正文'
            )
            RETURNING id
            """
        ).fetchone()["id"]
        chunk_id = conn.execute(
            """
            INSERT INTO announcement_chunk (
                symbol, title, source_url, published_at, content_markdown, parent_id
            )
            VALUES (
                '300750.SZ', '旧公告', 'https://example.org/a.pdf',
                '2026-12-01T10:00:00+08:00', '子片段正文', %s
            )
            RETURNING id
            """,
            (parent_id,),
        ).fetchone()["id"]

        task_id = conn.execute(
            """
            INSERT INTO background_task (
                owner_id, source_channel, trigger_type, task_type,
                request_hash, payload_json, payload_summary, max_retries, status
            )
            VALUES ('default', 'http', 'once', 'stock_research',
                    'hash-1', '{"symbol":"300750.SZ","depth":"quick"}'::jsonb, '{}', 3, 'succeeded')
            RETURNING id
            """
        ).fetchone()["id"]
        plan_id = conn.execute(
            """
            INSERT INTO research_plan (owner_id, symbol, as_of, spec)
            VALUES (
                'default', '300750.SZ', '2026-12-10T15:00:00+08:00',
                '{"depth":"quick","objective":"旧版升级","questions":["业绩"],"scope":["get_market_snapshot"]}'::jsonb
            )
            RETURNING id
            """
        ).fetchone()["id"]
        conn.execute(
            """
            INSERT INTO research_plan_version (plan_id, version, spec)
            VALUES (%s, 1, '{"depth":"quick","objective":"旧版升级","questions":["业绩"],"scope":["get_market_snapshot"]}'::jsonb)
            """,
            (plan_id,),
        )
        run_id = conn.execute(
            """
            INSERT INTO research_run (
                task_id, plan_id, plan_version, owner_id, symbol, is_initial_start, budget_id, as_of, stop_reason
            )
            VALUES (%s, %s, 1, 'default', '300750.SZ', true, %s, '2026-12-10T15:00:00+08:00', 'sufficient_evidence')
            RETURNING id
            """,
            (task_id, plan_id, task_id),
        ).fetchone()["id"]
        step_id = conn.execute(
            """
            INSERT INTO research_run_step (
                run_id, step_key, phase, question, source_scope,
                input_version, attempt_no, lease_epoch, status, detail
            )
            VALUES (%s, 'sk-1', 'gather', '业绩', 'market', 0, 1, 1, 'succeeded', '{"count":1}'::jsonb)
            RETURNING id
            """,
            (run_id,),
        ).fetchone()["id"]
        conn.execute(
            """
            INSERT INTO research_evidence_snapshot (
                run_id, owner_id, step_id, symbol, published_at, published_precision,
                content, content_sha256
            )
            VALUES (%s, 'default', %s, '300750.SZ', '2026-12-10T15:00:00+08:00', 'timestamp',
                    '{"title":"行情快照","source_url":"https://example.org/m"}'::jsonb, 'ev-sha')
            """,
            (run_id, step_id),
        )
        legacy_content = {
            "summary": "历史升级研报摘要",
            "markdown_report": "## 历史升级研报\n正文内容",
            "evidence_refs": [{"evidence_id": "e1", "title": "行情快照", "source_url": "https://example.org/m"}],
            "stop_reason": "sufficient_evidence",
        }
        report_id = conn.execute(
            """
            INSERT INTO research_report (
                owner_id, task_id, run_id, symbol, as_of, delivery_status, content, content_sha256
            )
            VALUES ('default', %s, %s, '300750.SZ', '2026-12-10T15:00:00+08:00', 'complete', %s::jsonb, 'rep-sha')
            RETURNING id
            """,
            (task_id, run_id, json.dumps(legacy_content, ensure_ascii=False)),
        ).fetchone()["id"]
        conn.execute(
            "UPDATE research_run SET published_report_id = %s WHERE id = %s",
            (report_id, run_id),
        )
        conn.execute(
            """
            INSERT INTO chat_run_lease (
                run_id, owner_id, conversation_id, turn_id, worker_id, status,
                lease_expires_at, execution_deadline_at
            )
            VALUES (copilot_uuidv7(), 'default', 'main', 't-legacy', 'w1', 'completed', now(), now())
            """
        )

    applied = service.database.migrate()
    assert applied == ["012_wave4_schema_slimming.sql"]
    assert service.database.migrate() == []

    with service.database.connect() as conn:
        all_tables = _query_schema_tables(conn)
        core_tables = all_tables - {"copilot_schema_migration"}
        assert len(core_tables) <= 14
        assert core_tables == EXPECTED_CORE_TABLES
        for dropped in ALL_22_DROPPED_TABLES:
            assert dropped not in all_tables

        # Verify data preservation in background_task, research_report, and announcement_chunk.
        migrated_task = conn.execute("SELECT * FROM background_task WHERE id = %s", (task_id,)).fetchone()
        assert migrated_task["symbol"] == "300750.SZ"
        assert migrated_task["depth"] == "quick"
        assert migrated_task["published_report_id"] == report_id
        assert len(migrated_task["steps_json"]) == 1
        assert migrated_task["steps_json"][0]["step_key"] == "sk-1"
        assert len(migrated_task["evidence_json"]) == 1
        assert migrated_task["evidence_json"][0]["content"]["title"] == "行情快照"

        migrated_report = conn.execute("SELECT * FROM research_report WHERE id = %s", (report_id,)).fetchone()
        assert migrated_report["summary"] == "历史升级研报摘要"
        assert "历史升级研报" in migrated_report["markdown_report"]
        assert migrated_report["report_json"]["summary"] == "历史升级研报摘要"
        assert len(migrated_report["evidence_refs_json"]) == 1

        migrated_chunk = conn.execute("SELECT parent_id FROM announcement_chunk WHERE id = %s", (chunk_id,)).fetchone()
        assert migrated_chunk["parent_id"] is None


def test_one_click_research_start_reuse_cancel_retry_publish_and_compare(env_stack, monkeypatch):
    client, service = env_stack
    service.ready()
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)

    # Deprecated endpoints are removed.
    assert client.get(f"{BASE}/research/plans").status_code == 404
    assert client.post(f"{BASE}/research/plans", json={"symbol": "300750.SZ"}).status_code == 404
    fake_tid = str(uuid4())
    assert client.get(f"{BASE}/tasks/{fake_tid}/callbacks").status_code == 404
    assert client.post(f"{BASE}/tasks/{fake_tid}/callbacks/redrive").status_code == 404

    daytime = datetime(2026, 12, 15, 15, 30, tzinfo=SHANGHAI)
    _insert_bars(service, "300750.SZ", latest_day=date(2026, 12, 15), pct_chg="2.10", latest_vol=1200, prior_vol=1000)
    _insert_announcement(service, "300750.SZ", "2026年储能出货快报", "ann-v1", ts=daytime - timedelta(hours=2))

    # 1. One-click start -> 202, reused=False.
    start_resp = client.post(
        f"{BASE}/research/start",
        json={
            "symbol": "300750",
            "objective": "行情与最新公告复盘",
            "questions": ["近期行情与估值走势"],
            "depth": "quick",
            "scope": ["get_market_snapshot", "search_announcements"],
        },
    )
    assert start_resp.status_code == 202, start_resp.text
    first = start_resp.json()
    assert first["symbol"] == "300750.SZ"
    assert first["depth"] == "quick"
    assert first["reused"] is False
    tid1 = first["task_id"]

    # 2. Same-symbol in-flight request reuses the active task.
    reuse_resp = client.post(
        f"{BASE}/research/start",
        json={"symbol": "300750.SZ", "objective": "再查一遍", "depth": "quick", "scope": ["get_market_snapshot"]},
    )
    assert reuse_resp.status_code == 202
    assert reuse_resp.json()["task_id"] == tid1
    assert reuse_resp.json()["reused"] is True

    # 3. Cancel + force_refresh creates a fresh task; failed task can retry cleanly.
    force_resp = client.post(
        f"{BASE}/research/start",
        json={
            "symbol": "300750.SZ",
            "objective": "强制刷新",
            "depth": "quick",
            "scope": ["get_market_snapshot"],
            "force_refresh": True,
        },
    )
    assert force_resp.status_code == 202
    tid_cancel = force_resp.json()["task_id"]
    assert tid_cancel != tid1 and force_resp.json()["reused"] is False

    cancel_resp = client.post(f"{BASE}/research/tasks/{tid_cancel}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"

    # Simulate a failed task to test /retry.
    fail_start = client.post(
        f"{BASE}/research/start",
        json={"symbol": "600519.SH", "objective": "行情复盘", "depth": "quick", "scope": ["get_market_snapshot"]},
    )
    assert fail_start.status_code == 202
    tid_fail = fail_start.json()["task_id"]
    with service.database.connect() as conn:
        conn.execute(
            "UPDATE background_task SET status='failed', error_code='upstream_error' WHERE id=%s",
            (tid_fail,),
        )
    retry_resp = client.post(f"{BASE}/research/tasks/{tid_fail}/retry")
    assert retry_resp.status_code == 202, retry_resp.text
    retry_body = retry_resp.json()
    assert retry_body["task_id"] != tid_fail and retry_body["reused"] is False
    retry_again = client.post(f"{BASE}/research/tasks/{tid_fail}/retry")
    assert retry_again.status_code == 202
    assert retry_again.json()["task_id"] == retry_body["task_id"]
    assert retry_again.json()["reused"] is True
    # Cancel the retried 600519 task so claim() picks tid1 next.
    client.post(f"{BASE}/research/tasks/{retry_body['task_id']}/cancel")

    # 4. Execute tid1 through the real 3-node research graph (gather -> reflect -> report) into single-table research_report.
    with service.database.connect() as conn:
        conn.execute("UPDATE background_task SET conversation_id = 'main' WHERE id = %s", (tid1,))
    claimed = service.tasks.claim()
    assert claimed is not None and str(claimed["id"]) == tid1
    service.research.execute(claimed)

    task_detail = client.get(f"{BASE}/research/tasks/{tid1}")
    assert task_detail.status_code == 200
    tjson = task_detail.json()
    assert tjson["status"] == "succeeded"
    assert tjson["report_id"] is not None
    report_id_1 = tjson["report_id"]

    # Verify direct callback written to chat_entry without any outbox table.
    with service.database.connect() as conn:
        cb = conn.execute(
            "SELECT entry_type, payload_json FROM chat_entry WHERE conversation_id='main' AND turn_id=%s",
            (f"research_callback:{tid1}",),
        ).fetchone()
    assert cb is not None and cb["entry_type"] == "assistant_final"
    assert cb["payload_json"]["kind"] == "research_callback"

    # First report compare -> has_previous=False.
    cmp1 = client.post(f"{BASE}/research/reports/{report_id_1}/compare")
    assert cmp1.status_code == 200
    assert cmp1.json()["has_previous"] is False
    assert cmp1.json()["mode"] == "none"

    # 5. Publish a second report (continue from report_id_1) after new announcement arrives, then compare.
    _insert_announcement(service, "300750.SZ", "2026年四季度新品发布公告", "ann-v2", ts=daytime + timedelta(minutes=5))
    cont_resp = client.post(
        f"{BASE}/research/reports/{report_id_1}/continue",
        json={
            "objective": "核验新增公告变化",
            "questions": ["最新公告披露变化"],
            "depth": "quick",
            "scope": ["search_announcements", "get_market_snapshot"],
        },
    )
    assert cont_resp.status_code == 202, cont_resp.text
    tid2 = cont_resp.json()["task_id"]
    claimed2 = service.tasks.claim()
    assert claimed2 is not None and str(claimed2["id"]) == tid2
    service.research.execute(claimed2)
    report_id_2 = client.get(f"{BASE}/research/tasks/{tid2}").json()["report_id"]
    assert report_id_2 and report_id_2 != report_id_1

    # Deterministic compare (no LLM configured).
    cmp2 = client.post(f"{BASE}/research/reports/{report_id_2}/compare")
    assert cmp2.status_code == 200, cmp2.text
    c2 = cmp2.json()
    assert c2["has_previous"] is True
    assert c2["previous_report_id"] == report_id_1
    assert c2["current_report_id"] == report_id_2
    assert c2["mode"] == "deterministic"
    assert c2["comparison_summary"]
    assert isinstance(c2["conclusion_changes"], list)
    assert isinstance(c2["metric_changes"], list)

    # LLM compare path.
    class StubCompareLLM:
        def complete(self, profile, *, system, user):
            return SimpleNamespace(
                content=json.dumps(
                    {
                        "comparison_summary": "相比上一版，新增四季度新品发布披露信息。",
                        "conclusion_changes": ["新增新品发布催化线索"],
                        "metric_changes": ["新增 1 份巨潮公告来源"],
                    },
                    ensure_ascii=False,
                )
            )

    service.research_llm = StubCompareLLM()
    cmp2_llm = client.post(f"{BASE}/research/reports/{report_id_2}/compare")
    assert cmp2_llm.status_code == 200
    assert cmp2_llm.json()["mode"] == "llm"
    assert "新品发布" in cmp2_llm.json()["comparison_summary"]


def test_in_process_runs_concurrency_cancel_and_restart_recovery(env_stack):
    _, service = env_stack
    service.ready()

    # 1. No ~owner~<hash>: conversation_id rewriting.
    assert conversation_for("default", "main") == "main"
    assert conversation_for("alice", "conv-42") == "conv-42"

    # 2. Same-conversation concurrency mutex via in-process RunRegistry (no chat_run_lease table).
    turn = service.runs.begin_turn_with_lease("default", "main", "查看宁德时代", "300750.SZ", "req-1")
    assert turn.conversation_id == "main"

    with pytest.raises(MarketError) as busy:
        service.runs.begin_turn_with_lease("default", "main", "并发消息", "300750.SZ", "req-2")
    assert busy.value.status == 409 and busy.value.code == "SESSION_BUSY"

    # In-process cancel triggers bound hook immediately and finalizes cleanly.
    hook_called = threading.Event()
    service.runs.local[turn.turn_id].bind(hook_called.set)
    cancelled = service.runs.cancel("default", turn.turn_id)
    assert cancelled["run_id"] == turn.turn_id
    assert hook_called.is_set()
    assert service.runs.finalize_chat_run(turn, ChatEntry("assistant_final", "late reply")) is False

    with service.database.connect() as conn:
        final_entry = conn.execute(
            "SELECT entry_type, payload_json FROM chat_entry WHERE conversation_id='main' AND turn_id=%s ORDER BY seq DESC LIMIT 1",
            (turn.turn_id,),
        ).fetchone()
    assert final_entry["entry_type"] == "turn_failed"
    assert final_entry["payload_json"]["error"] == "RUN_CANCELLED"

    # 3. Simulated process restart recovery: orphan user_message without assistant_final/turn_failed.
    orphan_turn_id = str(service.chat_store.allocate_entry_id())
    service.chat_store.begin_turn("conv-restart", orphan_turn_id, "崩溃前的问题", None, None, owner_id="default")

    fresh_registry = RunRegistry(
        SimpleNamespace(
            chat_store=service.chat_store,
            database=service.database,
            locks=service.locks,
            memory_store=service.memory_store,
        )
    )
    fresh_registry.recover()

    with service.database.connect() as conn:
        recovered = conn.execute(
            "SELECT entry_type, payload_json FROM chat_entry WHERE conversation_id='conv-restart' AND turn_id=%s ORDER BY seq DESC LIMIT 1",
            (orphan_turn_id,),
        ).fetchone()
    assert recovered["entry_type"] == "turn_failed"
    assert recovered["payload_json"]["error"] == "RUN_RECOVERED"


def test_wave4b_p1_fixes_baseline_concurrent_dedup_and_atomic_backfill(env_stack, monkeypatch):
    client, service = env_stack
    service.ready()
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)

    daytime = datetime(2026, 12, 15, 14, 0, tzinfo=SHANGHAI)

    # --- P1-2: Initial observation baseline on first alert scan ---
    # Seed 5 historical announcements + bars BEFORE first scan.
    for idx in range(5):
        _insert_announcement(
            service,
            "300750.SZ",
            f"历史公告-{idx}",
            f"hist-ann-{idx}",
            ts=daytime - timedelta(days=idx + 1),
        )
    _insert_bars(service, "300750.SZ", latest_day=date(2026, 12, 15), pct_chg="4.50", latest_vol=2500, prior_vol=1000)
    service.watchlist.update_watch("300750.SZ", {"alert_enabled": True, "watch_focus": "储能订单"})

    first_scan = service.proactive.check_symbol("300750.SZ", instant=daytime, sync=False)
    assert first_scan["checked"] is True
    assert first_scan.get("baseline_initialized") is True
    assert first_scan["created"] == []
    assert client.get(f"{BASE}/notifications").json()["items"] == []

    # Now insert 1 genuinely NEW announcement -> only this 1 announcement alerts!
    _insert_announcement(
        service,
        "300750.SZ",
        "新增海外储能大单公告",
        "new-ann-1",
        ts=daytime + timedelta(minutes=10),
    )
    second_scan = service.proactive.check_symbol(
        "300750.SZ", instant=daytime + timedelta(minutes=15), sync=False
    )
    assert second_scan["checked"] is True
    assert len(second_scan["created"]) == 1
    nid = second_scan["created"][0]["id"]
    assert "新增海外储能大单公告" in second_scan["created"][0]["title"]

    # --- P1-1: Concurrent clicks on same notification card deduplicate into 1 deep-research task ---
    barrier = threading.Barrier(4, timeout=5)
    results: list[dict] = []
    errors: list[BaseException] = []

    def click():
        try:
            barrier.wait()
            res = service.proactive.trigger_deep_research(nid, owner="default")
            results.append(res)
        except Exception as exc:  # noqa: BLE001  # pragma: no cover - assert empty below
            errors.append(exc)

    threads = [threading.Thread(target=click) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(10)

    assert not errors
    assert len(results) == 4
    task_ids = {r["task_id"] for r in results}
    assert len(task_ids) == 1
    tid = next(iter(task_ids))

    # --- P1-3: Atomic notification_id <-> task_id binding BEFORE dispatch, fast completion always backfills ---
    with service.database.connect() as conn:
        tasks = conn.execute(
            "SELECT id, notification_id FROM background_task WHERE task_type = 'stock_research'"
        ).fetchall()
        notif = conn.execute(
            "SELECT id, report_id, payload_json FROM proactive_notification WHERE id = %s",
            (nid,),
        ).fetchone()
    assert len(tasks) == 1
    assert str(tasks[0]["id"]) == tid
    assert str(tasks[0]["notification_id"]) == nid
    assert notif["payload_json"].get("task_id") == tid
    assert notif["report_id"] is None

    # Execute immediately and confirm atomic report_id backfill on proactive_notification.
    claimed = service.tasks.claim()
    assert claimed is not None and str(claimed["id"]) == tid
    service.research.execute(claimed)

    with service.database.connect() as conn:
        task_after = conn.execute(
            "SELECT status, published_report_id FROM background_task WHERE id = %s",
            (tid,),
        ).fetchone()
        notif_after = conn.execute(
            "SELECT report_id FROM proactive_notification WHERE id = %s",
            (nid,),
        ).fetchone()
    assert task_after["status"] == "succeeded"
    assert task_after["published_report_id"] is not None
    assert notif_after["report_id"] == task_after["published_report_id"]
