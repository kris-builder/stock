from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import time
import uuid

import httpx
import pytest

from test_copilot_p4_wave1 import stack
from test_copilot_p4_wave3 import _parse_sse


CHAT = "/api/copilot/chat/stream"
HISTORY = "/api/copilot/conversations/{}/messages"


def send(client, message, **kwargs):
    response = client.post(CHAT, json={"message": message, **kwargs})
    assert response.status_code == 200, response.text
    return dict(_parse_sse(response.text))


def test_multi_turn_protocol_idempotency_and_usage(stack):
    client, service, _, _ = stack

    class Model:
        prompts = []

        def chat(self, messages, tools):
            self.prompts.append(deepcopy(messages))
            if len(self.prompts) == 1:
                return {"content": "", "reasoning_content": "first reasoning", "finish_reason": "tool_calls", "tool_calls": [{
                    "id": "call_0", "type": "function",
                    "function": {"name": "search_symbol", "arguments": '{"query":"159915"}'},
                }]}
            return {"content": "answer", "reasoning_content": "final reasoning", "usage": {
                "prompt_tokens": 80, "prompt_cache_hit_tokens": 32, "prompt_cache_miss_tokens": 48,
                "completion_tokens": 5, "ttft_ms": 11, "model": "fixture",
            }}

    model = service.agent.chat_llm = Model()
    first = send(client, "first", session_id="legacy", request_id="one")
    second = send(client, "next", conversation_id="legacy", request_id="two")
    assert first["agent_start"]["conversation_id"] == "legacy"
    assert second["agent_start"]["epoch_seq"] == 0
    assert "请求时间" in model.prompts[0][1]["content"]
    assert model.prompts[2][:4] == model.prompts[1]
    assert model.prompts[2][2]["reasoning_content"] == "first reasoning"
    assert model.prompts[2][2]["tool_calls"][0]["function"]["arguments"] == '{"query":"159915"}'
    assert model.prompts[2][3]["tool_call_id"] == "call_0"
    assert model.prompts[2][4]["reasoning_content"] == "final reasoning"
    assert "facts" not in first["card"] and "citations" in first["card"]
    assert not second["card"]["citations"]

    duplicate = client.post(CHAT, json={"message": "first", "session_id": "legacy", "request_id": "one"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "DUPLICATE_REQUEST"
    assert duplicate.json()["error"]["details"] == [{"turn_id": first["agent_start"]["turn_id"]}]

    with service.database.connect() as conn:
        rows = conn.execute("SELECT * FROM chat_entry ORDER BY seq").fetchall()
    assert [row["entry_type"] for row in rows] == [
        "user_message", "assistant_tool_call", "tool_result", "assistant_final", "user_message", "assistant_final",
    ]
    assert rows[0]["content"] == "first"
    assert rows[0]["payload_json"]["model_content"] == model.prompts[2][1]["content"]
    assert rows[-1]["usage_json"] == second["done"]["usage"]
    assert second["done"]["usage"].pop("visible_ttft_ms") >= 0
    assert second["done"]["usage"] == {
        "prompt_tokens": 80, "prompt_cache_hit_tokens": 32, "prompt_cache_miss_tokens": 48,
        "completion_tokens": 5, "ttft_ms": 11, "model": "fixture",
    }


@pytest.mark.parametrize(("hours", "minimum", "maximum", "active", "rotates"), [
    (5, 20000, 60000, False, False),
    (5, 1, 60000, False, True),
    (0, 20000, 1, False, True),
    (5, 1, 1, True, False),
])
def test_epoch_gate_and_history(stack, monkeypatch, hours, minimum, maximum, active, rotates):
    client, service, _, _ = stack
    store = service.chat_store
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    store.now_fn = lambda: now
    monkeypatch.setenv("COPILOT_EPOCH_IDLE_MIN_TOKENS", str(minimum))
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", str(maximum))
    monkeypatch.setenv("COPILOT_HANDOFF_RECENT_MAX_CHARS", "100")

    class Model:
        prompts = []

        def chat(self, messages, tools):
            self.prompts.append(deepcopy(messages))
            return {"content": "answer " * 60}

    model = service.agent.chat_llm = Model()
    first = send(client, "initial\n投资假设：关注成交量\n反证条件：量能回落\n待验证问题：持续几天", conversation_id="epoch")
    assert first["agent_start"]["epoch_seq"] == 0
    if active:
        store.begin_turn("epoch", "unclosed", "pending", None, None)
        now += timedelta(hours=hours)
        turn = store.begin_turn("epoch", "next-unclosed-check", "next", None, None)
        assert turn.epoch_rotated is False
        return
    now += timedelta(hours=hours)
    second = send(client, "next", conversation_id="epoch")
    assert second["agent_start"]["epoch_rotated"] is rotates
    assert sum(message["role"] == "system" for message in model.prompts[-1]) == 1
    listing = client.get(HISTORY.format("epoch"), params={"limit": 2}).json()
    older = client.get(HISTORY.format("epoch"), params={
        "limit": 2, "before_seq": listing["next_before_seq"],
    }).json()
    assert [item["content"] for item in listing["items"]] == ["next", ("answer " * 60).strip()]
    assert older["items"][-1]["seq"] < listing["items"][0]["seq"]
    assert listing["projected_input_tokens"] > 0
    if rotates:
        import json

        assert [message["role"] for message in model.prompts[-1]] == ["system", "user", "user"]
        handoff = json.loads(model.prompts[-1][1]["content"])
        assert handoff["type"] == "historical_context"
        assert handoff["schema_version"] == 2
        assert handoff["source_seq_start"] == 1
        assert handoff["source_seq_end"] == 2
        assert isinstance(handoff["summary"], str) and handoff["summary"]
        assert len(handoff["summary"]) <= 600
        assert handoff["recent_exchanges"][0]["content"].startswith("initial")
        assert handoff["recent_exchanges"][1]["content"].startswith("answer")
        assert handoff["related_refs"] == []
        assert len(json.dumps(handoff["recent_exchanges"], ensure_ascii=False, separators=(",", ":"))) <= 100
        assert set(handoff.keys()) == {
            "type", "schema_version", "source_seq_start", "source_seq_end",
            "summary", "recent_exchanges", "related_refs", "as_of",
        }
        assert not ({
            "focus_symbols", "confirmed_facts", "active_hypotheses",
            "invalidation_conditions", "open_questions", "evidence_refs",
        } & handoff.keys())


def test_concurrent_sequence_and_hard_budget(stack, monkeypatch):
    _, service, _, _ = stack
    service.ready()
    store = service.chat_store

    def submit(index):
        turn_id = str(index)
        store.begin_turn("parallel", turn_id, "question", None, turn_id)
        store.append("parallel", turn_id, "assistant_final", "answer")

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(submit, range(16)))
    items = store.list_messages("parallel")["items"]
    assert [item["seq"] for item in items] == list(range(1, 33))
    monkeypatch.setenv("COPILOT_MODEL_CONTEXT_LIMIT", "100")
    monkeypatch.setenv("COPILOT_RESERVED_OUTPUT_TOKENS", "20")
    monkeypatch.setenv("COPILOT_CONTEXT_SAFETY_MARGIN", "10")
    assert store.within_model_budget(70)
    assert not store.within_model_budget(71)


@pytest.mark.parametrize("field", ["conversation_id", "session_id", "request_id"])
@pytest.mark.parametrize("value", [" ", "a" * 256, "a\x00b"])
def test_chat_identifier_validation(stack, field, value):
    client, _, _, _ = stack
    assert client.post(CHAT, json={"message": "hello", field: value}).status_code == 400


@pytest.mark.parametrize("path", [
    "main/messages?limit=0", "main/messages?limit=201", "main/messages?before_seq=0",
    "main/messages?limit=no", "%00/messages", "%20/messages",
])
def test_history_validation(stack, path):
    client, _, _, _ = stack
    assert client.get("/api/copilot/conversations/" + path).status_code == 400


def test_stream_usage_and_reasoning_are_parsed_from_sdk_chunks(monkeypatch):
    import json

    import httpx

    from backend.copilot.agent import _DeepSeekChatClient

    monkeypatch.setenv("RESEARCH_DEEPSEEK_API_KEY", "fixture")

    def reply(request):
        body = json.loads(request.content)
        assert body["stream_options"] == {"include_usage": True}
        frames = [
            {"choices": [{"index": 0, "delta": {"reasoning_content": "thinking"}}]},
            {"choices": [{"index": 0, "delta": {"content": "answer"}}]},
            {"choices": [], "usage": {
                "prompt_tokens": 37, "prompt_cache_hit_tokens": 32, "prompt_cache_miss_tokens": 5,
                "completion_tokens": 10, "total_tokens": 47,
            }},
        ]
        data = "".join(
            "data: " + json.dumps({"id": "test", "created": 0, "model": "fixture",
                                   "object": "chat.completion.chunk", **frame}) + "\n\n"
            for frame in frames
        )
        return httpx.Response(200, text=data + "data: [DONE]\n\n",
                              headers={"content-type": "text/event-stream"})

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        sdk = _DeepSeekChatClient(http_client=client)
        delta, final = list(sdk.chat_stream([{"role": "user", "content": "hello"}], []))
    assert delta == {"type": "delta", "delta": "answer"}
    assert final["reasoning_content"] == "thinking"
    assert final["usage"] == {
        "prompt_tokens": 37, "prompt_cache_hit_tokens": 32, "prompt_cache_miss_tokens": 5,
        "completion_tokens": 10, "ttft_ms": final["usage"]["ttft_ms"], "model": "fixture",
    }
    assert isinstance(final["usage"]["ttft_ms"], int)


def test_hard_budget_and_interrupted_stream_close_turns(stack, monkeypatch):
    client, service, _, _ = stack

    class BrokenModel:
        calls = 0

        def chat_stream(self, messages, tools):
            self.calls += 1
            yield {"type": "delta", "delta": "partial"}
            raise httpx.ReadTimeout("stream dropped")

    model = service.agent.chat_llm = BrokenModel()
    monkeypatch.setenv("COPILOT_MODEL_CONTEXT_LIMIT", "100")
    blocked = send(client, "too long", conversation_id="budget")
    assert blocked["error"]["code"] == "CONTEXT_BUDGET_EXCEEDED"
    assert model.calls == 0
    monkeypatch.delenv("COPILOT_MODEL_CONTEXT_LIMIT")
    interrupted = send(client, "try again", conversation_id="budget")
    assert interrupted["error"]["code"] == "TURN_FAILED"
    assert "card" not in interrupted
    assert model.calls == 1
    with service.database.connect() as conn:
        failures = conn.execute(
            "SELECT payload_json, usage_json FROM chat_entry WHERE entry_type = 'turn_failed' ORDER BY seq"
        ).fetchall()
    assert [row["payload_json"]["error"] for row in failures] == ["CONTEXT_BUDGET_EXCEEDED", "TURN_FAILED"]
    assert failures[-1]["usage_json"]["completion_tokens"] > 0


def test_runtime_migration_from_004(stack):
    from importlib.resources import files

    _, service, _, _ = stack
    migrations = files("backend.copilot").joinpath("migrations")
    with service.database.connect() as conn:
        conn.execute("""CREATE TABLE copilot_schema_migration (
            version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
        for migration in sorted(migrations.iterdir(), key=lambda file: file.name):
            if migration.name.startswith(("001_", "002_", "003_", "004_")):
                conn.execute(migration.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO copilot_schema_migration (version) VALUES (%s)", (migration.name,))
    assert service.database.migrate() == ["005_copilot_p5_runtime.sql", "006_personal_memory.sql", "007_goals_and_tasks.sql", "007b_memory_amendment_candidates.sql", "008_research_reports.sql", "009_research_sources.sql", "010_proactive_notifications.sql", "011_wave2_storage_slimming.sql", "012_wave4_schema_slimming.sql", "013_phase6a_memory_bitemporal.sql"]
    assert service.database.migrate() == []
    service.chat_store.append("migration", "test", "assistant_final", "closing",
                              payload={"symbol": "515880.SH", "headline": "snapshot"})
    with service.database.connect() as conn:
        row = conn.execute("""SELECT seq FROM chat_entry
            WHERE fts_tsv @@ plainto_tsquery('simple', '515880.SH closing snapshot')""").fetchone()
    assert row == {"seq": 1}


def test_slash_id_and_default_conversation(stack, monkeypatch):
    client, _, _, _ = stack
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert send(client, "  question  ", conversation_id="desk/2026")["agent_start"]["session_id"] == "desk/2026"
    listing = client.get(HISTORY.format("desk%2F2026"))
    assert listing.status_code == 200
    assert listing.json()["items"][0]["content"] == "  question  "
    assert send(client, "default")["agent_start"]["conversation_id"] == "main"


def test_sse_disconnect_before_first_frame_records_terminal_entry(stack):
    import anyio
    from starlette.requests import ClientDisconnect

    from backend.copilot.api import ChatStreamingResponse

    _, service, _, _ = stack
    stream = service.agent.stream_chat("accepted", conversation_id="disconnected")
    response = ChatStreamingResponse(stream)

    async def reject_send(message):
        raise OSError("client disconnected")

    async def serve():
        with pytest.raises(ClientDisconnect):
            await response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, reject_send)

    anyio.run(serve)
    with service.database.connect() as conn:
        entries = conn.execute("SELECT entry_type, payload_json FROM chat_entry ORDER BY seq").fetchall()
    assert [entry["entry_type"] for entry in entries] == ["user_message", "turn_failed"]
    assert entries[-1]["payload_json"]["error"] == "stream_closed"


def test_chat_entry_primary_key_uses_time_ordered_uuidv7(stack):
    _, service, _, _ = stack
    service.database.migrate()
    service.chat_store.append("uuidv7-conv", "turn-1", "user_message", "first")
    time.sleep(0.005)
    service.chat_store.append("uuidv7-conv", "turn-2", "assistant_final", "second")
    with service.database.connect() as conn:
        rows = conn.execute(
            "SELECT id FROM chat_entry WHERE conversation_id = %s ORDER BY seq",
            ("uuidv7-conv",),
        ).fetchall()
    assert len(rows) == 2
    first_id, second_id = (uuid.UUID(str(row["id"])) for row in rows)
    for entry_id in (first_id, second_id):
        assert entry_id.version == 7
        assert entry_id.variant == uuid.RFC_4122
    assert str(first_id) < str(second_id)


def test_handoff_v2_generic_schema_multi_turn_refs_and_no_prior_inheritance(stack, monkeypatch):
    import json

    client, service, _, _ = stack
    store = service.chat_store
    now = datetime(2026, 12, 18, 8, 20, tzinfo=timezone.utc)
    store.now_fn = lambda: now
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "60000")
    monkeypatch.setenv("COPILOT_EPOCH_IDLE_MIN_TOKENS", "20000")

    class Model:
        prompts = []

        def chat(self, messages, tools):
            self.prompts.append(deepcopy(messages))
            call_no = len(self.prompts)
            if call_no == 1:
                return {"content": "", "finish_reason": "tool_calls", "tool_calls": [{
                    "id": "call_1", "type": "function",
                    "function": {"name": "search_symbol", "arguments": '{"query":"159915"}'},
                }]}
            if call_no == 2:
                return {"content": "已查询 159915。投资假设：放量延续"}
            if call_no == 3:
                return {"content": "", "finish_reason": "tool_calls", "tool_calls": [{
                    "id": "call_2", "type": "function",
                    "function": {"name": "search_symbol", "arguments": '{"query":"159915"}'},
                }]}
            if call_no == 4:
                return {"content": "再次确认创业板ETF信息。反证条件：跌破均线"}
            return {"content": "好的，明天上午先处理文档，下午再安排沟通。"}

    model = service.agent.chat_llm = Model()
    send(
        client,
        "查一下 159915\n投资假设：关注成交量\n反证条件：量能回落\n待验证问题：持续几天",
        symbol="159915.SZ",
        conversation_id="handoff-v2",
    )
    send(client, "再核对一次创业板ETF", conversation_id="handoff-v2")

    # Force rotation into Epoch 2 with an unrelated topic that invokes no tools.
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
    turn3 = send(client, "帮我安排明天的日程", conversation_id="handoff-v2")
    assert turn3["agent_start"]["epoch_rotated"] is True
    prompt3 = model.prompts[-1]
    assert sum(message["role"] == "system" for message in prompt3) == 1
    assert [message["role"] for message in prompt3] == ["system", "user", "user"]

    handoff1 = json.loads(prompt3[1]["content"])
    forbidden = {
        "focus_symbols", "confirmed_facts", "active_hypotheses",
        "invalidation_conditions", "open_questions", "evidence_refs",
    }
    assert handoff1["type"] == "historical_context"
    assert handoff1["schema_version"] == 2
    assert handoff1["source_seq_start"] == 1
    assert handoff1["source_seq_end"] == 8
    assert isinstance(handoff1["summary"], str) and handoff1["summary"]
    assert len(handoff1["summary"]) <= 600
    assert len(handoff1["recent_exchanges"]) == 4
    assert len(handoff1["related_refs"]) == 2
    assert all(set(ref.keys()) == {"entry_id", "source", "as_of"} for ref in handoff1["related_refs"])
    assert len({ref["entry_id"] for ref in handoff1["related_refs"]}) == 2
    assert handoff1["as_of"] == now.isoformat()
    assert not (forbidden & handoff1.keys())

    # Rotate again into Epoch 3: Epoch 2 had no tools, so old Epoch 1 refs must NOT be inherited.
    now += timedelta(minutes=5)
    turn4 = send(client, "继续聊周末安排", conversation_id="handoff-v2")
    assert turn4["agent_start"]["epoch_rotated"] is True
    prompt4 = model.prompts[-1]
    assert sum(message["role"] == "system" for message in prompt4) == 1
    assert [message["role"] for message in prompt4] == ["system", "user", "user"]

    handoff2 = json.loads(prompt4[1]["content"])
    assert handoff2["type"] == "historical_context"
    assert handoff2["schema_version"] == 2
    assert handoff2["source_seq_start"] == 10
    assert handoff2["source_seq_end"] == 11
    assert "帮我安排明天的日程" in handoff2["summary"]
    assert handoff2["related_refs"] == []
    assert not (forbidden & handoff2.keys())


def test_handoff_v2_draft_summary_hook_and_ref_cap():
    from backend.copilot import chat_store
    from backend.copilot.chat_store import ChatEntryStore

    assert not hasattr(chat_store, "HANDOFF_LABELS")
    now = datetime(2026, 12, 18, 16, 20, tzinfo=timezone(timedelta(hours=8)))
    rows = [
        {"id": "u1", "seq": 10, "turn_id": "t1", "entry_type": "user_message", "role": "user",
         "content": "hello", "payload_json": {}},
        {"id": "a1", "seq": 11, "turn_id": "t1", "entry_type": "assistant_final", "role": "assistant",
         "content": "world", "payload_json": {}},
        {"id": "tr_skip", "seq": 12, "turn_id": "t1", "entry_type": "tool_result", "role": "tool",
         "content": "err", "payload_json": {"source": None, "as_of": None}},
    ]
    for idx in range(12):
        rows.append({
            "id": f"ref-{idx}", "seq": 13 + idx, "turn_id": f"t{idx}",
            "entry_type": "tool_result", "role": "tool", "content": "ok",
            "payload_json": {"source": f"src-{idx}", "as_of": f"2026-12-18T10:{idx:02d}:00+08:00"},
        })
    # Duplicate of last row to verify deduplication.
    rows.append(dict(rows[-1]))

    handoff = ChatEntryStore._handoff(rows, 25, now, draft_summary="  Precomputed dreaming draft summary  ")
    assert handoff["schema_version"] == 2
    assert handoff["source_seq_start"] == 10
    assert handoff["source_seq_end"] == 25
    assert handoff["summary"] == "Precomputed dreaming draft summary"
    assert len(handoff["related_refs"]) == 10
    assert [ref["entry_id"] for ref in handoff["related_refs"]] == [f"ref-{idx}" for idx in range(2, 12)]
    assert handoff["as_of"] == "2026-12-18T16:20:00+08:00"

    empty_handoff = ChatEntryStore._handoff([], 42, now)
    assert empty_handoff["source_seq_start"] == 42
    assert empty_handoff["source_seq_end"] == 42
    assert empty_handoff["summary"] == ""
    assert empty_handoff["recent_exchanges"] == []
    assert empty_handoff["related_refs"] == []
