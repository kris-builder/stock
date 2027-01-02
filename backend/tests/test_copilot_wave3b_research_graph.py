"""Offline runs through the real graph and publication validation."""

import asyncio
import json
import threading
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from backend.copilot import public_web
from backend.copilot import research_graph as graph
from backend.copilot.deadline import deadline_monotonic, deadline_scope
from backend.copilot.research_sources import (
    ANN,
    MARKET,
    NEWS,
    SH,
    WEB,
    collect,
    visible,
)

END = datetime(2025, 5, 8, tzinfo=SH)


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setenv("RESEARCH_DEFAULT_MODEL_PROFILE", "deepseek")
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("COPILOT_RESEARCH_MAX_ROUNDS", raising=False)
    return {
        "owner_id": "one",
        "symbol": "300750.SZ",
        "id": "task",
        "task_id": "task",
        "parent_report_id": None,
        "as_of": END,
        "supplements": [],
        "supplement_version": 0,
        "spec": {"objective": "了解业务变化", "questions": ["研发进展"], "focus_areas": [], "scope": [WEB]},
    }


def row(run, q, index):
    return {
        "id": str(index),
        "run_id": run["id"],
        "owner_id": run["owner_id"],
        "symbol": run["symbol"],
        "question": q,
        "source_scope": WEB,
        "phase": "gather",
        "published_at": END - timedelta(days=1),
        "published_precision": "timestamp",
        "content": {
            "title": f"材料{index}",
            "source_url": f"https://example.org/{index}",
            "excerpt": "研发项目",
        },
    }


class Model:
    def __init__(self, *, always_continue=False):
        self.calls = []
        self.always_continue = always_continue

    def complete(self, profile, *, system, user):
        payload = json.loads(user)
        self.calls.append(payload)
        number = payload["round"]
        if "facts" in payload:
            eid = payload["evidence"][-1]["evidence_id"]
            result = {
                "summary": "两个来源需要结合解读",
                "key_findings": [{"fact": "从材料看研发仍在推进", "evidence_id": eid}],
                "interpretations": ["仍需核对下一份披露"],
                "gaps": ["时间表"],
                "markdown_report": f"## 进展\\n仍在推进 [{eid}]",
            }
        else:
            result = {
                "sufficient": not self.always_continue and number >= 2,
                "follow_up_questions": [
                    {"question": "研 发进展？", "sources": [WEB]},
                    {"question": "越权", "sources": [MARKET]},
                    {"question": f"持仓{number}", "sources": [WEB, WEB, MARKET]},
                    {"question": f" 持 仓{number} ?", "sources": [WEB]},
                ],
                "gaps": [],
                "notes": f"轮次{number}",
            }
        return SimpleNamespace(content=json.dumps(result))


class Harness:
    def __init__(self, run, monkeypatch, model=None):
        self.run = run
        self.run.setdefault("steps_json", [])
        self.run.setdefault("evidence_json", [])
        self.rows = self.run["evidence_json"]
        self.queries = []
        self.reports = []
        self.deadlines = []
        self._saw_ts = False
        self._step_seq = 0
        self._ev_seq = 0
        self.task = {"id": run["task_id"], "owner_id": "one", "retry_count": 0, "lease_epoch": 1}
        self.engine = MagicMock()
        self.engine.service.research_llm = model
        self.engine.lock_run.side_effect = lambda *_: deepcopy(self.run)
        self.engine.call.side_effect = lambda t, fn, **charges: fn()
        self.engine.tasks.advance_with_publish.side_effect = self.finish
        self.db = self.engine.db.connect.return_value.__enter__.return_value
        self.db.execute.side_effect = self.execute
        monkeypatch.setattr(graph, "collect", self.collect)

    def execute(self, sql, args=None):
        result = MagicMock()
        low = " ".join(sql.lower().split())
        if "select evidence_json from background_task" in low:
            result.fetchone.return_value = {"evidence_json": deepcopy(self.rows)}
        elif "select copilot_uuidv7()" in low:
            if self._saw_ts:
                self._ev_seq += 1
                result.fetchone.return_value = {"id": str(self._ev_seq)}
            else:
                self._step_seq += 1
                result.fetchone.return_value = {"id": f"step-{self._step_seq}"}
        elif "select clock_timestamp()" in low:
            self._saw_ts = True
            result.fetchone.return_value = {"ts": END}
        elif "update background_task set steps_json=" in low:
            self._saw_ts = False
            self.run["steps_json"] = deepcopy(args[0].obj)
            self.run["evidence_json"] = deepcopy(args[1].obj)
            self.rows = self.run["evidence_json"]
            result.fetchone.return_value = None
        elif "insert into research_report(" in low:
            self.reports.append(args[10].obj)
            result.fetchone.return_value = {"id": "report"}
        else:
            result.fetchone.return_value = None
        return result

    def collect(self, engine, task, run, source, q, phase, *, steps):
        self.queries.append((q, source))
        self.deadlines.append(deadline_monotonic.get())
        item = row(run, q, len(self.queries))
        return [dict(item["content"], published_at=item["published_at"])]

    def finish(self, token, publish):
        assert token["handled_supplement_version"] == self.run["supplement_version"]
        publish(self.db, self.run)
        return True


