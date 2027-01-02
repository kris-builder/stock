"""Updated Ticket 03 tests aligned with Wave 4A memo 2+1 & Dreaming v2."""
# ruff: noqa: F811
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from uuid import uuid4

import pytest
from test_copilot_p4_wave1 import stack  # noqa: F401

from backend.copilot.mcp_server import ToolExecutionContext
from backend.copilot.memory_store import _cursor_key
from backend.copilot.models import MarketError


def close_turn(service, conversation, turn, message, reply="Acknowledged"):
    chat = service.chat_store
    result = chat.begin_turn(conversation, turn, message, None, None)
    chat.append(conversation, turn, "assistant_final", reply)
    return result


def cursor(service, conversation):
    with service.database.connect() as conn:
        row = conn.execute(
            "SELECT value_json FROM kv_cache WHERE key=%s",
            (_cursor_key(conversation),),
        ).fetchone()
    return row["value_json"] if row else {}


def test_memory_write_receipt_versions_undo_and_delete(stack):
    client, _, _, _ = stack
    url = "/api/copilot/memory"
    payload = {"kind": "core", "content": "Track long-term semiconductor research"}
    first = client.post(url, json=payload, headers={"Idempotency-Key": "create"})
    assert first.status_code == 201
    memory = first.json()
    assert memory["status"] == "confirmed"
    assert client.post(url, json=payload, headers={"Idempotency-Key": "create"}).json() == memory
    assert client.post(
        url, json={**payload, "content": "different"}, headers={"Idempotency-Key": "create"}
    ).status_code == 409

    item = f"{url}/{memory['id']}"
    assert client.patch(item, json={"content": "revised", "expected_version": 99}).status_code == 409
    patched = client.patch(item, json={"content": "revised", "expected_version": 1}).json()
    assert patched["version"] == 2
    assert patched["prev_content"] == payload["content"]

    undone = client.post(f"{item}/undo").json()
    assert undone["content"] == payload["content"]
    assert undone["version"] == 3

    deleted = client.post(f"{item}/forget", json={"expected_version": 3}).json()
    assert deleted["status"] == "deleted"
    assert client.get(url).json()["items"] == []


def test_memory_context_injection_and_prefix_stability(stack):
    client, service, _, _ = stack
    store = service.ready().chat_store
    assert client.post("/api/copilot/memory", json={"kind": "core", "content": "Prefer tables"}).status_code == 201
    first = store.begin_turn("memory-chat", "t1", "hello", None, None)
    assert "Prefer tables" in first.messages[1]["content"]
    store.append("memory-chat", "t1", "assistant_final", "hello back")
    second = store.begin_turn("memory-chat", "t2", "next", None, None)
    # Prefix (system + memory_context + prior turns) stays byte-identical when memory is unchanged.
    assert second.messages[:len(first.messages)] == first.messages
    assert sum(message["role"] == "system" for message in second.messages) == 1


def test_explicit_preference_and_mixed_batch_order(stack, monkeypatch):
    from test_copilot_p5_ticket01r import send
    from test_copilot_p5_ticket02 import ScriptedModel

    client, service, _, _ = stack
    seen = []

    def invoke(name, args, **kwargs):
        seen.append(name)
        return execute(name, args, **kwargs)

    execute = service.toolbox.execute
    monkeypatch.setattr(service.toolbox, "execute", invoke)
    service.agent.chat_llm = ScriptedModel({"finish_reason": "tool_calls", "tool_calls": [
        {"id": "z", "type": "function", "function": {
            "name": "memory_write",
            "arguments": '{"kind":"episode","category":"format_preference",'
                         '"basis":"explicit_user_statement","content":"Prefer tables"}',
        }},
        {"id": "a", "type": "function", "function": {"name": "memory_search", "arguments": "{}"}},
    ]})
    assert "done" in send(client, "Prefer tables", conversation_id="mixed")
    assert seen == ["memory_write", "memory_search"]
    assert service.memory_store.search()["items"][0]["status"] == "confirmed"
    for schema in service.toolbox.openai_tool_schemas():
        assert not {"owner_id", "conversation_id"} & set(schema["function"]["parameters"].get("properties", {}))


