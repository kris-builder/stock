"""Offline contracts for task admission, graph budgets and local cancellation."""

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from time import monotonic
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from test_copilot_wave3a_chat import make_agent, parse

from backend.copilot import agent, research_graph
from backend.copilot.deadline import deadline_scope, remaining
from backend.copilot.local_runtime import LocalLockManager
from backend.copilot.models import MarketError
from backend.copilot.research import Research, specification
from backend.copilot.research_budget import (
    Budget,
    Lost,
    ResearchAutonomyPolicy,
    balance,
    limits,
)
from backend.copilot.research_sources import ANN, NEWS, WEB
from backend.copilot.runs import Control, RunRegistry
from backend.copilot.tasks import Tasks


@pytest.fixture
def service():
    service = SimpleNamespace(database=MagicMock(), locks=LocalLockManager())
    service.tasks = Tasks(service)
    service.research = Research(service)
    yield service
    service.research.pool.shutdown(cancel_futures=True)


def test_admission_counts_only_shanghai_day(service, monkeypatch):
    for key in ("AUTO_ENABLED", "AUTO_MAX_DEPTH", "DAILY_MAX_TASKS"):
        monkeypatch.delenv("COPILOT_RESEARCH_" + key, raising=False)
    policy = ResearchAutonomyPolicy.environment()
    assert (
        policy.enabled and policy.max_depth == "deep" and policy.daily_max_tasks == 20
    )
    instant = datetime(2026, 12, 31, 16, 1, tzinfo=UTC)
    c = Mock()
    c.execute.return_value.fetchone.side_effect = [
        {"ts": instant},
        {"n": 19},
        {"ts": instant},
        {"n": 19},
    ]
    assert service.research.check_daily(c, "one") == instant
    sql, (owner, start, end) = c.execute.call_args.args
    assert "task_type='stock_research'" in sql and owner == "one"
    assert start == instant - timedelta(minutes=1) and end == start + timedelta(days=1)
    monkeypatch.setenv("COPILOT_RESEARCH_DAILY_MAX_TASKS", "19")
    with pytest.raises(MarketError) as error:
        service.research.check_daily(c, "one")
    assert error.value.code == "DAILY_BUDGET_EXHAUSTED"
    assert "research_budget_ledger" not in str(c.mock_calls)


def test_two_limits_and_retry_balance(monkeypatch):
    monkeypatch.delenv("COPILOT_RESEARCH_TIMEOUT_SECONDS", raising=False)
    budget = limits("quick", {"max_tokens": 1, "max_cost_usd": 0})
    assert budget == {"max_steps": 3, "max_duration_seconds": 180}
    assert limits("deep", {}) == {"max_steps": 6, "max_duration_seconds": 420}
    monkeypatch.setenv("COPILOT_RESEARCH_TIMEOUT_SECONDS", "220")
    assert limits("deep", {})["max_duration_seconds"] == 220
    for invalid in (0, True, 1.5, 4):
        with pytest.raises(MarketError):
            limits("quick", {"max_steps": invalid})
    c = Mock()
    end = datetime.now(UTC)
    c.execute.return_value.fetchone.side_effect = [
        {"steps": 2},
        {"ts": end - timedelta(seconds=12)},
    ]
    run = {"spec": {"budget": budget}, "budget_id": "old", "total_deadline_at": end}
    assert balance(c, run) == {
        "used": {"steps": 2},
        "remaining": {"steps": 1, "duration_seconds": 12},
    }
    assert "background_task" in str(c.mock_calls) and "ledger" not in str(
        c.mock_calls
    )


