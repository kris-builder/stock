import json
import os
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from test_copilot_p4_wave1 import stack
from test_copilot_p5_ticket01r import send


def tool_call(call_id="first", arguments="{}"):
    return {"id": call_id, "type": "function",
            "function": {"name": "get_market_news", "arguments": arguments}}


class ScriptedModel:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def chat(self, messages, tools):
        self.calls.append((deepcopy(messages), tools))
        return next(self.responses, {"content": "Done"})


def read_result(service, conversation_id, **args):
    from backend.copilot.mcp_server import ToolExecutionContext

    return service.toolbox.execute(
        "read_cached_output", args, context=ToolExecutionContext(conversation_id, "reader", 0),
    ).data


def test_artifact_utf8_round_trip_version_ownership_and_gc(stack, tmp_path, monkeypatch):
    from backend.copilot.artifacts import build_artifact_store

    client, service, _, _ = stack
    monkeypatch.setenv("COPILOT_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    service.artifact_store = build_artifact_store(service.chat_store)
    model = ScriptedModel({"finish_reason": "tool_calls", "tool_calls": [tool_call()]})
    service.agent.chat_llm = model
    raw = "中文🚀\r\n" * 2400
    monkeypatch.setattr(service.toolbox, "get_market_news", lambda *args: {"items": [raw]})
    assert "done" in send(client, "artifact", conversation_id="owned")
    with service.database.connect() as conn:
        row = conn.execute("SELECT * FROM chat_entry WHERE entry_type = 'tool_result'").fetchone()
    payload = row["payload_json"]
    artifact_id = payload["artifact_id"]
    assert payload["preview_type"] == "json_default"
    assert payload["preview_version"] == 1
    assert len(row["content"].encode()) <= 4096
    offset = 0
    parts = []
    while offset is not None:
        page = read_result(service, "owned", artifact_id=artifact_id, offset_bytes=offset, limit_bytes=997)
        parts.append(page["content"])
        offset = page["next_offset_bytes"]
    assert json.loads("".join(parts)) == {"items": [raw]}
    assert read_result(service, "other", artifact_id=artifact_id) == read_result(
        service, "owned", artifact_id="art_" + "0" * 64,
    )
    service.chat_store.append("old", "t", "tool_result", "old preview", payload={
        "artifact_id": artifact_id, "preview_type": "json_default", "preview_version": 999,
    })
    assert read_result(service, "old", artifact_id=artifact_id, section="items")["code"] == "PREVIEW_VERSION_MISMATCH"
    assert read_result(service, "old", artifact_id=artifact_id, limit_bytes=4)["content"]

    store = service.artifact_store
    orphan = store.put("unreferenced")
    old_time = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()
    blob = next(store.root.glob(f"*/{orphan[4:]}.blob"))
    temp = blob.with_name(".tmp-dead.part")
    temp.write_bytes(b"orphan")
    for path in (blob, temp):
        os.utime(path, (old_time, old_time))
    assert build_artifact_store(root=store.root).cleanup_expired() == 0

    def unavailable():
        raise RuntimeError("database unavailable")

    assert build_artifact_store(root=store.root, providers={"chat_entry": unavailable}).cleanup_expired() == 0

    def refresh():
        assert store.put("unreferenced") == orphan
        return set()

    assert build_artifact_store(root=store.root, providers={"chat_entry": refresh}).cleanup_expired() == 1
    assert blob.exists() and not temp.exists()
    os.utime(blob, (old_time, old_time))
    protected_blob = next(store.root.glob(f"*/{artifact_id[4:]}.blob"))
    os.utime(protected_blob, (old_time, old_time))
    assert store.cleanup_expired() == 1
    assert not blob.exists() and protected_blob.exists()


def test_ordered_budget_persists_safe_projection_and_raw_readback(stack, monkeypatch):
    client, service, _, _ = stack
    monkeypatch.setenv("COPILOT_TURN_TOOL_OUTPUT_MAX_TOKENS", "600")
    from threading import Event

    second_completed = Event()

    def news(query, limit):
        if query == "earlier":
            assert second_completed.wait(4)
        else:
            second_completed.set()
        return {"items": [query * 250]}

    monkeypatch.setattr(service.toolbox, "get_market_news", news)
    model = ScriptedModel({"finish_reason": "tool_calls", "tool_calls": [
        tool_call("first", '{"query":"earlier"}'), tool_call("second", '{"query":"later"}'),
    ]})
    service.agent.chat_llm = model
    assert "done" in send(client, "budget", conversation_id="budget")
    assert "done" in send(client, "replay", conversation_id="budget")
    with service.database.connect() as conn:
        first, second = conn.execute(
            "SELECT * FROM chat_entry WHERE entry_type='tool_result' ORDER BY seq",
        ).fetchall()
    assert first["payload_json"]["tool_call_id"] == "first"
    projection = second["payload_json"]["model_content"]
    assert str(second["id"]) in projection and second["id"].version == 7
    assert "later" * 250 not in projection
    assert model.calls[1][0][-1]["content"] == next(msg["content"] for msg in model.calls[2][0]
                if msg.get("tool_call_id") == "second") == projection
    assert read_result(service, "budget", entry_id=str(second["id"]))["content"] == second["content"]


def test_history_dates_turn_dedup_and_isolation(stack, monkeypatch):
    from backend.copilot.mcp_server import ToolExecutionContext

    client, service, _, _ = stack
    service.agent.chat_llm = ScriptedModel({"content": "读书计划可以每周复盘"}, {"content": "散步"})
    store = service.chat_store
    store.now_fn = lambda: datetime(2026, 10, 31, 16, 10, tzinfo=timezone.utc)
    send(client, "周末的读书计划", conversation_id="journal")
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1")
    store.now_fn = lambda: datetime(2026, 12, 1, tzinfo=timezone.utc)
    epoch = send(client, "十二月想散步", conversation_id="journal")["agent_start"]["epoch_seq"]
    store.begin_turn("journal", "pending", "读书计划 pending", None, None)
    send(client, "别人的读书计划", conversation_id="other")
    context = ToolExecutionContext("journal", "pending", epoch)

    def search(**kwargs):
        result = service.toolbox.execute("search_chat_history", kwargs, context=context).data
        assert result["notice"]
        return result["items"]

    for kwargs in ({"query": "读书计划"}, {"start_date": "2026-11-01", "end_date": "2026-11-01"},
                   {"query": "读书", "start_date": "2026-11-01", "end_date": "2026-11-30"}):
        hit, = search(**kwargs)
        assert isinstance(hit["seq"], int) and hit["seq"] >= 1
        assert hit["day_date"] == "2026-11-01"
        assert hit["user_utterance"] == "周末的读书计划"
        assert hit["assistant_view"] == "读书计划可以每周复盘"
        assert hit["matched_role"] in {"user", "assistant"}
    for args in ({}, {"after_seq": 1, "before_seq": epoch}):
        history = service.toolbox.execute("read_chat_history", args, context=context).data
        assert history["notice"]
        assert all(item["seq"] < epoch for item in history["items"])
        assert {item["day_date"] for item in history["items"]} == {"2026-11-01"}


@pytest.mark.parametrize(("terminal", "extra", "ids", "code"), [
    ("length", {}, ("a", "b"), "TOOL_CALL_TRUNCATED"),
    ("aborted", {}, ("a", "b"), "TOOL_CALL_ABORTED_TERMINAL_STATE"),
    ("cancelled", {}, ("a", "b"), "TOOL_CALL_ABORTED_TERMINAL_STATE"),
    ("content_filter", {}, ("a", "b"), "TOOL_CALL_ABORTED_TERMINAL_STATE"),
    ("insufficient_system_resource", {}, ("a", "b"), "TOOL_CALL_ABORTED_TERMINAL_STATE"),
    (None, {}, ("a", "b"), "TOOL_CALL_MISSING_FINISH_REASON"),
    ("stop", {"stream_complete": False}, ("a", "b"), "TOOL_CALL_MISSING_FINISH_REASON"),
    ("tool_calls", {}, (None, "b"), "INVALID_TOOL_CALL_ID"),
    ("tool_calls", {}, ("a", "a"), "DUPLICATE_TOOL_CALL_ID"),
])
def test_bad_terminal_batches_never_execute_and_fuse(stack, monkeypatch, terminal, extra, ids, code):
    client, service, _, _ = stack
    executed = []
    monkeypatch.setattr(service.toolbox, "get_market_news", lambda *args: executed.append(args))
    response = {"finish_reason": terminal, "tool_calls": [tool_call(id_) for id_ in ids], **extra}
    model = service.agent.chat_llm = ScriptedModel(response, response)
    assert "done" in send(client, "recover")
    assert not executed and len(model.calls) == 3 and model.calls[-1][1] == []
    for messages, _ in model.calls[1:]:
        errors = [json.loads(msg["content"]) for msg in messages if msg["role"] == "tool"]
        assert len(errors) >= 2
        assert all(err["code"] == code and len(err["reason"]) <= 500 for err in errors)


def test_invalid_json_and_read_side_repairs_preserve_audit(stack, monkeypatch):
    client, service, _, _ = stack
    executed = []
    monkeypatch.setattr(service.toolbox, "get_market_news", lambda *args: executed.append(args))
    model = service.agent.chat_llm = ScriptedModel({"finish_reason": "stop", "tool_calls": [tool_call(arguments="[1]")]})
    assert "done" in send(client, "invalid")
    assert not executed
    assert model.calls[1][0][-2]["tool_calls"][0]["function"]["arguments"] == "{}"
    store = service.chat_store
    store.begin_turn("main", "old", "old", None, None)
    store.append("main", "old", "assistant_tool_call", payload={
        "tool_calls": [tool_call("dangling", "{bad")], "reasoning_content": "kept",
    })
    store.append("main", "old", "tool_result", "orphan", payload={"tool_name": "get_market_news", "tool_call_id": "orphan"})
    store.append("main", "old", "turn_failed")
    assert "done" in send(client, "replay")
    messages = model.calls[-1][0]
    assert not any(msg.get("tool_call_id") == "orphan" for msg in messages)
    index = next(i for i, msg in enumerate(messages) if msg.get("reasoning_content") == "kept")
    assert "DANGLING_TOOL_CALL" in messages[index + 1]["content"]
    with service.database.connect() as conn:
        rows = conn.execute("SELECT content, payload_json FROM chat_entry WHERE turn_id='old' ORDER BY seq").fetchall()
    assert rows[1]["payload_json"]["tool_calls"][0]["function"]["arguments"] == "{bad"
    assert rows[2]["content"] == "orphan"


def test_append_only_prefix_then_calibrated_emergency_mask(stack, monkeypatch):
    from backend.copilot.chat_store import input_tokens

    client, service, _, _ = stack
    monkeypatch.setattr(service.toolbox, "get_market_news", lambda *args: {"items": ["data " * 900]})
    response = {"finish_reason": "tool_calls", "reasoning_content": "reason", "tool_calls": [tool_call()]}
    model = service.agent.chat_llm = ScriptedModel(
        *(reply for _ in range(25) for reply in (response, {"content": "Done"})),
        {"content": "Calibration", "usage": {"prompt_tokens": 900000}},
    )
    for i in range(25):
        assert "done" in send(client, f"test {i}")
        if i:
            old = model.calls[2 * i - 1][0]
            assert model.calls[2 * i][0][:len(old)] == old
    assert "done" in send(client, "learn calibration")
    full_messages, tools = model.calls[-1]
    static = input_tokens(full_messages, tools)
    limit = static * 2 + 6144
    monkeypatch.setenv("COPILOT_MODEL_CONTEXT_LIMIT", str(limit))
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "1000000")
    assert "done" in send(client, "requires masking")
    messages, active = model.calls[-1]
    assert input_tokens(messages, active) * 2.5 + 6144 <= limit * 0.75
    assert sum(bool(msg.get("tool_calls")) for msg in messages) == 25
    assert any(json.loads(msg["content"]).get("status") == "folded"
               for msg in messages if msg["role"] == "tool")
    assert "done" in send(client, "replay the masked projection")
    assert model.calls[-1][0][:len(messages)] == messages
    for i, msg in enumerate(messages):
        if msg.get("tool_calls"):
            assert msg["reasoning_content"] == "reason"
            assert messages[i + 1]["tool_call_id"] == msg["tool_calls"][0]["id"]
    with service.database.connect() as conn:
        rows = conn.execute(
            "SELECT entry_type, content, payload_json FROM chat_entry ORDER BY seq",
        ).fetchall()
    assert any(r["entry_type"] == "mask_cursor" for r in rows)
    assert any(r["payload_json"].get("token_calibration") == 2.5 for r in rows)
    assert sum(r["entry_type"] == "tool_result" and "data " * 900 in r["content"] for r in rows) == 25

