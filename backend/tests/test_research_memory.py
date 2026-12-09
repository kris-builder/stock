import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent.store import ResearchStore
from backend.app import create_app

from test_quant_backtest import Source, sync
from test_research_agent import GateEvaluator, ScriptedProvider, events, proposal, start


MEMORY = "/api/v1/research/memory"
METRICS = {
    "oos_sharpe": "1.32",
    "oos_annualized_return": "0.1792",
    "oos_excess_return": "0.0950",
    "max_drawdown": "0.0517",
    "win_rate": "0.54",
    "turnover": "0.62",
    "robustness_passed": True,
    "gate_passed": True,
}


@pytest.mark.parametrize("upgrade", [False, True])
def test_migration_installs_memory_on_fresh_and_existing_ledgers(tmp_path, upgrade):
    ledger = tmp_path / "ledger.sqlite3"
    if upgrade:
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        with closing(sqlite3.connect(ledger)) as db, db:
            for migration in sorted(migrations.glob("00[1-5]_*.sqlite.sql")):
                db.executescript(migration.read_text("utf-8"))
            db.execute(
                "INSERT INTO research_run (id, prompt, universe_json, max_iterations, status, created_at, updated_at) "
                "VALUES ('old-run', 'Old hypothesis', '[]', 1, 'COMPLETED', '2026-12-01Z', '2026-12-01Z')"
            )
    with TestClient(create_app(tmp_path)) as client:
        assert client.get(MEMORY).json() == {"items": []}
        assert client.get(MEMORY, params={"limit": 0}).status_code == 422
        assert client.get(MEMORY, params={"limit": 101}).status_code == 422
    with closing(sqlite3.connect(ledger)) as db:
        indexes = {row[1] for row in db.execute("PRAGMA index_list(research_memory)")}
        assert {"research_memory_sota_created", "research_memory_created"} <= indexes
        if upgrade:
            assert db.execute("SELECT id, status FROM research_run").fetchall() == [("old-run", "COMPLETED")]


class ScoredGateEvaluator(GateEvaluator):
    def __init__(self, *outcomes):
        super().__init__(*(passed for passed, _ in outcomes))
        self.scores = iter(score for _, score in outcomes)

    def evaluate(self, inputs):
        result = super().evaluate(inputs)
        result["walk_forward"] = {"oos_metrics": {
            "sharpe_ratio": next(self.scores), "annualized_return": "0.1792",
            "excess_annualized_return": "0.0950", "max_drawdown": "0.0517",
            "win_rate": "0.54", "turnover_annualized": "0.62",
        }}
        result["robustness"] = {"passed": True}
        return result


def test_terminal_runs_feed_memory_into_both_model_nodes_and_promote_best_score(tmp_path):
    source = Source()
    knowledge = "Check whether sustained trends offset trading costs."
    structured = json.dumps({
        **json.loads(proposal()),
        "reason": "Momentum persists after transaction costs",
        "concise_observation": "Compare the same holding periods.",
        "concise_knowledge": knowledge,
    })
    malformed_notes = json.dumps({**json.loads(proposal()), "reason": {"unexpected": True}})
    provider = ScriptedProvider(structured, malformed_notes, "Revise the candidate", proposal(), proposal(), proposal())
    evaluator = ScoredGateEvaluator((True, "1.32"), (False, "3"), (False, "3"), (True, "1.32"), (True, "1.55"))

    with TestClient(create_app(tmp_path, source, source, llm_provider=provider, backtest_evaluator=evaluator)) as client:
        sync(client)
        first = start(client, max_iterations=1)
        name, terminal = list(events(client, first))[-1]
        assert name == "run_completed"
        item, = client.get(MEMORY, params={"sota_only": True}).json()["items"]
        assert set(item) == {
            "memory_id", "run_id", "strategy_id", "version_id", "hypothesis", "reason",
            "concise_observation", "concise_knowledge", "metrics_vector", "is_sota", "created_at",
        }
        assert item["run_id"] == first
        assert item["hypothesis"] == "Trend persists"
        assert item["strategy_id"] == terminal["payload"]["strategy_id"]
        assert item["version_id"] == terminal["payload"]["version_id"]
        assert item["created_at"] == terminal["timestamp"]
        assert item["reason"] == "Momentum persists after transaction costs"
        assert "Compare the same holding periods." in item["concise_observation"]
        assert item["concise_knowledge"] == knowledge
        assert item["metrics_vector"] == METRICS
        assert item["is_sota"] is True

        second = start(client, max_iterations=2)
        assert list(events(client, second))[-1][0] == "run_failed"
        for provider_call in provider.calls[1:4]:
            memory = json.loads(provider_call[2])["research_memory"]
            assert "Current SOTA baseline\nOOS Sharpe 1.32" in memory
            assert knowledge in memory
        failed, = client.get(MEMORY, params={"limit": 1}).json()["items"]
        assert failed["run_id"] == second
        assert failed["metrics_vector"] == {**METRICS, "oos_sharpe": "3", "gate_passed": False}
        assert "OOS Sharpe too low" in failed["concise_observation"]
        assert "GATE_FAILED" in failed["concise_knowledge"]
        assert failed["reason"]

        tied = start(client, max_iterations=1)
        assert list(events(client, tied))[-1][0] == "run_completed"
        still_best, = client.get(MEMORY, params={"sota_only": True}).json()["items"]
        assert still_best["run_id"] == first
        assert failed["concise_knowledge"] in json.loads(provider.calls[4][2])["research_memory"]

        better = start(client, max_iterations=1)
        assert list(events(client, better))[-1][0] == "run_completed"
        items = client.get(MEMORY).json()["items"]
        assert [(row["run_id"], row["is_sota"]) for row in items] == [
            (better, True), (tied, False), (second, False), (first, False),
        ]


