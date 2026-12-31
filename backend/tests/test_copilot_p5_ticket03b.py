import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from backend.copilot.api import get_owner_id
from backend.copilot.mcp_server import ToolExecutionContext
from backend.copilot.memory_store import _fingerprint
from backend.copilot.models import MarketError
from test_copilot_p4_wave1 import stack

ROOT = "/api/copilot/memory"
V1 = {"expected_version": 1}
MIGRATION = "007b_memory_amendment_candidates.sql"


def propose(store, base, content):
    return store.write("update", {**V1, "content": content}, memory_id=base["id"],
                       context=ToolExecutionContext("main", "turn", 0, tool_call_id=content))


def url(row):
    return f"{ROOT}/{row['id']}"


@pytest.mark.parametrize("kind", ["core", "profile", "daily"])
def test_pending_and_apply(stack, kind, monkeypatch):
    client, service, *_ = stack
    base = client.post(ROOT, json={"kind": kind, "content": "original"}).json()
    store = service.memory_store
    with service.database.connect() as c:
        frozen = store.snapshot(c, "main", 1, set(), set())
        store.delta(c, "main")
    artifact = "art_" + "a" * 64
    candidate = propose(store, base, artifact)
    assert candidate["id"] != base["id"]
    assert (candidate["base_memory_id"], candidate["base_version"], candidate["version"]) == (base["id"], 1, 1)
    assert candidate["status"] == "candidate" and candidate["source_channel"] == "agent"
    assert store.search()["items"] == [base]
    assert client.get(ROOT).json()["items"] == [candidate, base]
    assert artifact in store.protected_artifact_ids()
    with service.database.connect() as c:
        assert store.snapshot(c, "main", 1, set(), set()) == frozen
        fresh = store.snapshot(c, "main", 2, set(), set())
        assert ("original" in str(fresh)) == (kind != "daily")
        assert artifact not in str(fresh)
        assert not store.delta(c, "main")
    confirm = url(candidate) + "/confirm"
    for body in [{"expected_version": 2}, {**V1, "expected_base_version": 2}]:
        assert client.post(confirm, json=body).status_code == 409
    if kind == "profile":
        preview = client.get(url(candidate) + "/merge-preview").json()
        assert preview["base_profile_id"] == base["id"] and preview["base_version"] == 1
        with monkeypatch.context() as patch:
            patch.setenv("COPILOT_MEMORY_PROFILE_MAX_TOKENS", "1")
            assert client.post(confirm, json=V1).status_code == 400
    result = client.post(confirm, json={**V1, "final_content": "accepted"}).json()
    assert (result["id"], result["version"], result["content"]) == (base["id"], 2, "accepted")
    assert client.get(ROOT).json()["items"] == [result]
    assert client.post(confirm, json={"expected_version": 2}).status_code == 409
    assert artifact not in store.protected_artifact_ids()
    with service.database.connect() as c:
        delta = store.delta(c, "main")
        assert "accepted" in delta and candidate["id"] not in delta
        assert store._get(c, "default", candidate["id"])["status"] == "applied"
        assert [r["action"] for r in c.execute("SELECT action FROM memory_revision ORDER BY created_at,id")] == [
            "create", "create", "confirm", "apply"]


def test_race_and_user_edit(stack):
    client, service, *_ = stack
    store = service.ready().memory_store
    base = store.write("create", {"kind": "core", "content": "original"})
    proposals = [propose(store, base, value) for value in ("first", "second")]
    barrier = Barrier(2)

    def confirm(item):
        barrier.wait(timeout=5)
        return client.post(url(item) + "/confirm", json=V1)

    with ThreadPoolExecutor(2) as pool:
        responses = sorted(pool.map(confirm, proposals), key=lambda r: r.status_code)
    assert [r.status_code for r in responses] == [200, 409]
    assert "VERSION_CONFLICT" in responses[1].text
    assert store.search()["items"] == [responses[0].json()]
    other = store.write("create", {"kind": "daily", "content": "before"})
    stale = propose(store, other, "after")
    assert client.patch(url(other), json={**V1, "content": "manual"}).status_code == 200
    assert "VERSION_CONFLICT" in client.post(url(stale) + "/confirm", json=V1).text


def test_reject_and_forget(stack):
    client, service, *_ = stack
    store = service.ready().memory_store
    base = store.write("create", {"kind": "core", "content": "original"})
    artifact = "art_" + "b" * 64
    candidate = propose(store, base, artifact)
    for target, value, code in [(base, "ORIGINAL", "MEMORY_DUPLICATE"),
                                (candidate, "nested", "INVALID_MEMORY_STATE")]:
        with pytest.raises(MarketError) as exc:
            propose(store, target, value)
        assert exc.value.code == code
    reject = url(candidate) + "/reject"
    assert client.post(reject, json={"expected_version": 2}).status_code == 409
    assert client.post(reject, json={}).status_code == 400
    headers = {"Idempotency-Key": "reject-once"}
    result = client.post(reject, json=V1, headers=headers).json()
    assert result["status"] == "rejected" and result["version"] == 2
    assert client.post(reject, json=V1, headers=headers).json() == result
    assert client.get(ROOT).json()["items"] == [base]
    assert artifact not in store.protected_artifact_ids()
    with service.database.connect() as c:
        assert not store.revoked(c)[0]
        assert candidate["id"] not in store.delta(c, "main")
    pending = [propose(store, base, value) for value in ("new one", "new two")]
    assert client.post(url(base) + "/forget", json=V1).status_code == 200
    assert "INVALID_MEMORY_STATE" in client.post(url(base) + "/reject", json={"expected_version": 2}).text
    for item in pending:
        for op in ("confirm", "reject"):
            assert client.post(url(item) + "/" + op, json=V1).status_code == 409
    assert not client.get(ROOT).json()["items"]
    with service.database.connect() as c:
        assert c.execute("""SELECT count(*) AS n FROM memory_revision WHERE action='reject'
            AND reason='Base memory forgotten' AND new_status='rejected'""").fetchone()["n"] == 2
    another = store.write("create", {"kind": "core", "content": "another"})
    with pytest.raises(MarketError) as exc:
        propose(store, another, "original")
    assert exc.value.code == "MEMORY_REVOKED"


