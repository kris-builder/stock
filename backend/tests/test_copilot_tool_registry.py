import json

import pytest
from pydantic import BaseModel

from backend.copilot import deadline, pdf_worker, research_tools, tool_registry
from backend.copilot.guardrails import (
    ToolCallGuardrail,
    _validate_tool_args,
    truncate_middle_utf8,
)
from backend.copilot.mcp_server import CopilotToolbox
from backend.copilot.tool_registry import TOOL_REGISTRY, validate_tool_args

EXAMPLES = {
    "search_symbol": {"query": "茅台"},
    "get_market_snapshot": {"symbol": "600519"},
    "get_financial_metrics": {"symbol": "512890.SH"},
    "search_announcements": {"symbol": "000001", "query": "年报"},
    "get_watchlist_brief": {},
    "get_market_news": {},
    "web_search": {"query": "宁德时代海外产能"},
    "read_cached_output": {"entry_id": "entry"},
    "search_chat_history": {"start_date": "2024-02-29"},
    "read_chat_history": {},
    "memory_search": {},
    "memory_write": {"kind": "episode", "content": "记录"},
    "memory_update": {"memory_id": "m", "expected_version": 1, "content": "修订"},
    "memory_forget": {"memory_id": "m", "expected_version": 1},
    "update_watchlist_alert": {"symbol": "600519", "watch_focus": "关注现金流", "alert_enabled": True},
    "start_stock_research": {"symbol": "600519.SH", "objective": "分析收入"},
    "get_research_status": {},
    "read_research_report": {"report_id": "r"},
}


def test_schema_labels_and_permissions():
    schemas = tool_registry.export_openai_tool_schemas()
    assert len(schemas) == 18
    assert CopilotToolbox(None).openai_tool_schemas() == schemas
    assert json.loads(json.dumps(schemas)) == schemas
    assert [s["function"]["name"] for s in schemas] == list(TOOL_REGISTRY)
    assert EXAMPLES.keys() == tool_registry.ALLOWED_TOOLS == tool_registry.TOOL_LABELS.keys()
    for schema in schemas:
        assert schema["type"] == "function"
        function = schema["function"]
        tool = TOOL_REGISTRY[function["name"]]
        assert issubclass(tool.model, BaseModel)
        assert tool.label == tool_registry.TOOL_LABELS[function["name"]]
        assert tool.label.startswith("正在") and function["description"]
        assert function["parameters"] == tool.model.model_json_schema()
        assert function["parameters"]["additionalProperties"] is False
    assert tool_registry.MEMORY_WRITE_TOOLS == {"memory_write", "memory_update", "memory_forget"}
    assert tool_registry.MEMORY_TOOLS == tool_registry.MEMORY_WRITE_TOOLS | {"memory_search"}
    assert tool_registry.WRITE_TOOLS == {
        *tool_registry.MEMORY_WRITE_TOOLS, *research_tools.WRITE, "update_watchlist_alert"
    }
    assert tool_registry.READ_ONLY_TOOLS == EXAMPLES.keys() - tool_registry.WRITE_TOOLS
    assert tool_registry.HISTORY_TOOLS == {"read_cached_output", "search_chat_history", "read_chat_history"}
    assert tool_registry.PERSONAL_TOOLS == {
        *tool_registry.WRITE_TOOLS, *research_tools.READ, "memory_search"
    }


@pytest.mark.parametrize("name", EXAMPLES)
def test_validated_arguments_can_be_reused_and_forbid_extra_fields(name):
    args = EXAMPLES[name]
    validated = _validate_tool_args(name, args)
    assert validate_tool_args(name, validated) == validated
    with pytest.raises(ValueError):
        validate_tool_args(name, {**args, "owner_id": "forged"})


def test_memory_history_is_opt_in():
    assert validate_tool_args("memory_search", {})["include_historical"] is False
    assert validate_tool_args("memory_search", {"include_historical": True})["include_historical"] is True


