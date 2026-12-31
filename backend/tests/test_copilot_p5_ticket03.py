import pytest

from test_copilot_p4_wave1 import stack


@pytest.mark.parametrize("external", [False, True])
def test_forget_invalidates_prior_memory_search_pages(stack, tmp_path, monkeypatch, external):
    from datetime import datetime, timedelta, timezone

    from backend.copilot.artifacts import build_artifact_store
    from test_copilot_p5_ticket01r import send
    from test_copilot_p5_ticket02 import ScriptedModel, read_result

    client, service, _, _ = stack
    # Database and application clocks may differ. Visibility must depend on revocations.
    monkeypatch.setattr(service.chat_store, "now_fn", lambda: datetime.now(timezone.utc) + timedelta(days=1))
    monkeypatch.setenv("COPILOT_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    service.artifact_store = build_artifact_store(service.chat_store)
    monkeypatch.setenv("COPILOT_TOOL_OUTPUT_MAX_BYTES", "256" if external else "20480")
    content = "表格" if not external else "prefer quarterly comparisons " * 80
    root = "/api/copilot/memory"
    memory = client.post(root, json={"kind": "core", "content": content}).json()
    model = ScriptedModel({"finish_reason": "tool_calls", "tool_calls": [
        {"id": "lookup", "type": "function", "function": {"name": "memory_search", "arguments": "{}"}},
    ]})
    service.agent.chat_llm = model
    assert "done" in send(client, "preferences?", conversation_id="pages")
    with service.database.connect() as conn:
        row = conn.execute("SELECT id, payload_json FROM chat_entry WHERE entry_type='tool_result'").fetchone()
    pointers = [{"entry_id": str(row["id"])}]
    if external:
        pointers.append({"artifact_id": row["payload_json"]["artifact_id"]})
    for pointer in pointers:
        assert content.strip() in str(read_result(service, "pages", **pointer))
    client.post(f"{root}/{memory['id']}/forget", json={"expected_version": 1}).raise_for_status()
    for pointer in pointers:
        assert read_result(service, "pages", **pointer)["code"] == "ARTIFACT_EXPIRED"
    after = service.chat_store.begin_turn("pages", "after", "continue", None, None)
    assert content.strip() not in str(after.messages)
    assert any(message["role"] == "tool" for message in after.messages)
    service.chat_store.append("pages", "after", "tool_result", '{"items":[]}',
                              payload={"tool_name": "memory_search", "tool_call_id": "fresh"})
    with service.database.connect() as conn:
        fresh = conn.execute("SELECT id FROM chat_entry WHERE turn_id='after' AND entry_type='tool_result'").fetchone()
    assert read_result(service, "pages", entry_id=str(fresh["id"]))["content"] == '{"items":[]}'


def test_memory_write_receipt_and_versions(stack):
    client, service, _, _ = stack
    url = "/api/copilot/memory"
    payload = {"kind": "core", "content": "Track long-term semiconductor research"}
    first = client.post(url, json=payload, headers={"Idempotency-Key": "create"})
    assert first.status_code == 201
    memory = first.json()
    assert client.post(url, json=payload, headers={"Idempotency-Key": "create"}).json() == memory
    assert client.post(url, json={**payload, "content": "different"},
                       headers={"Idempotency-Key": "create"}).status_code == 409
    item = f"{url}/{memory['id']}"
    assert client.patch(item, json={"content": "revised"}).status_code == 409
    assert client.patch(item, json={"content": "revised", "expected_version": 1}).json()["version"] == 2
    assert client.post(f"{item}/forget", json={"expected_version": 2}).json()["status"] == "forgotten"
    with service.database.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM memory_revision").fetchone()["n"] == 3


def test_empty_epoch_frozen_and_live_delta_delivered_once(stack):
    client, service, _, _ = stack
    store = service.ready().chat_store
    first = store.begin_turn("memory-chat", "t1", "hello", None, None)
    store.append("memory-chat", "t1", "assistant_final", "hello back")
    assert client.post("/api/copilot/memory", json={"kind": "core", "content": "Prefer tables"}).status_code == 201
    second = store.begin_turn("memory-chat", "t2", "next", None, None)
    assert second.messages[:len(first.messages)] == first.messages
    assert "Prefer tables" in second.messages[-1]["content"]
    store.append("memory-chat", "t2", "assistant_final", "noted")
    third = store.begin_turn("memory-chat", "t3", "again", None, None)
    assert "Prefer tables" not in third.messages[-1]["content"]
    assert sum(message["role"] == "system" for message in third.messages) == 1


def close_turn(service, conversation, turn, message, reply="Acknowledged"):
    chat = service.chat_store
    result = chat.begin_turn(conversation, turn, message, None, None)
    chat.append(conversation, turn, "assistant_final", reply)
    return result


def cursor(service, conversation):
    with service.database.connect() as conn:
        return conn.execute("SELECT * FROM memory_consolidation_cursor WHERE conversation_id=%s",
                            (conversation,)).fetchone()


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
            "arguments": '{"kind":"daily","category":"format_preference",'
                         '"basis":"explicit_user_statement","content":"Prefer tables"}',
        }},
        {"id": "a", "type": "function", "function": {"name": "memory_search", "arguments": "{}"}},
    ]})
    assert "done" in send(client, "Prefer tables", conversation_id="mixed")
    assert seen == ["memory_write", "memory_search"]
    assert service.memory_store.search()["items"][0]["status"] == "confirmed"
    for schema in service.toolbox.openai_tool_schemas():
        assert not {"owner_id", "conversation_id"} & set(schema["function"]["parameters"].get("properties", {}))


