"""PG16 integration tests for isolated, restartable LangGraph state."""

import asyncio
import json
from datetime import date

import pytest
import test_copilot_wave4c_schema as wave
from test_copilot_wave3a_chat import make_agent, parse
from test_copilot_wave4c_schema import (
    EXPECTED_CORE_TABLES,
    _insert_bars,
    _query_schema_tables,
)

from backend.copilot import research_graph
from backend.copilot.service import CopilotService

env_stack = wave.env_stack


def config(thread):
    return {"configurable": {"thread_id": thread}}


def test_schema(env_stack):
    _, service = env_stack
    service.ready()
    saver = service.checkpointer
    saver.setup()
    with service.database.connect() as conn:
        assert _query_schema_tables(conn) - {"copilot_schema_migration"} == EXPECTED_CORE_TABLES
        assert saver.schema == conn.execute("SELECT current_schema() AS s").fetchone()["s"] + "_ckpt"
    with saver.pool.connection() as conn:
        assert _query_schema_tables(conn) == {
            "checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations",
        }


def test_chat_checkpoint_and_cleanup(env_stack):
    _, service = env_stack
    service.ready()

    class Model:
        async def achat_stream(self, messages, tools):
            if messages[-1]["role"] == "tool":
                for text in ["逐", "字"]:
                    yield {"type": "delta", "delta": text}
                yield {"type": "done", "content": "逐字"}
            else:
                yield {"type": "done", "finish_reason": "tool_calls", "tool_calls": [
                    {"id": "a", "name": "search_symbol", "arguments": {"query": "300750"}},
                ]}

    service.agent.chat_llm = Model()
    saver = service.checkpointer

    async def run():
        stream = service.agent.astream_chat("查宁德时代")
        tokens = []
        async for frame in stream:
            event, data = parse(frame)
            if event == "token":
                tokens.append(data["delta"])
            if event == "done":
                tid = data["run_id"]
                cfg = config("chat:" + tid)
                history = [item async for item in saver.alist(cfg)]
                assert len(history) >= 4
                for item in history:
                    json.dumps(item.checkpoint["channel_values"], allow_nan=False)
                state = (await service.agent.graph.aget_state(cfg)).values
                assert state["tool_calls_count"] == 1 and len(state["call_fingerprints"]) == 1
                assert state["turn_usage"]["prompt_tokens"] > 0
                assert state["remaining_tool_budget"] < 16000
        assert tokens == ["逐", "字"]
        assert await saver.aget_tuple(cfg) is None
        return tid

    tid = asyncio.run(run())
    with service.database.connect() as conn:
        rows = conn.execute("SELECT entry_type FROM chat_entry WHERE turn_id=%s ORDER BY seq", (tid,))
        assert [row["entry_type"] for row in rows] == [
            "user_message", "assistant_tool_call", "tool_result", "assistant_final",
        ]


def test_resume_after_gather(env_stack, monkeypatch):
    client, service = env_stack
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)
    service.ready()
    _insert_bars(service, "300750.SZ", latest_day=date(2026, 12, 15), pct_chg="2.10", latest_vol=1200, prior_vol=1000)
    response = client.post("/api/copilot/research/start", json={
        "symbol": "300750", "objective": "核验行情走势", "questions": ["近期行情与估值走势"],
        "depth": "quick", "scope": ["get_market_snapshot"],
    })
    assert response.status_code == 202, response.text
    task = service.tasks.claim()
    cfg = config("research:" + str(task["id"]))
    stages = []
    snapshot = research_graph._snapshot

    def crash(ctx, stage, progress):
        stages.append(stage)
        if stage == "reflect" and stages.count(stage) == 1:
            raise RuntimeError("simulated crash")
        return snapshot(ctx, stage, progress)

    monkeypatch.setattr(research_graph, "_snapshot", crash)
    with pytest.raises(RuntimeError, match="simulated crash"):
        service.research.execute(task)
    saved = service.research.graph.get_state(cfg)
    assert saved.next == ("reflect",)
    assert saved.values["completed"] and saved.values["steps_left"] == 2
    json.dumps(saved.values, allow_nan=False)

    restarted = CopilotService(service.database.url)
    try:
        restarted.ready()
        restarted.tasks.recover()
        with restarted.database.connect() as conn:
            conn.execute("UPDATE background_task SET next_retry_at=now() WHERE id=%s", (task["id"],))
        reclaimed = restarted.tasks.claim()
        assert reclaimed["id"] == task["id"] and reclaimed["lease_epoch"] > task["lease_epoch"]
        restarted.research.execute(reclaimed)
        restarted.research.execute(reclaimed)
        assert stages == ["gather", "reflect", "reflect", "report"]
        final = restarted.research.graph.get_state(cfg)
        assert not final.next
        json.dumps(final.values, allow_nan=False)
        with restarted.database.connect() as conn:
            row = conn.execute("SELECT status, steps_json, published_report_id FROM background_task WHERE id=%s",
                               (task["id"],)).fetchone()
            assert row["status"] == "succeeded" and len(row["steps_json"]) == 1
            reports = conn.execute("SELECT id FROM research_report WHERE task_id=%s", (task["id"],)).fetchall()
            assert reports == [{"id": row["published_report_id"]}]
    finally:
        restarted.close()

def test_cancelled_stream_is_deleted(env_stack):
    _, service = env_stack

    class Model:
        async def achat_stream(self, messages, tools):
            yield {"type": "delta", "delta": "未完成"}
            await asyncio.Event().wait()

    service.agent.chat_llm = Model()

    async def run():
        stream = service.agent.astream_chat("中途断开")
        _, start = parse(await anext(stream))
        cfg = config("chat:" + start["run_id"])
        assert parse(await anext(stream))[0] == "token"
        await stream.aclose()
        assert await service.checkpointer.aget_tuple(cfg) is None

    asyncio.run(asyncio.wait_for(run(), 10))


def test_comparison_by_name_keeps_second_symbol():
    class Model:
        def chat_stream(self, messages, tools):
            if messages[-1]["role"] == "tool":
                yield {"type": "done", "content": "对比"}
            else:
                yield {"type": "done", "finish_reason": "tool_calls", "tool_calls": [
                    {"id": code[:6], "name": "get_market_snapshot", "arguments": {"symbol": code}}
                    for code in ("300750.SZ", "002594.SZ")
                ]}

    agent, _ = make_agent(Model())
    agent.toolbox.get_market_snapshot = lambda symbol, days: {
        "symbol": symbol, "latest_bar": {"trade_date": "2025-03-03"}, "bars_count": days,
    }
    events = dict(parse(frame) for frame in agent.stream_chat("比较宁德时代与比亚迪", symbol="300750.SZ"))
    assert events["done"]["evidence_count"] == 2