def test_normalized_values_defaults_and_omissions():
    assert validate_tool_args("get_market_snapshot", {"symbol": " 600519.sh ", "days": None}) == {
        "symbol": "600519.SH", "days": 30
    }
    assert validate_tool_args("get_financial_metrics", {"symbol": "000001", "year": "  "}) == {
        "symbol": "000001.SZ", "periods": 4, "year": None
    }
    assert validate_tool_args("search_chat_history", {"query": "  ", "end_date": " 2024-02-29 "}) == {
        "query": None, "start_date": None, "end_date": "2024-02-29", "limit": 10
    }
    assert validate_tool_args("update_watchlist_alert", {"symbol": " 600519 ", "alert_enabled": True}) == {
        "symbol": "600519.SH", "alert_enabled": True
    }
    assert validate_tool_args("start_stock_research", EXAMPLES["start_stock_research"]) == {
        **EXAMPLES["start_stock_research"], "depth": "quick", "force_refresh": False
    }


@pytest.mark.parametrize(("name", "changes"), [
    ("get_market_snapshot", {"symbol": "600519.SZ"}),
    ("get_market_snapshot", {"symbol": "ABC"}),
    ("search_symbol", {"limit": True}),
    ("search_symbol", {"query": "a\x00b"}),
    ("search_symbol", {"query": "  "}),
    ("get_financial_metrics", {"year": "2025"}),
    ("get_financial_metrics", {"periods": 21}),
    ("search_announcements", {"start_date": "2025-01-01", "end_date": "2024-12-31"}),
    ("search_announcements", {"top_k": False}),
    ("get_watchlist_brief", {"trade_date": "20240229"}),
    ("get_watchlist_brief", {"trade_date": "2023-02-29"}),
    ("get_market_news", {"limit": 26}),
    ("read_cached_output", {"entry_id": None}),
    ("read_cached_output", {"artifact_id": "a"}),
    ("read_cached_output", {"offset_bytes": -1}),
    ("search_chat_history", {"start_date": None, "query": " "}),
    ("search_chat_history", {"end_date": "2024-02-28"}),
    ("read_chat_history", {"before_seq": False}),
    ("read_chat_history", {"start_seq": 10, "end_seq": 5}),
    ("memory_search", {"kind": "unknown"}),
    ("memory_search", {"kind": "daily"}),
    ("memory_write", {"basis": "guessed"}),
    ("memory_update", {"expected_version": True}),
    ("memory_forget", {"memory_id": "a" * 37}),
    ("update_watchlist_alert", {"symbol": "INVALID"}),
    ("update_watchlist_alert", {"watch_focus": None, "alert_enabled": None}),
    ("update_watchlist_alert", {"alert_enabled": "yes"}),
    ("get_research_status", {"page": True}),
    ("get_research_status", {"kind": "reports", "from_date": "2025-02-29"}),
    ("get_research_status", {"kind": "plans"}),
    ("start_stock_research", {"scope": ["unknown"]}),
    ("start_stock_research", {"parent_report_id": 42}),
    ("read_research_report", {"page_size": 21}),
    ("start_stock_research", {"force_refresh": 1}),
])
def test_rejected_arguments(name, changes):
    with pytest.raises((TypeError, ValueError)):
        validate_tool_args(name, {**EXAMPLES[name], **changes})


def test_guardrail_counts_and_canonical_fingerprints():
    guard = ToolCallGuardrail(max_calls_per_turn=3)
    assert guard.check("1", "get_market_snapshot", {"symbol": "600519"}).allowed
    assert guard.check("2", "get_market_snapshot", {"symbol": "600519.sh", "days": 30}).allowed
    assert guard.consume_loop_warning() and guard.consume_loop_warning() is None
    blocked = guard.check("3", "get_market_snapshot", {"symbol": "600519.SH"})
    assert not blocked.allowed and guard.loop_hard_stopped and guard.calls_exhausted
    assert json.loads(blocked.tool_message["content"])["code"] == "TOOL_CALL_BLOCKED"
    assert "max_calls_per_turn" in guard.check("4", "get_watchlist_brief", {}).reason
    guard.reset()
    assert guard.check("5", "get_watchlist_brief", {}).allowed
    assert not guard.check("6", "unknown", {}).allowed
    assert not guard.check("7", "search_symbol", []).allowed


