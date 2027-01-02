"""Updated Ticket 03b tests aligned with Wave 4A direct updates, undo, owner isolation, and 012 migration."""
# ruff: noqa: F811
import pytest
from test_copilot_p4_wave1 import stack  # noqa: F401

from backend.copilot.api import get_owner_id
from backend.copilot.mcp_server import ToolExecutionContext

ROOT = "/api/copilot/memory"
V1 = {"expected_version": 1}


def url(row):
    return f"{ROOT}/{row['id']}"


@pytest.mark.parametrize("kind", ["core", "profile", "episode"])
def test_direct_agent_update_and_undo(stack, kind, monkeypatch):
    client, service, *_ = stack
    base = client.post(ROOT, json={"kind": kind, "content": "original"}).json()
    store = service.memory_store
    artifact = "art_" + "a" * 64
    updated = store.write(
        "update",
        {**V1, "content": artifact},
        memory_id=base["id"],
        context=ToolExecutionContext("main", "turn", 0, tool_call_id=f"update-{kind}"),
    )
    assert updated["id"] == base["id"]
    assert updated["version"] == 2
    assert updated["status"] == "confirmed"
    assert updated["prev_content"] == "original"
    assert artifact in store.protected_artifact_ids()

    with service.database.connect() as conn:
        ctx = store.active_memory_context(conn)
        assert (artifact in str(ctx)) == (kind != "episode")

    if kind == "profile":
        with monkeypatch.context() as patch:
            patch.setenv("COPILOT_MEMORY_PROFILE_MAX_TOKENS", "1")
            assert client.patch(url(base), json={"content": "too long profile text"}).status_code == 400

    restored = client.post(url(base) + "/undo").json()
    assert restored["content"] == "original"
    assert restored["version"] == 3
    assert artifact not in store.protected_artifact_ids()


def test_owner_isolation(stack):
    client, service, *_ = stack
    base = client.post(ROOT, json={"kind": "profile", "content": "original"}).json()
    client.app.dependency_overrides[get_owner_id] = lambda: "other"
    assert client.get(ROOT).json()["items"] == []
    own = client.post(ROOT, json={"kind": "profile", "content": "own"}).json()
    assert service.memory_store.search("other")["items"] == [{k: v for k, v in own.items() if k != "prev_content"}]
    for response in [
        client.patch(url(base), json={**V1, "content": "edit"}),
        client.delete(url(base)),
        client.post(url(base) + "/forget", json=V1),
        client.post(url(base) + "/undo"),
    ]:
        assert response.status_code == 404 and "MEMORY_NOT_FOUND" in response.text


def test_blank_migration_includes_012(stack):
    db = stack[1].database
    applied = db.migrate()
    assert applied[-7:] == [
        "007b_memory_amendment_candidates.sql",
        "008_research_reports.sql",
        "009_research_sources.sql",
        "010_proactive_notifications.sql",
        "011_wave2_storage_slimming.sql",
        "012_wave4_schema_slimming.sql",
        "013_phase6a_memory_bitemporal.sql",
    ]
    assert db.migrate() == []