def test_failed_run_without_a_proposal_still_records_memory(tmp_path):
    provider = ScriptedProvider("invalid proposal")
    with TestClient(create_app(tmp_path, llm_provider=provider)) as client:
        run_id = start(client, max_iterations=1)
        assert list(events(client, run_id))[-1][0] == "run_failed"
        item, = client.get(MEMORY).json()["items"]
        assert item["run_id"] == run_id
        assert item["strategy_id"] is item["version_id"] is None
        assert set(item["metrics_vector"]) == set(METRICS)
        assert item["metrics_vector"]["oos_sharpe"] is None
        assert item["metrics_vector"]["gate_passed"] is False
        assert "INVALID_PROPOSAL" in item["concise_knowledge"]
        assert client.get(MEMORY, params={"sota_only": True}).json() == {"items": []}


def test_reflector_exception_keeps_the_saved_oos_report_in_memory(tmp_path):
    source = Source()
    provider = ScriptedProvider(proposal())
    evaluator = ScoredGateEvaluator((False, "1.32"))
    with TestClient(create_app(tmp_path, source, source, llm_provider=provider, backtest_evaluator=evaluator)) as client:
        sync(client)
        run_id = start(client, max_iterations=2)
        trace = list(events(client, run_id))
        name, terminal = trace[-1]
        assert name == "run_failed"
        assert terminal["payload"]["code"] == "RESEARCH_EXECUTION_ERROR"
        report, = [data["payload"] for name, data in trace if name == "backtest_completed"]
        item, = client.get(MEMORY).json()["items"]
        assert item["version_id"] == report["version_id"]
        assert item["metrics_vector"] == {**METRICS, "gate_passed": False}


def test_context_enforces_both_budgets(tmp_path):
    with TestClient(create_app(tmp_path)):
        store = ResearchStore(tmp_path / "ledger.sqlite3")
        assert store.build_memory_context() == ""
        for index in range(9):
            universe = ["510300.SH"] if index == 1 else ["159915.SZ"]
            run_id = store.create(f"hypothesis-{index}", universe, None, 1)
            store.fail(run_id, f"FAILURE-{index}", f"feedback-{index} " + "长" * 500)
        context = store.build_memory_context(max_items=2, max_chars=1800)
        assert all(f"hypothesis-{index}" in context for index in (7, 8))
        assert all(f"hypothesis-{index}" not in context for index in range(7))
        assert "Historical lessons" in context
        assert "Recent peer feedback" in context
        assert "Current SOTA baseline" in context
        short = store.build_memory_context(max_items=9, max_chars=210)
        assert 0 < len(short) <= 210
        assert "Recent peer feedback" in short
        assert store.build_memory_context(max_items=0) == ""
        assert len(store.build_memory_context(max_chars=1)) <= 1
        peer = store.build_memory_context(max_items=1, universe=["510300.SH"])
        assert "hypothesis-1" in peer
        assert "hypothesis-8" not in peer


def test_terminal_event_and_status_roll_back_if_memory_write_fails(tmp_path):
    with TestClient(create_app(tmp_path)):
        ledger = tmp_path / "ledger.sqlite3"
        store = ResearchStore(ledger)
        run_id = store.create("Test persistence", [], None, 1)
        assert store.claim(run_id)
        with closing(sqlite3.connect(ledger)) as db:
            db.execute(
                "CREATE TRIGGER fail_memory BEFORE INSERT ON research_memory "
                "BEGIN SELECT RAISE(ABORT, 'memory write failed'); END"
            )
            with pytest.raises(sqlite3.IntegrityError, match="memory write failed"):
                store.fail(run_id, "RUN_INTERRUPTED", "Interrupted")
            assert store.page(run_id, 0) == ([], False)
            db.execute("DROP TRIGGER fail_memory")
        store.fail_interrupted_runs()
        store.fail_interrupted_runs()
        rows, terminal = store.page(run_id, 0)
        assert terminal and [row["event_type"] for row in rows] == ["run_failed"]
        item, = store.list_memory()
        assert item["run_id"] == run_id


def test_retryable_terminal_write_commits_one_memory_and_event(tmp_path, monkeypatch):
    with TestClient(create_app(tmp_path)):
        store = ResearchStore(tmp_path / "ledger.sqlite3")
        run_id = store.create("Retry a busy write", [], None, 1)
        emit = store.emit
        attempts = []

        def busy_once(*args, **kwargs):
            attempts.append(args)
            if len(attempts) == 1:
                error = sqlite3.OperationalError("database is locked")
                error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise error
            emit(*args, **kwargs)

        monkeypatch.setattr(store, "emit", busy_once)
        store.fail(run_id, "RUN_INTERRUPTED", "Interrupted")
        assert len(attempts) == 2
        rows, terminal = store.page(run_id, 0)
        assert terminal and [row["event_type"] for row in rows] == ["run_failed"]
        item, = store.list_memory()
        assert item["run_id"] == run_id