def test_policy_and_utf8_budget():
    def deny(name, args):
        raise PermissionError("denied")

    assert not ToolCallGuardrail(policy_hook=deny).check("1", "get_watchlist_brief", {}).allowed
    text = "首" + "🙂" * 500 + "尾"
    truncated = truncate_middle_utf8(text, 256)
    assert truncated.startswith("首") and truncated.endswith("尾")
    assert "truncated" in truncated and len(truncated.encode()) <= 256


@pytest.mark.parametrize(("tier", "default"), [("turn", 180), ("external", 15), ("pdf", 60)])
def test_timeout_tiers(monkeypatch, tier, default):
    key = f"COPILOT_TIMEOUT_{tier.upper()}_SECONDS"
    monkeypatch.delenv(key, raising=False)
    assert deadline.timeout_for(tier) == default
    monkeypatch.setenv(key, "3.25")
    assert deadline.timeout_for(tier) == 3.25
    for invalid in ("0", "-1", "nan", "inf", "invalid"):
        monkeypatch.setenv(key, invalid)
        assert deadline.timeout_for(tier) == default


def test_deadline_scope_tightens_and_restores_on_error(monkeypatch):
    monkeypatch.setattr(deadline, "monotonic", lambda: 100)
    previous = deadline.deadline_monotonic.get()
    with deadline.deadline_scope(10):
        with deadline.deadline_scope(20):
            assert deadline.remaining(30) == 10
            assert deadline.remaining(2) == 2
        with pytest.raises(TimeoutError), deadline.deadline_scope(1):
            assert deadline.remaining(30) == 1
            monkeypatch.setattr(deadline, "monotonic", lambda: 101)
            deadline.remaining(30)
        assert deadline.remaining(30) == 9
    assert deadline.deadline_monotonic.get() == previous


def test_pdf_uses_smaller_of_tier_and_parent(monkeypatch):
    from subprocess import CompletedProcess

    observed = []

    def fake_run(cmd, **kwargs):
        observed.append(kwargs["timeout"])
        return CompletedProcess(cmd, 0, stdout=b"[]")

    monkeypatch.setattr(deadline, "monotonic", lambda: 100)
    monkeypatch.setenv("COPILOT_TIMEOUT_PDF_SECONDS", "6")
    monkeypatch.setattr(pdf_worker.subprocess, "run", fake_run)
    pdf_worker.extract(b"pdf", None)
    with deadline.deadline_scope(2):
        pdf_worker.extract(b"pdf", None)
    assert observed == [6, 2]


def test_turn_deadline_isolated_across_yields_and_cross_context_close(monkeypatch):
    from contextvars import Context

    monkeypatch.setattr(deadline, "monotonic", lambda: 100)
    monkeypatch.setenv("COPILOT_TIMEOUT_TURN_SECONDS", "8")
    closed = []

    @deadline.turn_deadline
    def events():
        try:
            yield deadline.remaining(60)
            yield deadline.remaining(60)
        finally:
            closed.append(deadline.deadline_monotonic.get())

    first, second = Context(), Context()
    stream = events()
    assert first.run(next, stream) == 8
    assert first.run(deadline.deadline_monotonic.get) == float("inf")
    monkeypatch.setattr(deadline, "monotonic", lambda: 102)
    assert second.run(next, stream) == 6
    second.run(stream.close)
    assert closed == [108]
    assert second.run(deadline.deadline_monotonic.get) == float("inf")


def test_external_timeout_respects_turn_and_expiry(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from backend.copilot import breakdown

    observed = []

    def client(*, timeout):
        observed.append(timeout)
        return nullcontext()

    monkeypatch.setattr(breakdown.httpx, "Client", client)
    monkeypatch.setattr(deadline, "monotonic", lambda: 100)
    monkeypatch.setenv("COPILOT_TIMEOUT_EXTERNAL_SECONDS", "4")
    llm = SimpleNamespace(complete=lambda *args, **kwargs: SimpleNamespace(content="1"))
    choices = ["first", "second"]
    assert breakdown.select_summary(choices, llm) == "second"
    with deadline.deadline_scope(2):
        assert breakdown.select_summary(choices, llm) == "second"
        monkeypatch.setattr(deadline, "monotonic", lambda: 102)
        assert breakdown.select_summary(choices, llm) == "first"
    assert observed == [4, 2]
