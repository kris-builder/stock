import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.agent.graph import STRATEGIST_PROMPT
from backend.app import create_app
from backend.quant.backtest import BasicBacktestEvaluator
from backend.quant.sandbox import SubprocessSandbox

from test_quant_backtest import BUY, SYMBOL, Source, sync


RUNS = "/api/v1/research/runs"
INPUT = {"prompt": "Test a trend strategy", "universe": [SYMBOL]}
INVALID_CODE = "import os\n" + BUY


class ScriptedProvider:
    def __init__(self, *outputs):
        self.outputs = iter(outputs)
        self.calls = []

    def complete(self, model_profile, *, system, user):
        from backend.agent.llm import Completion

        self.calls.append((model_profile, system, user))
        output = next(self.outputs)
        return Completion(output, 120, 40, 160, Decimal("0.0004"))


class GateEvaluator:
    """Exercise the real backtest with controlled gate outcomes from the parallel slice."""

    def __init__(self, *outcomes):
        self.outcomes = iter(outcomes)
        self.inputs = []
        self.base = BasicBacktestEvaluator(SubprocessSandbox())

    def evaluate(self, inputs):
        assert inputs.walk_forward is True
        self.inputs.append(inputs)
        passed = next(self.outcomes)
        return {
            **self.base.evaluate(inputs),
            "status": "VERIFIED" if passed else "GATE_FAILED",
            "gate": {"passed": passed, "reasons": [] if passed else ["OOS Sharpe too low"]},
        }


def proposal(code=BUY):
    return json.dumps({"name": "Trend", "hypothesis": "Trend persists", "code": code, "params": {"period": 2}})


def start(client, **overrides):
    response = client.post(RUNS, json={**INPUT, **overrides})
    assert response.status_code == 202, response.text
    assert response.headers["X-Request-Id"]
    assert set(response.json()) == {"run_id", "status"}
    assert response.json()["status"] in {"PENDING", "RUNNING"}
    return response.json()["run_id"]


def events(client, run_id, after=None):
    headers = {"Last-Event-ID": after} if after else {}
    with client.stream("GET", f"{RUNS}/{run_id}/stream", headers=headers) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].split(";")[0] == "text/event-stream"
        assert response.headers["X-Request-Id"]
        current = {}
        for line in response.iter_lines():
            if line.startswith(":"):
                continue
            if line:
                field, value = line.split(": ", 1)
                current[field] = value
            elif current:
                data = json.loads(current["data"])
                assert set(data) == {
                    "event_id", "run_id", "node", "iteration", "timestamp", "summary",
                    "payload", "token_usage", "estimated_cost_usd",
                }
                assert data["event_id"] == current["id"]
                assert data["run_id"] == run_id
                assert data["timestamp"].endswith("Z")
                assert isinstance(data["payload"], dict)
                assert isinstance(data["estimated_cost_usd"], str)
                assert set(data["token_usage"]) == {"prompt_tokens", "completion_tokens", "total_tokens"}
                yield current["event"], data
                current = {}


def test_strategist_prompt_and_crlf_fenced_proposal(tmp_path):
    for guidance in (
        "from quant_factors import compute_factors", "normalize=True", "AST sandbox",
        "only imports and defs at module scope", "No default parameter values", "**kwargs",
        "decorators", "names starting with _", "pivot_table", "bfill", "ffill",
        "under 80 lines", "raw JSON", "Do not use try/except",
        "current_positions maps each symbol to an integer share count",
    ):
        assert guidance in STRATEGIST_PROMPT

    source = Source()
    provider = ScriptedProvider(f" \r\n```json\r\n{proposal()}\r\n```\r\n")
    evaluator = GateEvaluator(True)
    with TestClient(create_app(tmp_path, source, source, llm_provider=provider, backtest_evaluator=evaluator)) as client:
        sync(client)
        name, final = list(events(client, start(client)))[-1]
        assert name == "run_completed"
        assert final["iteration"] == 1
        assert provider.calls[0][1] == STRATEGIST_PROMPT


