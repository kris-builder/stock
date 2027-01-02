import time
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
import test_copilot_p4_wave1 as wave1

from backend.copilot.api import get_owner_id

stack = wave1.stack
P = "/api/copilot"
TASK = {"task_type": "eod_brief", "payload": {"trade_date": "2026-12-15"}}


def test_task_dispatch_and_owner_boundary(stack):
    c, *_ = stack
    h = {"Idempotency-Key": "example"}
    t = c.post(P + "/tasks", json=TASK, headers=h)
    assert t.status_code == 202
    assert c.post(P + "/tasks", json=TASK, headers=h).json()["id"] == t.json()["id"]
    assert c.post(P + "/tasks", json={**TASK, "payload": {"trade_date": None}}, headers=h).status_code == 409
    path = P + "/tasks/" + t.json()["id"]
    c.app.dependency_overrides[get_owner_id] = lambda: "other"
    for u in [path, path + "/callbacks", path + "/artifact"]:
        assert c.get(u).status_code == 404
    assert c.post(path + "/cancel").status_code == 404
    c.app.dependency_overrides.clear()
    assert c.post(path + "/cancel").status_code == 200
    assert len(c.get(path + "/callbacks").json()["items"]) == 1


def test_upgrade_and_conflict(stack):
    from pathlib import Path

    import psycopg

    _, s, *_ = stack
    with s.database.connect() as db:
        db.execute("CREATE TABLE copilot_schema_migration(version text PRIMARY KEY)")
        for f in sorted(Path("backend/copilot/migrations").glob("00[1-6]*sql")):
            db.execute(f.read_text(encoding="utf8"))
            db.execute("INSERT INTO copilot_schema_migration VALUES(%s)", (f.name,))
        db.execute(
            "INSERT INTO epoch_memory_snapshot(conversation_id,epoch_seq,owner_id,snapshot_json) VALUES('shared',0,'a','{}')"
        )
        with pytest.raises(psycopg.errors.RaiseException, match="shared/dup"), db.transaction():
            db.execute("""INSERT INTO chat_entry(conversation_id,turn_id,seq,entry_type,role)
                VALUES('shared','dup',1,'assistant_final','assistant'),('shared','dup',2,'turn_failed','system_event')""")
            db.execute(Path("backend/copilot/migrations/007_goals_and_tasks.sql").read_text())
    assert s.database.migrate() == [
        "007_goals_and_tasks.sql",
        "007b_memory_amendment_candidates.sql",
        "008_research_reports.sql",
        "009_research_sources.sql",
        "010_proactive_notifications.sql",
        "011_wave2_storage_slimming.sql",
        "012_wave4_schema_slimming.sql",
    ]
    with s.database.connect() as db:
        for retired in ("epoch_memory_snapshot", "copilot_goal", "proactive_event_log"):
            assert (
                db.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename = %s",
                    (retired,),
                ).fetchone()
                is None
            )


def test_timeout_fence_and_retries(stack, monkeypatch):
    _, s, *_ = stack
    s.ready()
    monkeypatch.setenv("COPILOT_TASK_DEFAULT_MAX_RETRIES", "1")
    s.tasks.dispatch("a", **TASK)
    job = s.tasks.claim()
    assert s.tasks.advance(job)
    with s.database.connect() as db:
        db.execute("UPDATE background_task SET execution_deadline_at=now()-interval '1 minute'")
    assert not s.tasks.advance(job)
    assert not s.tasks.advance(job, result=({}, {}))
    s.tasks.recover()
    with s.database.connect() as db:
        db.execute("UPDATE background_task SET next_retry_at=now()")
    new = s.tasks.claim()
    assert new["payload_json"] == job["payload_json"]
    assert not s.tasks.advance(job, result=({}, {}))
    s.tasks.advance(new, error="network")
    assert s.tasks.read("a", job["id"])["status"] == "failed"
    assert len(s.tasks.read("a", job["id"], "callbacks")["items"]) == 1


