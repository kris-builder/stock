"""Offline contract tests for the compiled graph and real SSE boundaries."""

import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.copilot.agent import CopilotAgent
from backend.copilot.api import ChatStreamingResponse, ChatStreamRequest
from backend.copilot.chat_store import ChatTurn
from backend.copilot.deadline import deadline_monotonic, deadline_scope
from backend.copilot.mcp_server import (
    CopilotToolbox,
    ToolExecutionContext,
    ToolExecutionResult,
)
from backend.copilot.research import Research
from backend.copilot.runs import Control
from backend.copilot.tool_registry import TOOL_REGISTRY, WRITE_TOOLS


def make_agent(model):
    local = {}
    finals = []

    def begin(owner, conversation, message, symbol, request):
        run = str(uuid4())
        local[run] = Control()
        return ChatTurn(
            conversation,
            run,
            0,
            False,
            [{"role": "user", "content": message}],
            owner_id=owner,
        )

    def finalize(turn, entry):
        finals.append(entry)
        local.pop(turn.turn_id).done.set()
        return entry.entry_type == "assistant_final"

    runs = SimpleNamespace(
        local=local, begin_turn_with_lease=begin, finalize_chat_run=finalize
    )
    service = SimpleNamespace(ready=Mock(), runs=runs, schedule_dreaming=Mock())
    store = Mock()
    store.apply_emergency_mask.side_effect = lambda turn, messages, *args: (messages, 0)
    store.allocate_entry_id.side_effect = uuid4
    store.append_batch.return_value = 1
    store.masked_content.return_value = None
    return CopilotAgent(CopilotToolbox(service), store, chat_llm=model), finals


def parse(frame):
    name, data = frame.strip().splitlines()
    return name.removeprefix("event: "), json.loads(data.removeprefix("data: "))


def test_live_tokens_reuse_graph_and_keep_model_text():
    gate = asyncio.Event()
    chunks = ["成本上升导致", "利润下降，因此", "不能据此建议买入。"]

    class Model:
        async def achat_stream(self, messages, tools):
            assert len(tools) == len(TOOL_REGISTRY)
            yield {"type": "delta", "delta": chunks[0]}
            await gate.wait()
            for chunk in chunks[1:]:
                yield {"type": "delta", "delta": chunk}
            yield {"type": "done", "content": "".join(chunks), "finish_reason": "stop"}

    agent, finals = make_agent(Model())
    graph = agent.graph
    assert set(graph.get_graph().nodes) == {"__start__", "agent", "tools", "__end__"}

    async def run():
        for prompt in ("帮我研究一只股票", "你好"):
            gate.clear()
            stream = agent.astream_chat(prompt)
            assert parse(await anext(stream))[0] == "agent_start"
            assert parse(await asyncio.wait_for(anext(stream), 2)) == (
                "token",
                {"delta": chunks[0]},
            )
            assert not gate.is_set()
            gate.set()
            events = [parse(frame) async for frame in stream]
            assert [name for name, _ in events] == ["token", "token", "card", "done"]
            assert [
                data["delta"] for name, data in events if name == "token"
            ] == chunks[1:]
            assert "facts" not in dict(events)["card"]
            assert agent.graph is graph

    asyncio.run(run())
    assert [entry.content for entry in finals] == ["".join(chunks)] * 2


def test_long_message_and_limits():
    assert len(ChatStreamRequest(message="文" * 20000).message) == 20000
    for invalid in ("文" * 20001, " ", "x\x00"):
        with pytest.raises(ValidationError):
            ChatStreamRequest(message=invalid)


def test_parallel_reads_keep_deadline_and_order_while_streaming_tool_end():
    gate = threading.Event()
    barrier = threading.Barrier(2, timeout=3)
    observed = {}
    order = []

    class Model:
        def chat(self, messages, tools):
            if messages[-1]["role"] == "tool":
                order.extend(m["tool_call_id"] for m in messages if m["role"] == "tool")
                return {"content": "完成"}
            return {
                "finish_reason": "tool_calls",
                "tool_calls": [
                    {
                        "id": query,
                        "name": "search_symbol",
                        "arguments": {"query": query},
                    }
                    for query in ("slow", "fast")
                ],
            }

    def execute(name, args):
        query = args["query"]
        observed[query] = deadline_monotonic.get()
        barrier.wait()
        if query == "slow":
            assert gate.wait(3)
        return ToolExecutionResult({}, "{}", None, None)

    agent, _ = make_agent(Model())
    agent.toolbox.execute = execute
    ends = []
    with deadline_scope(30):
        limit = deadline_monotonic.get()
        for frame in agent.stream_chat("查询"):
            event, data = parse(frame)
            if event == "tool_end":
                assert data["status"] == "ok"
                ends.append(data["tool_call_id"])
                gate.set()
    assert observed == {"slow": limit, "fast": limit}
    assert ends == ["fast", "slow"]
    assert order == ["slow", "fast"]