def test_reuse_and_refresh_start(service, monkeypatch):
    engine = service.research
    c = Mock()
    owner, symbol = "one", "300750.SZ"
    context = SimpleNamespace(conversation_id="main")
    request = {"symbol": symbol, "scope": [WEB], "depth": "deep"}
    now_ts = datetime.now(UTC)
    old = {
        "id": uuid4(),
        "status": "running",
        "symbol": symbol,
        "depth": "deep",
        "as_of": now_ts,
        "conversation_id": None,
    }
    c.execute.return_value.fetchone.side_effect = [
        {"ts": now_ts},
        {"ts": now_ts},
        old,
    ]
    result = engine.change(c, owner, "create", None, request, context)
    assert result["task_id"] == old["id"] and result["reused"] is True
    sql, args = c.execute.call_args_list[2].args
    low = " ".join(sql.lower().split())
    assert args == (owner, symbol, "deep") and "cancel_requested_at is null" in low
    assert "('pending','running')" in low and "succeeded" not in low
    assert c.execute.call_args.args[1] == ("main", old["id"])
    c.reset_mock()
    c.execute.return_value.fetchone.side_effect = [
        {"ts": now_ts},
        {"ts": now_ts},
    ]
    monkeypatch.delenv("COPILOT_RESEARCH_AUTO_ENABLED", raising=False)
    engine.enqueue = Mock(return_value={"task_id": uuid4(), "reused": False})
    new = engine.change(
        c, owner, "create", None, dict(request, force_refresh=True), context
    )
    assert new != result and new == engine.enqueue.return_value
    engine.enqueue.assert_called_once()
    assert "research_budget_ledger" not in str(c.mock_calls)
    assert engine.candidate(c, {"owner_id": owner, "symbol": symbol, "spec": specification(request), "parent_report_id": uuid4()}) is None
    monkeypatch.setenv("COPILOT_RESEARCH_AUTO_ENABLED", "false")
    c.execute.return_value.fetchone.side_effect = [{"ts": now_ts}, {"ts": now_ts}, None]
    assert engine.start_in_tx(c, owner, request, context=context)["status"] == "needs_confirmation"


def test_gather_limits_fanout_before_launch(monkeypatch):
    run = {
        "spec": specification({"questions": ["海外竞争"], "scope": [ANN, NEWS, WEB]}),
        "supplements": [],
    }
    ctx = research_graph._Context(Mock(), {}, None, 3, monotonic() + 300)
    state = {"completed": [research_graph._step_key("海外竞争", ANN, 0)], "steps_left": 1}
    monkeypatch.setattr(research_graph, "_snapshot", lambda *_: (run, [], []))
    retrieve = Mock(return_value=False)
    monkeypatch.setattr(research_graph, "_retrieve", retrieve)
    result = asyncio.run(research_graph.gather(state, {"configurable": {"ctx": ctx}}))
    retrieve.assert_called_once_with(ctx, run, "海外竞争", NEWS, 0)
    assert result["exhausted"]


def test_chat_start_and_cancel_without_worker(service, monkeypatch):
    run = str(uuid4())
    service.chat_store = Mock(_lock=Mock())
    service.chat_store.allocate_entry_id.return_value = run
    service.memory_store = Mock()
    runs = RunRegistry(service)
    c = service.database.connect.return_value.__enter__.return_value
    c.execute.return_value.fetchall.return_value = []
    c.execute.return_value.fetchone.return_value = {"run_id": run, "status": "running"}
    monkeypatch.setattr(
        threading, "Thread", Mock(side_effect=AssertionError("unexpected thread"))
    )
    with deadline_scope(60):
        runs.begin_turn_with_lease("one", "main", "hello", None, None)
    control = runs.local[run]
    assert 0 < control.deadline - monotonic() <= 60
    hook = Mock()
    control.bind(hook)
    runs.cancel("one", run)
    assert control.cancelled.is_set()
    hook.assert_called_once()
    with pytest.raises(MarketError, match="Cancelled"):
        control.check()
    with pytest.raises(TimeoutError):
        Control(monotonic() - 1).check()
    assert "heartbeat_at" not in str(c.mock_calls)


def test_source_deadline_and_local_stop(service):
    t = {
        "id": uuid4(),
        "lease_epoch": 1,
        "execution_deadline_at": datetime.now(UTC) + timedelta(seconds=300),
    }
    with deadline_scope(20):
        assert 0 < service.research.call(t, lambda: remaining(500)) <= 20
    with deadline_scope(-1), pytest.raises(TimeoutError):
        service.research.call(t, lambda: pytest.fail("expired"))
    with pytest.raises(Lost):
        service.research.call(
            dict(t, cancel_requested_at=datetime.now(UTC)),
            lambda: pytest.fail("cancelled"),
        )
    service.database.connect.assert_not_called()
    assert not hasattr(Budget, "reserve") and not hasattr(Budget, "settle")