def test_outbox_and_artifact(stack, monkeypatch, tmp_path):
    import os

    c, s, *_ = stack
    s.ready()
    s.artifact_store.root = tmp_path / "art"
    monkeypatch.setenv("COPILOT_TASK_CALLBACK_MAX_ATTEMPTS", "1")
    t = s.tasks.dispatch("default", **TASK)
    s.tasks.execute(s.tasks.claim())
    url = P + "/tasks/" + str(t["id"])
    assert c.get(url + "/artifact").json()["trade_date"] == "2026-12-15"
    assert c.post(url + "/cancel").json()["status"] == "succeeded"
    art = next(iter(s.tasks.protected_artifact_ids()))
    os.utime(s.artifact_store._path(art), (1, 1))
    assert s.artifact_store.cleanup_expired() == 0
    with s.database.connect() as db:
        row = db.execute("SELECT * FROM task_callback_outbox").fetchone()
        s.tasks.consume(db, row)
        db.execute(
            "UPDATE task_callback_outbox SET delivery_status='delivering',attempts=1,lease_expires_at=now()"
        )
    s.tasks.deliver()
    assert c.get(url + "/callbacks").json()["items"][0]["delivery_status"] == "dead"
    assert c.post(url + "/callbacks/redrive").status_code == 202
    s.tasks.deliver()
    with s.database.connect() as db:
        assert (
            db.execute("SELECT count(*) n FROM task_event WHERE event_type='callback_processed'").fetchone()[
                "n"
            ]
            == 1
        )
        db.execute("UPDATE background_task SET finished_at=now()-interval '31 days'")
    assert s.artifact_store.cleanup_expired() == 1
    assert c.get(url + "/artifact").status_code == 404


def test_atomic_rollback_and_recovery(stack, monkeypatch):
    from backend.copilot.models import MarketError

    _, s, *_ = stack
    s.ready()
    assert s.runs.locks is s.locks and s.locks is not s.cache
    with monkeypatch.context() as m:

        def crash(*args):
            raise RuntimeError("crash")

        m.setattr(s.chat_store, "_insert", crash)
        with pytest.raises(RuntimeError):
            s.agent.stream_chat("broken")
    with s.database.connect() as db:
        for table in ("chat_run_lease", "chat_entry"):
            assert db.execute(f"SELECT count(*) n FROM {table}").fetchone()["n"] == 0
    stream = s.agent.stream_chat("ok", request_id="once")
    with pytest.raises(MarketError, match="busy"):
        s.agent.stream_chat("busy")
    with pytest.raises(MarketError, match="already"):
        s.agent.stream_chat("dup", request_id="once")
    s.runs.recover()
    with s.database.connect() as db:
        assert (
            db.execute(
                "UPDATE chat_run_lease SET lease_expires_at=now()-interval '1 minute' WHERE status='running'"
            ).rowcount
            == 1
        )
    s.runs.recover()
    s.runs.recover()
    stream.close()
    with s.database.connect() as db:
        assert (
            db.execute("SELECT count(*) n FROM chat_entry WHERE entry_type='turn_failed'").fetchone()["n"]
            == 1
        )
    s.agent.stream_chat("again").close()


@pytest.mark.parametrize("midstream", [False, True])
def test_remote_cancel(stack, midstream):
    import json
    import threading

    import httpx

    from backend.copilot.runs import RunRegistry

    client, s, *_ = stack
    s.ready()
    other = RunRegistry(s)
    started = threading.Event()
    released = threading.Event()
    stamps = {}

    class Stalled:
        def __iter__(self):
            if midstream:
                yield {"type": "delta", "delta": "partial"}
            started.set()
            assert released.wait(5)
            yield {"type": "delta", "delta": "late"}

        def close(self):
            stamps["close"] = time.perf_counter()
            released.set()

    class Model:
        def chat_stream(self, messages, tools):
            if "healthy" in messages[-1]["content"]:
                assert not shared.is_closed
                return iter([{"type": "done", "content": "ok", "finish_reason": "stop"}])
            return Stalled()

    with httpx.Client() as shared, ThreadPoolExecutor(1) as pool:
        s.agent.chat_llm = Model()
        stream = s.agent.stream_chat("stall", conversation_id="stall")
        run = json.loads(next(stream).split("data:")[1])["run_id"]
        assert UUID(run).hex[12] == "7"
        job = pool.submit(list, stream)
        assert started.wait(5)
        assert "event: done" in "".join(s.agent.stream_chat("healthy", conversation_id="healthy"))
        client.app.dependency_overrides[get_owner_id] = lambda: "foreign"
        assert client.post(P + "/chat/cancel/" + run).status_code == 404
        client.app.dependency_overrides.clear()
        start = time.perf_counter()
        assert other.cancel("default", run)["status"] == "running"
        accepted = time.perf_counter()
        frames = "".join(job.result(timeout=5))
        stopped = time.perf_counter()
        assert "late" not in frames and "event: card" not in frames
        assert released.is_set() and not shared.is_closed
        assert client.post(P + "/chat/cancel/" + run).status_code == 200
        print(
            "cancel_ms",
            midstream,
            "accepted/stop/released",
            *[round(1000 * (ts - start), 2) for ts in (accepted, stopped, stamps["close"])],
        )
        with s.database.connect() as db:
            rows = db.execute(
                "SELECT payload_json FROM chat_entry WHERE turn_id=%s AND entry_type='turn_failed'", (run,)
            ).fetchall()
            assert len(rows) == 1 and rows[0]["payload_json"]["error"] == "RUN_CANCELLED"
            if midstream:
                assert rows[0]["payload_json"]["partial_text"] == "partial"
                assert "event: token" in frames and "partial" in frames