def test_research_schema_and_dispatch():
    names = {name for name, tool in TOOL_REGISTRY.items() if tool.group == "research"}
    assert names == {
        "start_stock_research",
        "get_research_status",
        "read_research_report",
    }
    assert names & WRITE_TOOLS == {"start_stock_research"}
    research = object.__new__(Research)
    research.write = Mock(return_value={"status": "needs_confirmation"})
    research.list = Mock(return_value={"items": []})
    research.read = Mock(return_value={"task_id": "t", "status": "running"})
    research.report_page = Mock(return_value={"summary": "摘要"})
    toolbox = CopilotToolbox(SimpleNamespace(research=research))
    ctx = ToolExecutionContext("c", "turn", 1, "owner", "id")

    def call(name, **args):
        return toolbox.execute(name, args, context=ctx).data

    for parent in (None, "r"):
        call(
            "start_stock_research",
            symbol="600519.SH",
            objective="产能",
            parent_report_id=parent,
        )
        owner, action, target, data, key = research.write.call_args.args
        assert (owner, action, target) == (
            "owner",
            "continue" if parent else "create",
            parent,
        )
        assert data["depth"] == "quick" and key.startswith("~call~:")
        assert research.write.call_args.kwargs["context"] == ctx
    assert call("get_research_status", task_id="t")["status"] == "running"
    research.read.assert_called_once_with("owner", "tasks", "t")
    call("get_research_status", symbol="600519.SH", status="running")
    research.list.assert_called_with(
        "owner", "tasks", 10, 1, symbol="600519.SH", status="running"
    )
    call("get_research_status", kind="reports", from_date="2025-01-01", page=2)
    research.list.assert_called_with("owner", "reports", 10, 2, from_date="2025-01-01")
    assert (
        call("read_research_report", report_id="r", section="summary")["summary"]
        == "摘要"
    )
    research.report_page.assert_called_once_with(
        "owner", report_id="r", section="summary", page=1, page_size=5
    )


def test_web_search_card_has_independent_citations():
    class Model:
        def chat_stream(self, messages, tools):
            if messages[-1]["role"] == "tool":
                yield {"type": "delta", "delta": "分析"}
                yield {"type": "done", "content": "分析"}
            else:
                yield {
                    "type": "done",
                    "finish_reason": "tool_calls",
                    "tool_calls": [
                        {
                            "id": "search",
                            "name": "web_search",
                            "arguments": {"query": "产能"},
                        }
                    ],
                }

    agent, finals = make_agent(Model())
    items = [
        {
            "title": f"新闻{i}",
            "excerpt": "文" * 500,
            "source_name": "example.org",
            "source_url": f"https://example.org/{i}",
            "published_at": "2025-02-01T12:00:00+08:00",
        }
        for i in range(12)
    ]
    agent.toolbox.web_search = lambda **kw: {"items": items, "status": "OK"}
    events = dict(parse(frame) for frame in agent.stream_chat("查询产能"))
    card = events["card"]
    assert card == finals[0].payload["card"]
    assert events["done"]["evidence_count"] == len(card["citations"]) == 10
    assert "facts" not in card and "headline" not in card
    assert card["citations"][0] == {k: v for k, v in items[0].items() if k != "excerpt"}
    assert finals[0].content == "分析"