@pytest.mark.parametrize("workers", [None, 1])
def test_worker_slots_and_immediate_cancel(service, monkeypatch, workers):
    monkeypatch.delenv("COPILOT_TASK_MAX_WORKERS", raising=False)
    if workers:
        monkeypatch.setenv("COPILOT_TASK_MAX_WORKERS", str(workers))
    tasks = Tasks(service)
    n = workers or 2
    started = threading.Barrier(n + 1, timeout=3)
    release = threading.Event()
    stopped = threading.Event()
    jobs = [
        {
            "id": uuid4(),
            "task_type": "eod_brief",
            "lease_epoch": 1,
            "status": "running",
            "execution_deadline_at": datetime.now(UTC) + timedelta(seconds=300),
            "cancel_requested_at": None,
        }
        for _ in range(n)
    ]
    tasks.claim = Mock(side_effect=jobs)
    tasks.advance = Mock(return_value=True)
    observed = []

    def handle(job):
        observed.append(remaining(500))
        started.wait()
        release.wait(3)
        if tasks.cancelled(job):
            stopped.set()

    tasks.handlers["eod_brief"] = handle
    threads = []
    thread = threading.Thread

    def spawn(**kwargs):
        threads.append(thread(**kwargs))
        return threads[-1]

    monkeypatch.setattr(threading, "Thread", spawn)
    try:
        assert all(tasks.launch() for _ in jobs)
        started.wait()
        assert not tasks.launch() and len(threads) == n
        assert all(180 < seconds <= 300 for seconds in observed)
        c = Mock()
        c.execute.return_value.fetchone.return_value = dict(
            jobs[0],
            owner_id="one",
            stage="running",
            progress=0,
            error_code=None,
            cancel_requested_at=datetime.now(UTC),
        )
        tasks._cancel(c, jobs[0])
        assert tasks.cancelled(jobs[0]) and not tasks.cancelled(
            dict(jobs[0], lease_epoch=2)
        )
        assert "cancel_requested_at=clock_timestamp()" in str(c.mock_calls)
    finally:
        release.set()
        for worker in threads:
            worker.join(3)
    assert stopped.is_set() and not tasks._signals


@pytest.mark.parametrize("external,expected", [(15, 45), (60, 60)])
def test_stream_timeout_and_turn_expiry(monkeypatch, external, expected):
    monkeypatch.setenv("COPILOT_TIMEOUT_TURN_SECONDS", "120")
    monkeypatch.setenv("COPILOT_TIMEOUT_EXTERNAL_SECONDS", str(external))
    client = agent._DeepSeekChatClient()
    factory = Mock(side_effect=TimeoutError("turn expired"))
    monkeypatch.setattr(agent.openai, "AsyncOpenAI", factory)
    chat, finals = make_agent(client)
    events = [parse(frame) for frame in chat.stream_chat("hello")]
    timeout = factory.call_args.kwargs["timeout"]
    assert timeout.read == expected and timeout.connect == timeout.pool == 10
    assert [name for name, _ in events] == ["agent_start", "error"]
    assert finals[0].payload["reason"] == "TimeoutError"


def test_silent_model_cannot_overrun_turn(monkeypatch):
    class Silent:
        async def achat_stream(self, messages, tools):
            await asyncio.sleep(2)
            yield {"type": "done", "content": "late"}

    monkeypatch.setenv("COPILOT_TIMEOUT_TURN_SECONDS", "0.1")
    chat, finals = make_agent(Silent())
    events = [parse(frame) for frame in chat.stream_chat("hello")]
    assert [name for name, _ in events] == ["agent_start", "error"]
    assert finals[0].payload["reason"] == "TimeoutError"


def test_cancel_during_blocked_source_discards_result(service):
    tasks = service.tasks
    t = {
        "id": uuid4(),
        "lease_epoch": 1,
        "task_type": "stock_research",
        "execution_deadline_at": datetime.now(UTC) + timedelta(seconds=300),
        "status": "running",
        "cancel_requested_at": None,
    }
    tasks.advance = Mock(return_value=True)
    started, release, lost = threading.Event(), threading.Event(), threading.Event()

    def source():
        started.set()
        release.wait(3)
        return "late"

    def run(task):
        try:
            service.research.call(task, source)
        except Lost:
            lost.set()

    tasks.handlers["stock_research"] = run
    worker = threading.Thread(target=tasks.execute, args=(t,))
    worker.start()
    try:
        assert started.wait(2)
        c = Mock()
        c.execute.return_value.fetchone.return_value = dict(
            t,
            owner_id="one",
            stage="gather",
            progress=10,
            error_code=None,
            cancel_requested_at=datetime.now(UTC),
        )
        tasks._cancel(c, t)
        assert lost.wait(2)
    finally:
        release.set()
        worker.join(3)
    assert not tasks._signals
