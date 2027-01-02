"""Phase 6A-3 PostgreSQL integration tests."""
# ruff: noqa: F811
from datetime import datetime
from pathlib import Path

from test_copilot_p4_wave1 import stack  # noqa: F401
from test_copilot_wave4a_memory import ROOT, FakeEmbeddings, close_turn

from backend.copilot.mcp_server import ToolExecutionContext


def test_upgrade_preserves_creation_time_and_tables(stack):
    db = stack[1].database
    tables = "SELECT tablename FROM pg_tables WHERE schemaname=current_schema() ORDER BY tablename"
    with db.connect() as conn:
        conn.execute("CREATE TABLE copilot_schema_migration(version text PRIMARY KEY)")
        for path in sorted(Path("backend/copilot/migrations").glob("*.sql")):
            if path.name.startswith("013_"):
                break
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO copilot_schema_migration VALUES (%s)", (path.name,))
        before = conn.execute(tables).fetchall()
        conn.execute("""
            INSERT INTO memory_document(kind,status,content,content_hash,source_channel,created_at)
            VALUES ('profile','confirmed','看好红利','legacy','user','2026-01-01 00:00+08')
        """)
    assert db.migrate() == ["013_phase6a_memory_bitemporal.sql"]
    with db.connect() as conn:
        assert conn.execute(tables).fetchall() == before
        row = conn.execute("SELECT created_at, valid_at, invalid_at FROM memory_document").fetchone()
        assert row["created_at"] == row["valid_at"] and row["invalid_at"] is None
        conn.execute("UPDATE memory_document SET invalid_at=clock_timestamp()")
        conn.execute("""
            INSERT INTO memory_document(kind,status,content,content_hash,source_channel)
            VALUES ('profile','confirmed','转向成长','current','user')
        """)
        assert conn.execute("SELECT count(*) AS n FROM memory_document WHERE invalid_at IS NULL").fetchone()["n"] == 1


def test_timeline_tool_context_dreaming_and_undo(stack):
    client, service, *_ = stack
    first = client.post(ROOT, json={"kind": "profile", "content": "观点：看好红利"}).json()
    with service.database.connect() as conn:
        conn.execute("UPDATE memory_document SET valid_at='2026-01-01 00:00+08'")
    current = client.post(ROOT, json={"kind": "profile", "content": "观点：转向成长"}).json()
    assert current["version"] == 2 and current["id"] == first["id"]
    with service.database.connect() as conn:
        conn.execute("""
            UPDATE memory_document SET
              valid_at=CASE WHEN invalid_at IS NULL THEN '2026-03-01 00:00+08' ELSE valid_at END,
              invalid_at=CASE WHEN invalid_at IS NOT NULL THEN '2026-03-01 00:00+08'::timestamptz END
        """)
        context = service.memory_store.active_memory_context(conn)
        assert context["profile"]["content"] == "观点：转向成长"

    def search(**args):
        return service.toolbox.execute(
            "memory_search", args, context=ToolExecutionContext("timeline", "t1", 0)
        ).data["items"]

    assert "红利" not in str(search(query="观点"))
    assert [m["content"] for m in search()] == ["观点：转向成长"]
    history = search(query="观点", include_historical=True)
    assert history == client.get(ROOT, params={"include_historical": True}).json()["items"]
    old, new = history
    assert [old["content"], new["content"]] == ["观点：看好红利", "观点：转向成长"]
    assert datetime.fromisoformat(old["valid_at"]) == datetime.fromisoformat("2026-01-01T00:00+08:00")
    assert old["invalid_at"] == new["valid_at"] and new["invalid_at"] is None
    assert datetime.fromisoformat(new["valid_at"]) == datetime.fromisoformat("2026-03-01T00:00+08:00")
    assert client.delete(f"{ROOT}/{old['id']}").status_code == 404
    observed = []
    close_turn(service, "timeline", "t1", "回顾观点")
    service.memory_store.dreaming_llm = lambda data: observed.append(data) or {"handoff_draft": "ok"}
    assert service.memory_store.dreaming("timeline", force=True)["status"] == "ok"
    assert [m["content"] for m in observed[0]["existing_memories"]] == ["观点：转向成长"]
    restored = service.memory_store.undo(new["id"])
    assert restored["version"] == 3 and restored["content"] == first["content"]
    assert len(search()) == 1
    assert search(include_historical=True)[1]["invalid_at"] == restored["valid_at"]
    assert client.delete(f"{ROOT}/{new['id']}").status_code == 200
    assert search() == []
    assert client.post(f"{ROOT}/{new['id']}/undo").status_code == 404
    assert len(search(include_historical=True)) == 3
    assert client.post(ROOT, json={"kind": "profile", "content": first["content"]}).status_code == 201
    assert len(search()) == 1


def test_episode_vectors_and_deleted_duplicates(stack):
    _, service, *_ = stack
    service.ready()
    memory = service.memory_store
    memory.embeddings = FakeEmbeddings()
    payload = {"kind": "episode", "content": "宁德时代 300750.SZ 电池产能"}
    episode = memory.write("create", payload)
    assert episode["valid_at"] and episode["invalid_at"] is None
    updated = memory.write("update", {"content": "茅台现金流"}, memory_id=episode["id"])
    assert [m["content"] for m in memory.search(query="电池")["items"]] == ["茅台现金流"]
    memory.write("forget", {}, memory_id=updated["id"])
    assert memory.search(query="电池")["items"] == []
    assert memory.write("create", payload)["id"] != episode["id"]
    history = memory.search(include_historical=True)["items"]
    assert len(history) == 3 and history[0]["invalid_at"] == updated["valid_at"]