def test_dreaming_and_rotation_with_watchlist(stack, monkeypatch):
    _, s, *_ = stack
    s.ready()
    store = s.chat_store
    s.memory_store.dreaming_llm = lambda data: {"handoff_draft": "notes", "profile_core_ops": [], "episodes": []}
    s.watchlist.update_watch("600519.SH", {"watch_focus": "日报复盘关注茅台批价", "alert_enabled": True})
    store.begin_turn("legacy", "lost", "start", None, None)
    for i in range(3):
        store.begin_turn("legacy", str(i), "question", None, None)
        store.append("legacy", str(i), "assistant_final", "response")
    with s.database.connect() as db:
        db.execute("UPDATE chat_entry SET created_at=now()-interval '2 minutes'")
    s.runs.recover()
    s.runs.recover()
    result = s.memory_store.dreaming("legacy", force=True)
    assert result["status"] == "ok"
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
    t = store.begin_turn("legacy", "new", "next", None, None)
    assert t.epoch_rotated and "日报复盘关注茅台批价" in t.messages[1]["content"]


def test_stuck_slot_background_independent(stack):
    import threading

    _, s, *_ = stack
    s.ready()
    entered, release = threading.Event(), threading.Event()

    def stuck(t):
        entered.set()
        release.wait(8)
        s.tasks.advance(t, result=({}, {}))

    s.tasks.slots = threading.BoundedSemaphore(1)
    s.tasks.handlers["eod_brief"] = stuck
    t = s.tasks.dispatch("default", **TASK)
    assert s.tasks.launch() and entered.wait(3)
    try:
        s.agent.stream_chat("closed").close()
        assert s.tasks.read("default", t["id"])["status"] == "running"
        s.tasks.dispatch("default", **TASK)
        with s.database.connect() as db:
            db.execute(
                "UPDATE background_task SET execution_deadline_at=now()-interval '1 minute' WHERE status='running'"
            )
        s.tasks.recover()
        assert not s.tasks.launch()
        assert s.tasks.read("default", t["id"])["status"] == "pending"
    finally:
        release.set()