def test_agent_receipt_sensitive_and_version_conflicts(stack):
    from backend.copilot.mcp_server import ToolExecutionContext
    from backend.copilot.models import MarketError

    _, service, _, _ = stack
    service.ready()
    close_turn(service, "tool", "t1", "Prefer tables. My salary is confidential.")
    context = ToolExecutionContext("tool", "t1", 0, tool_call_id="create-call")
    data = {"kind": "daily", "category": "format_preference", "basis": "explicit_user_statement",
            "content": "Prefer tables"}
    first = service.memory_store.write("create", data, context=context)
    assert first["status"] == "candidate"  # Source contains sensitive material.
    assert service.memory_store.write("create", data, context=context) == first
    with pytest.raises(MarketError, match="different request"):
        service.memory_store.write("create", {**data, "content": "Different"}, context=context)
    with pytest.raises(MarketError) as exc:
        service.memory_store.write("forget", {}, context=ToolExecutionContext("tool", "t1", 0, tool_call_id="forget"),
                                   memory_id=first["id"])
    assert exc.value.code == "VERSION_CONFLICT"


def test_profile_merge_dual_version_and_budget(stack, monkeypatch):
    client, _, _, _ = stack
    root = "/api/copilot/memory"

    def create_profile(content):
        response = client.post(root, json={"kind": "profile", "content": content})
        response.raise_for_status()
        return response.json()

    with monkeypatch.context() as patch:
        patch.setenv("COPILOT_MEMORY_PROFILE_MAX_TOKENS", "1")
        assert client.post(root, json={"kind": "profile", "content": "Over budget"}).status_code == 400
    base = create_profile("Use succinct summaries")
    assert (base["status"], base["version"]) == ("confirmed", 1)
    next_ = create_profile("Show source dates")
    assert (next_["status"], next_["version"]) == ("candidate", 1)
    url = f"{root}/{next_['id']}"
    preview = client.get(url + "/merge-preview").json()
    assert preview["base_profile_id"] == base["id"] and preview["base_version"] == 1
    assert "Show source dates" in preview["content"]
    good = {"expected_version": 1, "expected_base_version": 1, "final_content": preview["content"]}
    assert client.post(url + "/confirm", json={**good, "expected_base_version": 0}).status_code == 409
    with monkeypatch.context() as patch:
        patch.setenv("COPILOT_MEMORY_PROFILE_MAX_TOKENS", "1")
        assert client.get(url + "/merge-preview").json()["over_budget"]
        assert client.post(url + "/confirm", json=good).status_code == 400
    assert client.post(url + "/confirm", json=good).json()["version"] == 2
    assert sum(row["status"] == "confirmed" for row in client.get(root).json()["items"]) == 1