def test_deepseek_sse_eof_recovers_real_sdk_tool_batch(stack, monkeypatch):
    import httpx

    from backend.copilot.agent import _DeepSeekChatClient

    client, service, _, _ = stack
    executed = []
    requests = []
    monkeypatch.setenv("RESEARCH_DEEPSEEK_API_KEY", "fixture")
    monkeypatch.setattr(service.toolbox, "get_market_news", lambda *args: executed.append(args))

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        call = {"index": 0, **tool_call()}
        choices = ([{"index": 0, "delta": {"tool_calls": [call]}, "finish_reason": None}]
                   if len(requests) == 1 else
                   [{"index": 0, "delta": {"content": "Recovered"}, "finish_reason": "stop"}])
        frame = {"id": "fixture", "created": 1, "object": "chat.completion.chunk",
                 "model": "fixture", "choices": choices}
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text=f"data: {json.dumps(frame)}\n\n")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        service.agent.chat_llm = _DeepSeekChatClient(http_client=http_client)
        assert "done" in send(client, "SSE EOF")
    assert len(requests) == 2 and not executed
    assert json.loads(requests[1]["messages"][-1]["content"])["code"] == "TOOL_CALL_MISSING_FINISH_REASON"


def test_previewer_formats_and_tiny_utf8_pages():
    from backend.copilot.artifacts import PREVIEWERS, paginate_utf8, preview_output

    artifact_id = "art_" + "a" * 64
    financial = json.dumps({"symbol": "600519.SH", "metrics": [
        {"report_period": "2026-09-30", "revenue": "100"},
    ]})
    preview, meta = preview_output(financial, "get_financial_metrics", artifact_id)
    assert meta == {"preview_type": "financial_metrics", "preview_version": 1}
    assert json.loads(preview) == {
        "artifact_id": artifact_id, "symbol": "600519.SH", "report_period": "2026-09-30",
        "sections": ["symbol", "metrics"], "key_metrics": {"revenue": "100"},
    }
    markdown = "# 摘要\n关键内容\n## 明细\n内容🚀"
    preview, meta = preview_output(markdown, "search_announcements", artifact_id)
    assert meta == {"preview_type": "markdown_default", "preview_version": 1}
    assert json.loads(preview.splitlines()[0])["sections"] == ["摘要", "明细"]
    assert PREVIEWERS["markdown_default"].section(markdown, "明细") == "## 明细\n内容🚀"
    first = paginate_utf8("🚀中".encode(), 0, 1)
    assert first["content"] == "🚀" and first["next_offset_bytes"] == 4
    assert paginate_utf8("🚀中".encode(), 1, 1)["content"] == "中"