def test_compiled_graph_reflects_retrieves_and_publishes(run, monkeypatch):
    workflow = graph.workflow
    assert set(workflow.get_graph().nodes) == {"__start__", "gather", "reflect", "report", "__end__"}
    model = Model()
    h = Harness(run, monkeypatch, model)
    with deadline_scope(15):
        deadline = deadline_monotonic.get()
        graph.execute_graph(h.engine, h.task)
    assert graph.workflow is workflow
    assert h.deadlines == [deadline, deadline]
    assert h.queries == [("研发进展", WEB), ("持仓1", WEB)]
    assert [len(c["evidence"]) for c in model.calls] == [1, 2, 2]
    assert model.calls[0]["questions"] == ["研发进展"]
    assert model.calls[1]["remaining_rounds"] == 1
    (report,) = h.reports
    assert report["reflection_notes"] == ["轮次1", "轮次2"]
    assert report["summary"] == "两个来源需要结合解读"
    assert report["facts"] != report["key_findings"]
    (finding,) = report["key_findings"]
    assert finding["evidence_id"] == "2" and "[2]" in report["markdown_report"]
    assert finding["fact_id"] == graph.digest(["2", finding["fact"]])
    assert {
        "new_evidence",
        "delivery_status",
        "stop_reason",
        "open_questions",
    } <= report.keys()


def test_round_limit(run, monkeypatch):
    model = Model(always_continue=True)
    h = Harness(run, monkeypatch, model)
    asyncio.run(graph.aexecute_graph(h.engine, h.task, max_rounds=2))
    assert len(h.queries) == 2
    assert [c["remaining_rounds"] for c in model.calls] == [1, 0, 0]
    assert len(h.reports) == 1


@pytest.mark.parametrize("invalid", [False, True])
def test_no_key_or_invalid_json_falls_back(run, monkeypatch, invalid):
    model = Mock(complete=Mock(return_value=SimpleNamespace(content="not JSON"))) if invalid else None
    h = Harness(run, monkeypatch, model)
    graph.execute_graph(h.engine, h.task)
    assert len(h.queries) == 1
    assert h.engine.call.call_count == (2 if invalid else 0)
    (report,) = h.reports
    assert report["summary"] in report["markdown_report"] and "[1]" in report["markdown_report"]
    assert report["reflection_notes"] == []


@pytest.mark.parametrize(
    "field", ["evidence_id", "title", "source_url", "published_at", "owner_id", "symbol", "task_id"]
)
def test_publish_rejects_forgery(run, monkeypatch, field):
    h = Harness(run, monkeypatch)
    graph.execute_graph(h.engine, h.task)
    body = deepcopy(h.reports[0])
    if field in ("owner_id", "symbol", "task_id"):
        h.rows[0][field] = "other"
    elif field == "evidence_id":
        body["key_findings"][0][field] = "invented"
    else:
        body["evidence_refs"][0][field] = "tampered"
    with pytest.raises(PermissionError):
        graph.publish(h.db, run, body)
    assert len(h.reports) == 1


