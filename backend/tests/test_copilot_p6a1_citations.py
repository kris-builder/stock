"""Offline chat citation contracts."""

import pytest
from test_copilot_wave3a_chat import make_agent, parse

from backend.copilot.agent import (
    AgentState,
    CopilotAgent,
    _extract_symbol_from_text,
    _extract_symbols_from_text,
)

REF = {"title": "年报", "published_at": "2025-03-01", "source_name": "巨潮", "source_url": "https://example.org/a"}


@pytest.mark.parametrize(("tool", "data"), [
    ("web_search", {"items": [REF, REF, dict(REF, published_at="bad"), dict(REF, published_at="2999-01-01")]}),
    ("get_financial_metrics", {"citation": dict(REF, published_precision="date_only")}),
    ("read_research_report", {"as_of": "2025-04-01", "evidence_refs": [REF, dict(REF, published_at="2025-05-01")]}),
])
def test_public_fields(tool, data):
    refs = []
    CopilotAgent._collect_citations(tool, data, refs)
    assert refs == [REF]


def test_etf():
    refs = []
    CopilotAgent._collect_citations("get_financial_metrics", {
        "asset_type": "etf", "symbol": "510300.SH", "source_url": REF["source_url"], "as_of": "2025-03-01",
    }, refs)
    assert refs[0]["source_url"] == REF["source_url"]
    assert "510300.SH" in refs[0]["title"]


def test_comparison_sse():
    assert "evidence" not in AgentState.__annotations__
    prompt = "300750.sz vs 002594.SZ，比较 300750"
    symbols = ["300750.SZ", "002594.SZ"]
    assert _extract_symbols_from_text(prompt) == symbols
    assert _extract_symbol_from_text(prompt) == symbols[0]

    class Model:
        def chat_stream(self, messages, tools):
            if messages[-1]["role"] == "tool":
                yield {"type": "delta", "delta": "比较"}
                yield {"type": "done", "content": "比较"}
            else:
                yield {"type": "done", "finish_reason": "tool_calls", "tool_calls": [
                    {"id": str(i), "name": "get_market_snapshot", "arguments": {"symbol": symbol, "days": 30}}
                    for i, symbol in enumerate(symbols)
                ]}

    agent, _ = make_agent(Model())
    agent.toolbox.get_market_snapshot = lambda symbol, days: {
        "symbol": symbol, "latest_bar": {"trade_date": "2025-03-03"}, "bars_count": days, "source": "行情",
    }
    events = dict(parse(frame) for frame in agent.stream_chat(prompt))
    card = events["card"]
    assert set(card) == {"citations", "disclaimer", "follow_ups"}
    assert [ref["title"] for ref in card["citations"]] == [f"{symbol} 日线" for symbol in symbols]
    assert events["done"]["evidence_count"] == 2