def test_owner(stack):
    client, service, *_ = stack
    base = client.post(ROOT, json={"kind": "profile", "content": "original"}).json()
    item = propose(service.memory_store, base, "proposal")
    client.app.dependency_overrides[get_owner_id] = lambda: "other"
    assert client.get(ROOT).json()["items"] == []
    own = client.post(ROOT, json={"kind": "profile", "content": "own"}).json()
    assert service.memory_store.search("other")["items"] == [own]
    for response in [client.get(url(item) + "/merge-preview"),
                     client.patch(url(base), json={**V1, "content": "edit"}),
                     client.post(url(base) + "/forget", json=V1),
                     client.post(url(item) + "/confirm", json=V1),
                     client.post(url(item) + "/reject", json=V1)]:
        assert response.status_code == 404 and "MEMORY_NOT_FOUND" in response.text


def test_standalone_profile_replacement(stack):
    client, service, *_ = stack
    base, candidate = [client.post(ROOT, json={"kind": "profile", "content": value}).json()
                       for value in ("original", "addition")]
    assert candidate["base_memory_id"] is None
    preview = client.get(url(candidate) + "/merge-preview").json()
    assert preview["content"] == "original\n\naddition"
    body = {**V1, "expected_base_version": 1, "final_content": preview["content"]}
    result = client.post(url(candidate) + "/confirm", json=body).json()
    assert result["id"] == candidate["id"] and result["status"] == "confirmed"
    assert client.get(ROOT).json()["items"] == [result]
    with service.database.connect() as c:
        assert service.memory_store._get(c, "default", base["id"])["status"] == "applied"


def test_blank(stack):
    db = stack[1].database
    assert db.migrate()[-6:] == ["007_goals_and_tasks.sql", MIGRATION, "008_research_reports.sql", "009_research_sources.sql", "010_proactive_notifications.sql", "011_wave2_storage_slimming.sql"]
    assert db.migrate() == []


def test_upgrade_and_cli(stack):
    db = stack[1].database
    with db.connect() as c:
        schema = c.execute("SELECT current_schema() AS name").fetchone()["name"]
        assert schema.startswith("copilot_test_")
        c.execute("CREATE TABLE copilot_schema_migration(version text PRIMARY KEY)")
        for path in sorted(Path("backend/copilot/migrations").glob("00[1-7]_*.sql")):
            c.execute(path.read_text(encoding="utf-8"))
            c.execute("INSERT INTO copilot_schema_migration VALUES (%s)", (path.name,))
        mid = c.execute("""INSERT INTO memory_document(kind,status,content,content_hash,source_channel,version)
            VALUES ('core','candidate','proposal',%s,'user',2) RETURNING id""",
                        (_fingerprint("proposal"),)).fetchone()["id"]
        c.execute("""INSERT INTO memory_revision(memory_id,version,action,actor,prev_status,new_status,
                   prev_content,new_content) VALUES
                   (%s,1,'create','user',NULL,'confirmed',NULL,'original'),
                   (%s,2,'update','agent','confirmed','candidate','original','proposal')""", (mid, mid))
        notices = []
        c.add_notice_handler(lambda diag: notices.append(diag.message_primary))
    assert db.migrate() == [MIGRATION, "008_research_reports.sql", "009_research_sources.sql", "010_proactive_notifications.sql", "011_wave2_storage_slimming.sql"]
    assert any("1" in n and "memory_recovery" in n for n in notices)

    def run(mode):
        result = subprocess.run([sys.executable, "-m", "backend.copilot.memory_recovery", mode],
                                env={**os.environ, "DATABASE_URL": db.url}, capture_output=True,
                                text=True, check=True)
        print(schema, mode, result.returncode, result.stdout.strip())
        return json.loads(result.stdout)

    report, = run("--dry-run")
    assert report["id"] == str(mid) and report["confirmed_version"] == 1
    assert report["proposal"] == "proposal" and report["confirmed_content"] == "original"
    with db.connect() as c:
        assert c.execute("SELECT version,status,content FROM memory_document").fetchall() == [
            {"version": 2, "status": "candidate", "content": "proposal"}]
        assert c.execute("SELECT count(*) AS n FROM memory_revision").fetchone()["n"] == 2
    assert len(run("--apply")) == 1
    assert run("--apply") == run("--dry-run") == []
    with db.connect() as c:
        base, proposal = c.execute("SELECT * FROM memory_document ORDER BY version DESC").fetchall()
        assert (base["id"], base["status"], base["content"], base["version"]) == (mid, "confirmed", "original", 3)
        assert (proposal["base_memory_id"], proposal["base_version"], proposal["content"],
                proposal["status"]) == (mid, 3, "proposal", "candidate")
        assert [r["action"] for r in c.execute("SELECT action FROM memory_revision ORDER BY created_at,id")] == [
            "create", "update", "confirm", "create"]