def test_agent_receipt_direct_confirm_and_version_conflict(stack):
    _, service, _, _ = stack
    service.ready()
    service.chat_store.begin_turn("tool", "t1", "Prefer tables. My salary and position risk matter.", None, None)
    context = ToolExecutionContext("tool", "t1", 0, tool_call_id="create-call")
    data = {"kind": "core", "category": "format_preference", "content": "Prefer tables for position risk"}
    first = service.memory_store.write("create", data, context=context)
    assert first["status"] == "confirmed"
    assert service.memory_store.write("create", data, context=context) == first
    with pytest.raises(MarketError, match="different request"):
        service.memory_store.write("create", {**data, "content": "Different"}, context=context)
    with pytest.raises(MarketError) as exc:
        service.memory_store.write(
            "delete",
            {"expected_version": 99},
            context=ToolExecutionContext("tool", "t1", 0, tool_call_id="delete"),
            memory_id=first["id"],
        )
    assert exc.value.code == "VERSION_CONFLICT"


def test_profile_unique_overwrite_and_budget(stack, monkeypatch):
    client, _, _, _ = stack
    root = "/api/copilot/memory"

    with monkeypatch.context() as patch:
        patch.setenv("COPILOT_MEMORY_PROFILE_MAX_TOKENS", "1")
        assert client.post(root, json={"kind": "profile", "content": "Over budget"}).status_code == 400

    base = client.post(root, json={"kind": "profile", "content": "Use succinct summaries"}).json()
    assert (base["status"], base["version"]) == ("confirmed", 1)
    replaced = client.post(root, json={"kind": "profile", "content": "Show source dates"}).json()
    assert (replaced["id"], replaced["status"], replaced["version"]) == (base["id"], "confirmed", 2)
    assert replaced["prev_content"] == "Use succinct summaries"
    assert sum(row["kind"] == "profile" for row in client.get(root).json()["items"]) == 1


def test_longitudinal_memory_and_three_epoch_handoffs(stack, monkeypatch):
    client, service, _, _ = stack
    service.ready()
    memory = service.memory_store
    conversation = "longitudinal"

    def model(data):
        user_rows = [row for row in data["turns"] if row["role"] == "user_message"]
        ops = []
        episodes = []
        for row in user_rows:
            if row["content"] == "quarterly research decision":
                ops.append({"op": "add", "kind": "core", "content": row["content"]})
            elif row["content"] == "deep semiconductor discussion":
                episodes.append({
                    "title": "Semiconductor thesis",
                    "content": row["content"],
                    "seq_ranges": [[row["seq"], row["seq"] + 1]],
                })
        prior_summary = data["prior_handoff_draft"].get("summary", "")
        new_lines = [row["content"] for row in user_rows if row["seq"] > data["epoch_seq"]]
        return {
            "handoff_draft": " | ".join(filter(None, [prior_summary, *new_lines])),
            "profile_core_ops": ops,
            "episodes": episodes,
        }

    memory.dreaming_llm = model
    for i, msg in enumerate(("deep semiconductor discussion", "quick check", "quarterly research decision"), 1):
        close_turn(service, conversation, f"t{i}", msg)
        assert memory.dreaming(conversation, force=True)["status"] == "ok"
        assert cursor(service, conversation)["handoff_draft_json"]["version"] == i

    draft = cursor(service, conversation)["handoff_draft_json"]
    assert draft["source_seq_start"] == 1 and draft["source_seq_end"] == 6
    assert all(txt in draft["summary"] for txt in ("deep semiconductor", "quick check", "quarterly research decision"))

    root = "/api/copilot/memory"
    items = client.get(root).json()["items"]
    assert {row["content"]: (row["kind"], row["status"]) for row in items} == {
        "deep semiconductor discussion": ("episode", "confirmed"),
        "quarterly research decision": ("core", "confirmed"),
    }
    core = next(row for row in items if row["kind"] == "core")
    path = f"{root}/{core['id']}"

    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
    first = close_turn(service, conversation, "e1", "continue research")
    assert "quarterly research decision" in first.messages[1]["content"]
    assert "deep semiconductor discussion" in first.messages[2]["content"]
    assert memory.dreaming(conversation, force=True)["status"] == "ok"
    next_draft = cursor(service, conversation)["handoff_draft_json"]
    assert next_draft["version"] == 1 and next_draft["epoch_seq"] == first.epoch_seq

    updated = client.patch(path, json={"expected_version": core["version"], "content": "semiannual research"}).json()
    assert updated["version"] == core["version"] + 1
    second = close_turn(service, conversation, "e2", "check changed plan")
    assert second.epoch_seq > first.epoch_seq > 0
    assert "semiannual research" in second.messages[1]["content"]
    third = close_turn(service, conversation, "e3", "check again")
    assert third.epoch_seq > second.epoch_seq
    assert "semiannual research" in third.messages[1]["content"]