def test_longitudinal_memory_and_three_epoch_handoffs(stack, monkeypatch):
    client, service, _, _ = stack
    service.ready()
    memory = service.memory_store
    conversation = "longitudinal"
    observed = []

    def model(data):
        observed.append(data)
        kinds = {"temporary interest": "daily", "hypothesis for now": "daily", "quarterly research decision": "core"}
        user_rows = [row for row in data["turns"] if row["role"] == "user_message"]
        return {"memories": [{"kind": kinds[row["content"]], "content": row["content"], "source_entry_id": row["id"]}
                             for row in user_rows if row["content"] in kinds],
                "summary": " | ".join(filter(None, [data["prior_epoch_draft"].get("summary"),
                    *[row["content"] for row in user_rows if row["seq"] > data["epoch_seq"]]]))}

    memory.dreaming_llm = model
    for i, msg in enumerate(("temporary interest", "hypothesis for now", "quarterly research decision"), 1):
        close_turn(service, conversation, f"t{i}", msg)
        assert memory.dreaming(conversation, force=True)["status"] == "ok"
        assert cursor(service, conversation)["handoff_draft_json"]["version"] == i
    draft = cursor(service, conversation)["handoff_draft_json"]
    assert draft["source_seq_start"] == 1 and draft["source_seq_end"] == 6
    assert all(txt in draft["summary"] for txt in ("temporary interest", "hypothesis", "research decision"))
    root = "/api/copilot/memory"
    items = client.get(root).json()["items"]
    assert {row["content"]: (row["kind"], row["status"]) for row in items} == {
        "temporary interest": ("daily", "candidate"),
        "hypothesis for now": ("daily", "candidate"),
        "quarterly research decision": ("core", "candidate"),
    }
    core = next(row for row in items if row["kind"] == "core")
    path = f"{root}/{core['id']}"
    core = client.post(path + "/confirm", json={"expected_version": 1}).json()
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
    first = close_turn(service, conversation, "e1", "continue research")
    assert "quarterly research decision" in first.messages[1]["content"]
    assert "temporary interest" in first.messages[2]["content"]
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


def test_forget_clears_snapshot_draft_and_blocks_regeneration(stack, monkeypatch):
    from backend.copilot.mcp_server import ToolExecutionContext

    client, service, _, _ = stack
    service.ready()
    conversation = "revocation"
    content = "Unique long lived preference art_" + "7" * 64
    close_turn(service, conversation, "seed", content)
    memory = service.memory_store
    record = memory.write("create", {"kind": "core", "content": content},
                          context=ToolExecutionContext(conversation, "seed", 0, tool_call_id="seed-write"))
    client.post(f"/api/copilot/memory/{record['id']}/confirm", json={"expected_version": 1}).raise_for_status()
    memory.dreaming_llm = lambda data: {"summary": content, "memories": []}
    assert memory.dreaming(conversation, force=True)["status"] == "ok"
    with monkeypatch.context() as patch:
        patch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
        frozen = close_turn(service, conversation, "rotation", "Continue")
    assert content in frozen.messages[1]["content"]
    assert memory.protected_artifact_ids() == {"art_" + "7" * 64}
    assert memory.dreaming(conversation, force=True)["status"] == "ok"
    client.post(f"/api/copilot/memory/{record['id']}/forget", json={"expected_version": 2}).raise_for_status()
    assert cursor(service, conversation)["handoff_draft_json"] == {}
    assert not memory.protected_artifact_ids()
    projected = close_turn(service, conversation, "post-forget", "Continue after removal")
    assert not projected.epoch_rotated
    assert content not in str(projected.messages)
    def regenerate(data):
        assert content not in str(data)
        source = next(row["id"] for row in data["turns"] if row["role"] == "user_message")
        return {"summary": content, "memories": [{"kind": kind, "content": content, "source_entry_id": source}
                                                 for kind in ("daily", "core", "profile")]}
    memory.dreaming_llm = regenerate
    assert memory.dreaming(conversation, force=True)["status"] == "ok"
    assert content not in str(cursor(service, conversation)["handoff_draft_json"])
    assert not client.get("/api/copilot/memory").json()["items"]