def test_sandbox_repair_creates_verified_version_and_replays_after_restart(tmp_path):
    source = Source()
    provider = ScriptedProvider(proposal(INVALID_CODE), "Remove the illegal import.", proposal())
    evaluator = GateEvaluator(True)
    with TestClient(create_app(tmp_path, source, source, llm_provider=provider, backtest_evaluator=evaluator)) as client:
        sync(client)
        run_id = start(client, model_profile="gpt")
        trace = list(events(client, run_id))
        names = [name for name, _ in trace]
        assert set(names) == {
            "node_started", "tool_called", "sandbox_result", "backtest_completed",
            "reflection_triggered", "run_completed",
        }
        sandbox_results = [data for name, data in trace if name == "sandbox_result"]
        assert [(item["iteration"], item["payload"]["passed"]) for item in sandbox_results] == [(1, False), (2, True)]
        assert names.index("sandbox_result") < names.index("reflection_triggered") < names.index("backtest_completed")
        assert trace[-1][0] == "run_completed"
        final = trace[-1][1]
        assert final["iteration"] == 2
        assert final["token_usage"] == {"prompt_tokens": 360, "completion_tokens": 120, "total_tokens": 480}
        assert Decimal(final["estimated_cost_usd"]) == Decimal("0.0012")
        detail = client.get("/api/v1/strategies/" + final["payload"]["strategy_id"]).json()
        assert detail["status"] == detail["latest_report"]["status"] == "VERIFIED"
        assert detail["latest_report"]["version_id"] == detail["versions"][0]["version_id"]
        assert detail["trials_count"] == 2
        assert [version["code"] for version in detail["versions"]] == [BUY, INVALID_CODE]
        assert [profile for profile, _, _ in provider.calls] == ["gpt"] * 3
        assert "Remove the illegal import." in provider.calls[2][2]
    with closing(sqlite3.connect(tmp_path / "ledger.sqlite3")) as db:
        row = db.execute(
            "SELECT status, prompt_tokens, completion_tokens, total_tokens, estimated_cost_usd "
            "FROM research_run WHERE id = ?", (run_id,),
        ).fetchone()
        assert row[:4] == ("COMPLETED", 360, 120, 480)
        assert Decimal(row[4]) == Decimal("0.0012")
        assert db.execute("SELECT COUNT(*) FROM research_event WHERE run_id = ?", (run_id,)).fetchone()[0] == len(trace)
        assert db.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (run_id,)).fetchone()[0] > 0
    with TestClient(create_app(tmp_path, llm_provider=provider)) as client:
        assert list(events(client, run_id, after=trace[0][1]["event_id"])) == trace[1:]
        assert list(events(client, run_id, after=final["event_id"])) == []
    assert len(provider.calls) == 3


def test_gate_failures_stop_at_default_iteration_cap(tmp_path):
    source = Source()
    provider = ScriptedProvider(proposal(), "Try again.", proposal(), "Adjust the lookback.", proposal())
    evaluator = GateEvaluator(False, False, False)
    with TestClient(create_app(tmp_path, source, source, llm_provider=provider, backtest_evaluator=evaluator)) as client:
        sync(client)
        trace = list(events(client, start(client)))
        assert trace[-1][0] == "run_failed"
        assert trace[-1][1]["iteration"] == 3
        assert [data["iteration"] for name, data in trace if name == "reflection_triggered"] == [1, 2]
        assert [data["iteration"] for name, data in trace if name == "backtest_completed"] == [1, 2, 3]
        strategy, = client.get("/api/v1/strategies").json()["items"]
        assert strategy["trials_count"] == strategy["latest_version_no"] == 3
        assert strategy["status"] == "GATE_FAILED"
        assert "OOS Sharpe too low" in provider.calls[1][2]
    assert len(evaluator.inputs) == 3
    assert len(provider.calls) == 5


@pytest.mark.parametrize("overrides", [
    {"prompt": ""}, {"prompt": " \t"}, {"max_iterations": 0},
    {"max_iterations": 4}, {"max_iterations": True}, {"max_iterations": 1.5},
])
def test_invalid_requests_do_not_call_provider(tmp_path, overrides):
    provider = ScriptedProvider()
    with TestClient(create_app(tmp_path, llm_provider=provider)) as client:
        response = client.post(RUNS, json={**INPUT, **overrides}, headers={"X-Request-Id": "invalid"})
        assert response.status_code == 422
        assert set(response.json()) == {"code", "message", "details"}
        assert response.json()["code"] == "VALIDATION_ERROR"
        assert response.headers["X-Request-Id"] == "invalid"
    assert provider.calls == []