def test_dreaming_open_turn_cooldown_and_stale_worker(stack):
    _, service, _, _ = stack
    service.ready()
    memory = service.memory_store
    conversation = uuid4().hex
    service.chat_store.begin_turn(conversation, "open", "Open turn", None, None)
    assert memory.dreaming(conversation, force=True)["status"] == "idle"
    assert cursor(service, conversation)["last_processed_seq"] == 0
    service.chat_store.append(conversation, "open", "assistant_final", "Now closed")
    cooldown = f"cooldown:dreaming:{conversation}"
    try:
        memory.dreaming_llm = lambda data: {}
        assert memory.dreaming(conversation, force=True)["retry_after_seconds"] == 300
        assert memory.dreaming(conversation)["status"] == "cooldown"
        assert memory.dreaming(conversation, force=True)["retry_after_seconds"] == 600
        assert cursor(service, conversation)["last_processed_seq"] == 0
        inside, release = Event(), Event()

        def old_worker(data):
            inside.set()
            assert release.wait(12)
            return {
                "handoff_draft": "stale",
                "profile_core_ops": [{"op": "add", "kind": "core", "content": "stale write"}],
            }

        memory.dreaming_llm = old_worker
        with ThreadPoolExecutor(max_workers=1) as executor:
            old = executor.submit(memory.dreaming, conversation, force=True)
            try:
                assert inside.wait(10)
                assert memory.dreaming(conversation, force=True)["status"] == "busy"
                assert service.locks.exists(f"lock:dreaming:{conversation}")
                service.locks.flushdb()
                memory.dreaming_llm = lambda data: {"handoff_draft": "new"}
                assert memory.dreaming(conversation, force=True)["status"] == "ok"
            finally:
                release.set()
            assert old.result()["status"] == "stale"
        state = cursor(service, conversation)
        assert state["last_processed_seq"] == 2 and state["consecutive_failures"] == 0
        assert state["handoff_draft_json"]["summary"] == "new"
        with service.database.connect() as conn:
            assert not conn.execute("SELECT 1 FROM memory_document").fetchone()
    finally:
        service.cache.delete(cooldown)


def test_active_memory_context_core_budget_and_protected_artifacts(stack, monkeypatch):
    client, service, _, _ = stack
    service.ready()
    create = "/api/copilot/memory"
    artifact = "art_" + "7" * 64
    first = client.post(create, json={"kind": "core", "content": "A" * 400}).json()
    assert first["status"] == "confirmed"
    b_row = client.post(create, json={"kind": "core", "content": f"B {artifact}"}).json()
    client.post(create, json={"kind": "core", "content": "C" * 120}).raise_for_status()
    assert artifact in service.memory_store.protected_artifact_ids()

    close_turn(service, "bounded", "seed", "seed")
    with monkeypatch.context() as patch:
        patch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
        patch.setenv("COPILOT_MEMORY_CORE_MAX_TOKENS", "80")
        patch.setenv("COPILOT_MEMORY_CORE_ITEM_MAX_TOKENS", "90")
        rotated = close_turn(service, "bounded", "rotate", "rotate")
    ctx = json.loads(rotated.messages[1]["content"])
    assert ctx["type"] == "memory_context"
    assert ctx["omitted_core_count"] == 2
    assert len(ctx["core_items"]) == 1

    # Deleting the entry removes its artifact protection cleanly.
    client.delete(f"{create}/{b_row['id']}").raise_for_status()
    assert artifact not in service.memory_store.protected_artifact_ids()
    # Re-adding the same content is allowed immediately (no tombstone lock-out).
    recreated = client.post(create, json={"kind": "core", "content": f"B {artifact}"})
    assert recreated.status_code == 201
    now = datetime.now(UTC) + timedelta(minutes=1)
    assert now is not None