def test_dreaming_open_turn_cooldown_and_stale_worker(stack, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from uuid import uuid4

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
            return {"summary": "stale", "memories": [{"kind": "daily", "content": "stale write",
                                                       "source_entry_id": data["turns"][0]["id"]}]}
        memory.dreaming_llm = old_worker
        with ThreadPoolExecutor(max_workers=1) as executor:
            old = executor.submit(memory.dreaming, conversation, force=True)
            try:
                assert inside.wait(10)
                assert memory.dreaming(conversation, force=True)["status"] == "busy"
                # Simulate lease expiration while the old worker waits for an LLM response.
                assert service.locks.exists(f"lock:dreaming:{conversation}")
                service.locks.flushdb()
                memory.dreaming_llm = lambda data: {"summary": "new", "memories": []}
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

def test_snapshot_core_budget_and_same_epoch_http_edit(stack, monkeypatch):
    client, service, _, _ = stack
    service.ready()
    create = "/api/copilot/memory"
    first = client.post(create, json={"kind": "core", "content": "A" * 400}).json()
    assert first["status"] == "confirmed"
    client.post(create, json={"kind": "core", "content": "B" * 120}).raise_for_status()
    client.post(create, json={"kind": "core", "content": "C" * 120}).raise_for_status()
    close_turn(service, "bounded", "seed", "seed")
    with monkeypatch.context() as patch:
        patch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
        patch.setenv("COPILOT_MEMORY_CORE_MAX_TOKENS", "80")
        patch.setenv("COPILOT_MEMORY_CORE_ITEM_MAX_TOKENS", "90")
        frozen = close_turn(service, "bounded", "rotate", "rotate")
    import json
    snapshot = json.loads(frozen.messages[1]["content"])
    assert snapshot["omitted_core_count"] == 2
    assert len(snapshot["core_items"]) == 1
    memory_id = snapshot["core_items"][0]["memory_id"]
    assert client.patch(f"{create}/{memory_id}", json={
        "expected_version": 1, "content": "The revised confirmed preference",
    }).status_code == 200
    after = close_turn(service, "bounded", "next", "next")
    assert after.messages[:len(frozen.messages)] == frozen.messages
    assert "The revised confirmed preference" in after.messages[-1]["content"]


def test_paraphrased_core_preference_auto_confirms_only_with_explicit_low_risk_basis(stack):
    from backend.copilot.mcp_server import ToolExecutionContext

    _, service, _, _ = stack
    service.ready()
    conversation = "core-preferences"
    cases = [
        ("t1", "我想先看你的结论，数据放后面。", "回复偏好：先给结论再列数据",
         "explicit_user_statement", "core", "confirmed"),
        ("t2", "我的收入只用表格列出来。", "回复偏好：用表格列收入",
         "explicit_user_statement", "core", "candidate"),
        ("t3", "可以先用列表试试看。", "回复偏好：总是使用列表",
         "inferred", "core", "candidate"),
        ("t4", "我喜欢简短回复。", "回复偏好：简短",
         "explicit_user_statement", "profile", "candidate"),
    ]
    for turn_id, statement, content, basis, kind, expected in cases:
        close_turn(service, conversation, turn_id, statement)
        result = service.toolbox.execute("memory_write", {
            "kind": kind, "category": "communication_style", "basis": basis, "content": content,
        }, context=ToolExecutionContext(conversation, turn_id, 0, tool_call_id="write"))
        assert result.data["status"] == expected


def test_short_forgotten_memory_blocks_exact_recreation_but_not_longer_text(stack):
    client, _, _, _ = stack
    root = "/api/copilot/memory"
    payload = {"kind": "core", "content": "表格"}
    memory = client.post(root, json=payload).json()
    client.post(f"{root}/{memory['id']}/forget", json={"expected_version": 1}).raise_for_status()
    exact = client.post(root, json=payload)
    assert exact.status_code == 409
    assert exact.json()["error"]["code"] == "MEMORY_REVOKED"
    longer = "每周复盘时用表格对比经营现金流"
    created = client.post(root, json={**payload, "content": longer})
    assert created.status_code == 201
    assert [row["content"] for row in client.get(root).json()["items"]] == [longer]