@pytest.mark.parametrize("disconnect", [True, False])
def test_cancel_closes_stalled_model_and_finalizes_once(disconnect):
    closed = asyncio.Event()

    class Model:
        async def achat_stream(self, messages, tools):
            try:
                yield {"type": "delta", "delta": "已开始"}
                await asyncio.Event().wait()
            finally:
                closed.set()

    agent, finals = make_agent(Model())

    async def run():
        stream = agent.astream_chat("说明")
        _, start = parse(await anext(stream))
        control = agent.toolbox.service.runs.local[start["run_id"]]
        assert parse(await anext(stream))[0] == "token"
        if disconnect:
            await stream.aclose()
        else:
            await asyncio.to_thread(control.cancel)
            assert parse(await anext(stream)) == (
                "error",
                {"code": "RUN_CANCELLED", "turn_id": start["run_id"]},
            )
            await stream.aclose()
        await closed.wait()
        assert control.fragments == ["已开始"]

    asyncio.run(asyncio.wait_for(run(), 3))
    assert len(finals) == 1 and finals[0].entry_type == "turn_failed"
    assert finals[0].payload["error"] == (
        "stream_closed" if disconnect else "RUN_CANCELLED"
    )


def test_disconnect_before_headers_releases_prefetched_lease():
    from starlette.requests import ClientDisconnect

    agent, finals = make_agent(None)

    async def reject(message):
        raise OSError("disconnected")

    async def run():
        stream = agent.astream_chat("消息")
        response = ChatStreamingResponse(stream, await anext(stream))
        with pytest.raises(ClientDisconnect):
            await response(
                {"type": "http", "asgi": {"spec_version": "2.4"}}, None, reject
            )

    asyncio.run(run())
    assert len(finals) == 1 and finals[0].payload["error"] == "stream_closed"


def test_asgi_disconnect_during_stream_stops_upstream():
    token_sent = asyncio.Event()
    closed = asyncio.Event()

    class Model:
        async def achat_stream(self, messages, tools):
            try:
                yield {"type": "delta", "delta": "实时"}
                await asyncio.Event().wait()
            finally:
                closed.set()

    async def send(message):
        if message.get("body", b"").startswith(b"event: token"):
            token_sent.set()

    async def receive():
        await token_sent.wait()
        return {"type": "http.disconnect"}

    agent, finals = make_agent(Model())

    async def run():
        stream = agent.astream_chat("实时查询")
        response = ChatStreamingResponse(stream, await anext(stream))
        await response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send)
        await closed.wait()

    asyncio.run(asyncio.wait_for(run(), 3))
    assert len(finals) == 1 and finals[0].payload["error"] == "stream_closed"


def test_async_sdk_stream_assembles_tool_calls_and_keeps_reasoning_private(monkeypatch):
    import httpx
    import openai

    from backend.copilot.agent import _DeepSeekChatClient

    requests = []

    async def respond(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            deltas = [
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "lookup",
                            "type": "function",
                            "function": {
                                "name": "search_symbol",
                                "arguments": '{"query":',
                            },
                        }
                    ]
                },
                {"tool_calls": [{"index": 0, "function": {"arguments": '"600519"}'}}]},
            ]
            finish = "tool_calls"
        else:
            deltas = [
                {"reasoning_content": "internal"},
                {"content": "第一"},
                {"content": "第二"},
            ]
            finish = "stop"
        frames = []
        for index, delta in enumerate(deltas):
            chunk = {
                "id": "a",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "test",
                "choices": [
                    {
                        "index": 0,
                        "delta": delta,
                        "finish_reason": finish if index == len(deltas) - 1 else None,
                    }
                ],
            }
            frames.append("data: " + json.dumps(chunk))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="\n\n".join([*frames, "data: [DONE]", ""]),
        )

    def client(**kwargs):
        return factory(
            **kwargs,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        )

    factory = openai.AsyncOpenAI
    monkeypatch.setattr(openai, "AsyncOpenAI", client)
    monkeypatch.setenv("RESEARCH_DEEPSEEK_API_KEY", "fixture")
    monkeypatch.setenv("RESEARCH_DEEPSEEK_BASE_URL", "https://example.test")
    agent, finals = make_agent(_DeepSeekChatClient())
    agent.toolbox.search_symbol = Mock(return_value={"items": []})
    events = [parse(frame) for frame in agent.stream_chat("查询 600519")]
    assert [data["delta"] for name, data in events if name == "token"] == [
        "第一",
        "第二",
    ]
    assert len(requests) == 2 and all(request["stream"] for request in requests)
    assert requests[1]["messages"][-1]["tool_call_id"] == "lookup"
    agent.toolbox.search_symbol.assert_called_once_with("600519", 10)
    assert (
        finals[0].content == "第一第二"
        and finals[0].payload["reasoning_content"] == "internal"
    )