@pytest.mark.parametrize("midstream", [False, True])
def test_sdk_blocked_socket(stack, monkeypatch, midstream):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from backend.copilot.agent import _DeepSeekChatClient

    started = threading.Event()
    closed = threading.Event()
    stamps = {}

    class Server(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            if midstream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(
                    b'data: {"id":"x","model":"test","created":0,"object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"token"}}]}\n\n'
                )
                self.wfile.flush()
            self.connection.settimeout(6)
            started.set()
            try:
                if self.connection.recv(1):
                    return
            except ConnectionResetError:
                pass
            stamps["released"] = time.perf_counter()
            closed.set()

    client, s, *_ = stack
    s.ready()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("RESEARCH_DEEPSEEK_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("RESEARCH_DEEPSEEK_API_KEY", "fixture")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    s.agent.chat_llm = _DeepSeekChatClient()
    try:
        with ThreadPoolExecutor(1) as pool:
            stream = s.agent.stream_chat("hello", conversation_id="sdk")
            run = json.loads(next(stream).split("data:")[1])["run_id"]
            job = pool.submit(list, stream)
            assert started.wait(5)
            time.sleep(0.1)
            start = time.perf_counter()
            response = client.post(P + "/chat/cancel/" + run)
            accepted = time.perf_counter()
            assert response.status_code == 202 and response.json()["status"] == "running"
            assert closed.wait(4)
            frames = "".join(job.result(timeout=4))
            stopped = time.perf_counter()
            assert "event: card" not in frames and "RUN_CANCELLED" in frames
            print(
                "sdk_cancel_ms",
                midstream,
                "accepted/stop/released",
                *[round(1000 * (t - start), 2) for t in (accepted, stopped, stamps["released"])],
            )
    finally:
        server.shutdown()
        server.server_close()


def test_concurrent_terminal_and_late_tool_fencing(stack):
    import threading

    from backend.copilot.mcp_server import ToolExecutionContext
    from backend.copilot.models import MarketError

    _, s, *_ = stack
    s.ready()
    t = s.tasks.dispatch("default", **TASK)
    token = s.tasks.claim()
    barrier = threading.Barrier(2)

    def complete():
        barrier.wait()
        return s.tasks.advance(token, result=({"artifact_id": "fixture"}, {}))

    def cancel():
        barrier.wait()
        return s.tasks.read("default", t["id"], "cancel")

    with ThreadPoolExecutor(2) as pool:
        success, request = pool.submit(complete), pool.submit(cancel)
        assert success.result() == (request.result()["status"] == "succeeded")
    assert not s.tasks.advance(token, error="late")
    assert s.tasks.deliver()
    assert not s.tasks.deliver()
    stream = s.agent.stream_chat("close", conversation_id="late")
    run = next(iter(s.runs.local))
    stream.close()
    ctx = ToolExecutionContext("late", run, 0, "default", "tool")
    with pytest.raises(MarketError):
        s.toolbox.execute(
            "update_watchlist_alert",
            {"symbol": "600519.SH", "alert_enabled": True},
            context=ctx,
        )
    with pytest.raises(MarketError):
        s.memory_store.write("create", {"kind": "episode", "content": "late"}, context=ctx)
    with pytest.raises(MarketError):
        s.chat_store.append("late", run, "tool_result", "late")
    with s.database.connect() as db:
        assert (
            db.execute(
                "SELECT count(*) n FROM task_event WHERE event_type IN ('cancelled','succeeded')"
            ).fetchone()["n"]
            == 1
        )
        assert db.execute("SELECT count(*) n FROM task_callback_receipt").fetchone()["n"] == 1


def test_failed_network_retry_and_user_boundary(stack, monkeypatch):
    c, s, *_ = stack
    s.ready()
    assert c.post(P + "/tasks", json={**TASK, "owner_id": "x"}).status_code == 400
    assert c.post(P + "/tasks", json={**TASK, "payload": {"junk": True}}).status_code == 400
    assert c.post(P + "/tasks", json={**TASK, "task_type": "unknown"}).status_code == 400
    t = s.tasks.dispatch("default", **TASK)

    def offline(*args):
        raise ConnectionError("offline")

    with monkeypatch.context() as m:
        m.setattr(s.brief, "get_brief", offline)
        s.tasks.execute(s.tasks.claim())
    assert s.tasks.read("default", t["id"])["retry_count"] == 1
    with s.database.connect() as db:
        db.execute("UPDATE background_task SET next_retry_at=now()")
    s.tasks.execute(s.tasks.claim())
    assert s.tasks.read("default", t["id"])["status"] == "succeeded"


def test_recovery_on_service_start_and_before_new_turn(stack):
    from backend.copilot.runs import RunRegistry

    _, s, *_ = stack
    s.ready()
    first = s.agent.stream_chat("orphan", conversation_id="restart")
    run = next(iter(s.runs.local))
    with s.database.connect() as db:
        db.execute("UPDATE chat_run_lease SET execution_deadline_at=now()-interval '1 minute'")
    remote = RunRegistry(s)
    remote.recover()
    deadline = time.monotonic() + 4
    while run in s.runs.local and time.monotonic() < deadline:
        time.sleep(0.05)
    assert run not in s.runs.local
    first.close()
    stale = s.agent.stream_chat("orphan", conversation_id="restart")
    with s.database.connect() as db:
        db.execute(
            "UPDATE chat_run_lease SET lease_expires_at=now()-interval '1 minute' WHERE status='running'"
        )
    s.agent.stream_chat("next", conversation_id="restart").close()
    stale.close()
    with s.database.connect() as db:
        assert (
            db.execute("SELECT count(*) n FROM chat_run_lease WHERE status='recovered'").fetchone()["n"] == 2
        )