@pytest.mark.parametrize(("profile", "upstream", "model", "cost"), [
    (None, "api.deepseek.com", "deepseek-flash", "0.000084"),
    ("claude", "api.anthropic.com", "claude-sonnet-4-6", "0.00096"),
])
def test_openai_compatible_router_accounts_for_provider_usage(tmp_path, monkeypatch, profile, upstream, model, cost):
    from backend.agent.llm import OpenAICompatibleProvider

    name = (profile or "deepseek").upper()
    monkeypatch.setenv("RESEARCH_DEFAULT_MODEL_PROFILE", "deepseek")
    monkeypatch.setenv(f"RESEARCH_{name}_API_KEY", "test-key")
    for suffix in ("MODEL", "BASE_URL", "INPUT_USD_PER_MILLION", "OUTPUT_USD_PER_MILLION"):
        monkeypatch.delenv(f"RESEARCH_{name}_{suffix}", raising=False)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "```json\n" + proposal(INVALID_CODE) + "\n```"}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160},
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        with TestClient(create_app(tmp_path, llm_provider=OpenAICompatibleProvider(http))) as client:
            run_id = start(client, model_profile=profile, max_iterations=1)
            trace = list(events(client, run_id))
    request, = requests
    assert request.url.host == upstream
    assert request.url.path == ("/v1/chat/completions" if profile else "/chat/completions")
    assert request.headers["Authorization"] == "Bearer test-key"
    assert json.loads(request.content)["model"] == model
    name, data = trace[-1]
    assert name == "run_failed"
    assert data["payload"]["last_failure_code"] == "SANDBOX_VIOLATION"
    assert data["token_usage"]["total_tokens"] == 160
    assert Decimal(data["estimated_cost_usd"]) == Decimal(cost)


def test_stream_delivers_event_while_model_is_still_working(tmp_path):
    entered, release, streamed = Event(), Event(), Event()

    class BlockingProvider(ScriptedProvider):
        def complete(self, *args, **kwargs):
            entered.set()
            if not release.wait(15):
                raise TimeoutError("The SSE event did not arrive")
            return super().complete(*args, **kwargs)

    app = create_app(tmp_path, llm_provider=BlockingProvider(proposal(INVALID_CODE)))

    async def instrumented_app(scope, receive, send):
        async def observe(message):
            if b"event: tool_called" in message.get("body", b""):
                streamed.set()
            await send(message)
        await app(scope, receive, observe)

    with TestClient(instrumented_app) as client, ThreadPoolExecutor(max_workers=1) as reader:
        try:
            run_id = start(client, max_iterations=1)
            assert entered.wait(5)
            trace = reader.submit(lambda: list(events(client, run_id)))
            assert streamed.wait(5)
            assert not trace.done()
        finally:
            release.set()
        assert trace.result(timeout=10)[-1][0] == "run_failed"


def test_migration_preserves_existing_strategy_and_default_evaluator_fails_closed(tmp_path):
    migrations = Path(__file__).resolve().parents[1] / "migrations"
    with closing(sqlite3.connect(tmp_path / "ledger.sqlite3")) as db, db:
        db.executescript((migrations / "002_strategy.sqlite.sql").read_text("utf-8"))
        db.execute(
            "INSERT INTO strategy (id, name, description, universe_json, benchmark_symbol, created_at, updated_at) "
            "VALUES ('baseline', 'Existing', '', '[]', ?, '2024-02-19', '2024-02-19')", (SYMBOL,),
        )
        db.execute(
            "INSERT INTO strategy_version (id, strategy_id, version_no, code, params_json, created_at) "
            "VALUES ('baseline-v1', 'baseline', 1, ?, '{}', '2024-02-19')", (BUY,),
        )
    source = Source()
    provider = ScriptedProvider(proposal())
    evaluator = BasicBacktestEvaluator(SubprocessSandbox())
    with TestClient(create_app(tmp_path, source, source, backtest_evaluator=evaluator, llm_provider=provider)) as client:
        sync(client)
        existing = client.get("/api/v1/strategies/baseline").json()
        run_id = start(client)
        trace = list(events(client, run_id))
        event, terminal = trace[-1]
        assert event == "run_failed"
        assert terminal["payload"]["code"] == "GATE_UNAVAILABLE"
        detail = client.get("/api/v1/strategies/" + terminal["payload"]["strategy_id"]).json()
        assert detail["latest_report"]["status"] == "BACKTEST_ONLY"
        assert detail["status"] == "DRAFT"
        assert client.get("/api/v1/strategies/baseline").json() == existing
    assert len(provider.calls) == 1


def test_default_walkforward_evaluator_rejects_short_history_and_resets_draft(tmp_path):
    source = Source()
    provider = ScriptedProvider(proposal())
    with TestClient(create_app(tmp_path, source, source, llm_provider=provider)) as client:
        sync(client)
        run_id = start(client)
        trace = list(events(client, run_id))
        event, terminal = trace[-1]
        assert event == "run_failed"
        assert terminal["payload"]["code"] == "INSUFFICIENT_MARKET_DATA"
        detail = client.get("/api/v1/strategies/" + terminal["payload"]["strategy_id"]).json()
        assert detail["status"] == "DRAFT"
        assert detail["trials_count"] == 1
        assert detail["latest_report"] is None
    assert len(provider.calls) == 1