def test_parallel_sources_and_supplements(run, monkeypatch):
    run["spec"]["scope"] = [ANN, NEWS]
    h = Harness(run, monkeypatch)
    barrier = threading.Barrier(2, timeout=3)

    def collect_both(*args, **kwargs):
        if args[4] == "研发进展":
            barrier.wait()
            if args[3] == ANN:
                run.update(supplements=["持仓"], supplement_version=1)
        return h.collect(*args, **kwargs)

    monkeypatch.setattr(graph, "collect", collect_both)
    graph.execute_graph(h.engine, h.task)
    assert set(h.queries) == {(q, source) for q in ("研发进展", "持仓") for source in (ANN, NEWS)}
    assert len(h.reports) == 1
    assert [v["question"] for v in h.reports[0]["questions"]] == ["研发进展", "持仓"]


def test_tavily_missing_date_uses_retrieval_without_admitting_future(run, monkeypatch):
    engine = MagicMock()
    engine.call.side_effect = lambda t, fn, **kwargs: fn()
    engine.service.catalog.get.return_value = SimpleNamespace(name="宁德时代", symbol=run["symbol"])
    rows = [
        {"title": "宁德时代研发投入", "url": "https://example.org/1", "content": "技术投入"},
        {
            "title": "宁德时代研发时间表",
            "url": "https://example.org/2",
            "content": "后续进展",
            "published_date": (END + timedelta(seconds=1)).isoformat(),
        },
    ]
    rows.append(dict(rows[0], url="https://example.org/3", content="专利构成", published_date="2025-05-06"))
    retrieved = (END + timedelta(days=1)).isoformat()
    monkeypatch.setattr(
        public_web, "search_web", lambda q: {"items": public_web._items(rows, "tavily", retrieved, 5)}
    )
    item, dated = collect(engine, None, run, WEB, "研发投入", "gather")
    assert dated["source_url"] == rows[-1]["url"] and dated["published_precision"] == "date_only"
    assert item["source_url"] == rows[0]["url"]
    assert item["published_at"] == END.isoformat() and item["retrieved_at"] == retrieved
    assert item["published_precision"] == "retrieved_at"
    assert visible(END, END, "retrieved_at")
    assert not visible(END + timedelta(seconds=1), END, "retrieved_at")


def test_followups_are_bounded_and_scoped(run, monkeypatch):
    model = Model()
    complete = model.complete

    def request_many(profile, *, system, user):
        response = complete(profile, system=system, user=user)
        if len(model.calls) == 1:
            result = json.loads(response.content)
            result["follow_up_questions"].extend({"question": f"项目{i}", "sources": [WEB]} for i in range(4))
            response.content = json.dumps(result)
        return response

    model.complete = request_many
    h = Harness(run, monkeypatch, model)
    graph.execute_graph(h.engine, h.task)
    assert len(h.queries) == 4
    assert set(h.queries) == {(q, WEB) for q in ("研发进展", "持仓1", "项目0", "项目1")}


def test_model_budget_exhaustion_stops_loop_and_preserves_evidence(run, monkeypatch):
    h = Harness(run, monkeypatch, Model())
    h.engine.call.side_effect = graph.Exhausted
    graph.execute_graph(h.engine, h.task)
    assert h.engine.call.call_count == 1
    (report,) = h.reports
    assert report["stop_reason"] == "budget_exhausted"
    assert report["facts"] and report["delivery_status"] == "partial"


def test_cancel_at_reflection_stops_publication(run, monkeypatch):
    h = Harness(run, monkeypatch, Model())
    h.engine.tasks.advance.side_effect = [True, False, False]
    graph.execute_graph(h.engine, h.task)
    assert h.rows and not h.reports
    h.engine.call.assert_not_called()
    h.engine.tasks.advance_with_publish.assert_not_called()


def test_default_provider_is_used_with_configured_key(run, monkeypatch):
    import httpx

    monkeypatch.setenv("RESEARCH_DEEPSEEK_API_KEY", "fixture")
    monkeypatch.setenv("RESEARCH_DEEPSEEK_BASE_URL", "https://example.test")
    client = httpx.Client
    model = Model()

    def handler(request):
        assert request.url.host == "example.test"
        system, user = json.loads(request.content)["messages"]
        content = model.complete(None, system=system["content"], user=user["content"]).content
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
            },
        )

    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    h = Harness(run, monkeypatch)
    graph.execute_graph(h.engine, h.task)
    assert h.reports[0]["summary"] == "两个来源需要结合解读"
    assert len(model.calls) == 3
    assert all(
        call.kwargs["model_calls"] == 1 and call.kwargs["tokens"] > 0 for call in h.engine.call.call_args_list
    )
