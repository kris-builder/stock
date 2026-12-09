import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent.evidence import EvidenceItem, utc_text
from backend.agent.llm import Completion
from backend.app import create_app

from test_quant_backtest import DAYS, SYMBOL, Source, sync


DEBATES = "/api/v1/risk/debates"
LATEST = "/api/v1/risk/overlays/latest"
AS_OF = date(2024, 2, 22)
PAYLOAD = {"symbols": [SYMBOL], "as_of_date": AS_OF.isoformat()}
KEY = {"Idempotency-Key": "debate-1"}
ROLES = ["QuantFactorAnalyst", "MacroSentimentAnalyst", "AnnouncementRiskAnalyst", "ChiefRiskOfficer"]


class EvidenceStub:
    def __init__(self, *, fail=False, empty=False):
        self.fail = fail
        self.empty = empty
        self.calls = []

    def fetch(self, symbols, as_of_date, horizon_days):
        self.calls.append((symbols, as_of_date, horizon_days))
        if self.fail:
            raise TimeoutError("source unavailable")
        if self.empty:
            return []
        return [EvidenceItem(
            "exchange_notice", "ETF exchange notice fixture", "Volatility increased in the cited period.",
            datetime.combine(as_of_date, datetime.min.time(), UTC), symbols, "https://example.invalid/notice/1",
        )]


class ModelStub:
    def __init__(self, patch=None, *, patch_chief=True):
        self.patch = patch or {}
        self.patch_chief = patch_chief
        self.calls = []

    def complete(self, model_profile, *, system, user):
        context = json.loads(user)
        self.calls.append((system, context))
        opinion = {
            "exposure_scale": "0.60",
            "symbol_caps": {SYMBOL: "0.25"},
            "rationale": "The exchange notice reports higher volatility.",
            "evidence_ids": [context["evidence"][0]["evidence_id"]],
        }
        if not self.patch_chief or "You are ChiefRiskOfficer" in system:
            opinion.update(self.patch)
        return Completion(json.dumps(opinion), 10, 5, 15, Decimal("0.0002"))


def start(client, *, key=KEY, payload=PAYLOAD):
    response = client.post(DEBATES, headers=key, json=payload)
    assert response.status_code == 202, response.text
    body = response.json()
    assert set(body) == {"debate_id", "status", "overlay"}
    return body


def trace(client, debate_id, *, last_event_id=None):
    headers = {"Last-Event-ID": last_event_id} if last_event_id is not None else {}
    response = client.get(f"{DEBATES}/{debate_id}/stream", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for frame in response.text.strip().split("\n\n"):
        if not frame.startswith("id: "):
            continue
        event_id, event, data = frame.splitlines()
        data = json.loads(data.removeprefix("data: "))
        assert event_id.removeprefix("id: ") == data["event_id"]
        events.append((event.removeprefix("event: "), data))
    return events


def test_debate_replays_events_and_hydrates_persisted_evidence(tmp_path):
    evidence, model = EvidenceStub(), ModelStub()
    app = create_app(tmp_path, evidence_provider=evidence, llm_provider=model)
    with TestClient(app) as client:
        initial = start(client)
        assert initial["status"] == "PENDING" and initial["overlay"] is None
        debate_id = initial["debate_id"]
        events = trace(client, debate_id)
        assert [name for name, _ in events] == [
            "evidence_fetched", *["expert_started", "expert_opinion"] * 4, "overlay_decided", "debate_completed",
        ]
        assert [event["role"] for name, event in events if name == "expert_opinion"] == ROLES
        assert [len(context["opinions"]) for _, context in model.calls] == [0, 1, 2, 3]
        terminal = events[-1][1]
        assert terminal["token_usage"] == {"prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60}
        assert terminal["estimated_cost_usd"] == "0.0008"
        assert trace(client, debate_id, last_event_id=events[2][1]["event_id"]) == events[3:]
        assert trace(client, debate_id, last_event_id=terminal["event_id"]) == []
        assert client.get(f"{DEBATES}/{debate_id}/stream", headers={"Last-Event-ID": "unknown"}).status_code == 422
        latest = client.get(LATEST, params={"symbol": SYMBOL.lower(), "as_of_date": AS_OF.isoformat()}).json()
        overlay = latest["overlay"]
        assert overlay == terminal["payload"]["overlay"]
        assert Decimal(overlay["exposure_scale"]) == Decimal("0.60")
        assert overlay["symbol_caps"] == {SYMBOL: "0.25"}
        record, = latest["evidence"]
        assert record["evidence_id"] == events[0][1]["evidence_ids"][0] == overlay["evidence_ids"][0]
        assert record["source"] == "exchange_notice"
        assert record["symbols"] == [SYMBOL]
        assert len(bytes.fromhex(record["content_hash"])) == 32
        assert client.get(LATEST).json() == latest
        assert client.get(LATEST, params={"symbol": "159915.SZ"}).json() == {"overlay": None, "evidence": []}
        assert start(client) == {"debate_id": debate_id, "status": "COMPLETED", "overlay": overlay}
        assert evidence.calls == [([SYMBOL], AS_OF, 30)]
        conflict = client.post(DEBATES, headers=KEY, json={**PAYLOAD, "horizon_days": 3})
        assert (conflict.status_code, conflict.json()["code"]) == (409, "IDEMPOTENCY_KEY_CONFLICT")
        second = start(client, key={"Idempotency-Key": "debate-2"})
        assert trace(client, second["debate_id"])[0][1]["evidence_ids"] == [record["evidence_id"]]

    with TestClient(create_app(tmp_path)) as client:
        assert trace(client, debate_id, last_event_id=events[-2][1]["event_id"]) == events[-1:]
        assert client.get(LATEST).json()["evidence"] == [record]


@pytest.mark.parametrize("output", ["fenced", "not JSON", "[]"])
def test_expert_response_json_format(tmp_path, output):
    class FormattedModel(ModelStub):
        def complete(self, *args, **kwargs):
            completion = super().complete(*args, **kwargs)
            content = f" \r\n```json\r\n{completion.content}\r\n``` \r\n" if output == "fenced" else output
            return replace(completion, content=content)

    with TestClient(create_app(tmp_path, evidence_provider=EvidenceStub(), llm_provider=FormattedModel())) as client:
        name, terminal = trace(client, start(client)["debate_id"])[-1]
        if output == "fenced":
            assert name == "debate_completed"
            assert terminal["payload"]["overlay"]["symbol_caps"] == {SYMBOL: "0.25"}
        else:
            assert name == "debate_failed"
            assert terminal["payload"]["status"] == 422
            assert terminal["payload"]["code"] == "INVALID_RISK_OVERLAY"


@pytest.mark.parametrize(("patch", "code", "chief"), [
    ({"evidence_ids": []}, "EVIDENCE_REQUIRED", True),
    ({"evidence_ids": ["fabricated"]}, "EVIDENCE_REQUIRED", True),
    ({"evidence_ids": [], "exposure_scale": "1", "symbol_caps": {}}, "EVIDENCE_REQUIRED", False),
    ({"exposure_scale": "1.5"}, "INVALID_RISK_OVERLAY", True),
    ({"exposure_scale": "-0.2"}, "INVALID_RISK_OVERLAY", True),
    ({"exposure_scale": "NaN"}, "INVALID_RISK_OVERLAY", True),
    ({"symbol_caps": {SYMBOL: "1.1"}}, "INVALID_RISK_OVERLAY", True),
    ({"expires_at": "2000-01-01T00:00:00Z"}, "INVALID_RISK_OVERLAY", True),
])
def test_invalid_opinions_fail_without_overlay(tmp_path, patch, code, chief):
    model = ModelStub(patch, patch_chief=chief)
    with TestClient(create_app(tmp_path, evidence_provider=EvidenceStub(), llm_provider=model)) as client:
        debate_id = start(client)["debate_id"]
        events = trace(client, debate_id)
        name, failure = events[-1]
        assert name == "debate_failed"
        assert failure["payload"]["status"] == 422 and failure["payload"]["code"] == code
        assert failure["role"] == (ROLES[-1] if chief else ROLES[0])
        assert not any(name == "overlay_decided" for name, _ in events)
        assert client.get(LATEST).json() == {"overlay": None, "evidence": []}
        assert start(client)["status"] == "FAILED"
    with closing(sqlite3.connect(tmp_path / "ledger.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM risk_overlay").fetchone()[0] == 0


@pytest.mark.parametrize(("fail", "status", "code"), [
    (True, 502, "EVIDENCE_SOURCE_ERROR"),
    (False, 422, "EVIDENCE_REQUIRED"),
])
def test_evidence_failure_never_reaches_experts(tmp_path, fail, status, code):
    model = ModelStub()
    evidence = EvidenceStub(fail=fail, empty=not fail)
    with TestClient(create_app(tmp_path, evidence_provider=evidence, llm_provider=model)) as client:
        debate_id = start(client)["debate_id"]
        name, failure = trace(client, debate_id)[-1]
        assert name == "debate_failed"
        assert (failure["payload"]["status"], failure["payload"]["code"]) == (status, code)
        assert client.get(LATEST).json() == {"overlay": None, "evidence": []}
    assert model.calls == []


def test_risk_request_errors(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        missing = client.post(DEBATES, json=PAYLOAD)
        assert (missing.status_code, missing.json()["code"]) == (400, "MISSING_IDEMPOTENCY_KEY")
        unknown = client.get(f"{DEBATES}/missing/stream")
        assert (unknown.status_code, unknown.json()["code"]) == (404, "DEBATE_NOT_FOUND")
        for invalid in ({"symbols": []}, {"as_of_date": "20240222"}, {"as_of_date": "2024-02-30"}):
            response = client.post(DEBATES, headers=KEY, json={**PAYLOAD, **invalid})
            assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_ERROR")
        assert client.get(LATEST, params={"as_of_date": "2024-2-2"}).status_code == 422


def test_evidence_uses_china_market_day_and_cannot_be_cited_by_another_debate(tmp_path):
    class BoundaryProvider:
        def fetch(self, symbols, as_of_date, horizon_days):
            return [
                EvidenceItem("exchange_notice", "Before cutover", "First observation",
                             "2024-02-21T17:00:00Z", symbols),
                EvidenceItem("exchange_notice", "After cutover", "Second observation",
                             "2024-02-22T17:00:00Z", symbols),
            ]

    model = ModelStub()
    with TestClient(create_app(tmp_path, evidence_provider=BoundaryProvider(), llm_provider=model)) as client:
        request = {**PAYLOAD, "horizon_days": 1}
        first = trace(client, start(client, payload=request)["debate_id"])
        assert first[-1][0] == "debate_completed"
        assert [record["title"] for record in model.calls[0][1]["evidence"]] == ["Before cutover"]
        model.patch = {"evidence_ids": first[0][1]["evidence_ids"]}
        next_day = {**request, "as_of_date": "2024-02-23"}
        second_id = start(client, key={"Idempotency-Key": "debate-2"}, payload=next_day)["debate_id"]
        second = trace(client, second_id)
        assert [record["title"] for record in model.calls[4][1]["evidence"]] == ["After cutover"]
        assert second[-1][0] == "debate_failed"
        assert second[-1][1]["payload"]["code"] == "EVIDENCE_REQUIRED"
        assert client.get(LATEST).json()["overlay"]["debate_id"] == first[0][1]["debate_id"]


def test_warehouse_provider_grounds_offline_opinions_without_future_bars(tmp_path, monkeypatch):
    monkeypatch.setenv("RESEARCH_DEFAULT_MODEL_PROFILE", "deepseek")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)
    source = Source()
    source.rows = [
        replace(bar, pct_chg=Decimal("-2.30"), volume=2000) if bar.trade_date == AS_OF
        else replace(bar, pct_chg=Decimal("25")) if bar.trade_date == DAYS[-1]
        else bar
        for bar in source.rows
    ]
    with TestClient(create_app(tmp_path, source, source)) as client:
        sync(client)
        events = trace(client, start(client)["debate_id"])
        assert events[-1][0] == "debate_completed"
        assert events[-1][1]["token_usage"]["total_tokens"] == 0
        assert [event["payload"]["mode"] for name, event in events if name == "expert_opinion"] == ["grounded"] * 4
        record, = client.get(LATEST).json()["evidence"]
        assert record["source"] == "duckdb_market_warehouse"
        assert "-2.30" in record["summary"] and "2.0000 times" in record["summary"]
        assert "Drawdown" in record["summary"] and "volatility" in record["summary"]
        assert str(DAYS[-1]) not in record["summary"] and "25.00000000%" not in record["summary"]


def test_latest_excludes_expired_and_finds_overlay_active_on_historical_date(tmp_path):
    with TestClient(create_app(tmp_path, evidence_provider=EvidenceStub(), llm_provider=ModelStub())) as client:
        debate_id = start(client)["debate_id"]
        assert trace(client, debate_id)[-1][0] == "debate_completed"
        old = datetime(2024, 2, 24, 18, tzinfo=UTC)
        with closing(sqlite3.connect(tmp_path / "ledger.sqlite3")) as db, db:
            db.execute(
                "UPDATE risk_overlay SET created_at = ?, expires_at = ? WHERE debate_id = ?",
                (utc_text(old), utc_text(old + timedelta(hours=2)), debate_id),
            )
        assert client.get(LATEST).json() == {"overlay": None, "evidence": []}
        assert client.get(LATEST, params={"as_of_date": AS_OF.isoformat()}).json()["overlay"] is None
        assert client.get(LATEST, params={"as_of_date": old.date().isoformat()}).json()["overlay"]["debate_id"] == debate_id


@pytest.mark.parametrize("upgrade", [False, True])
def test_migration_installs_risk_tables_on_fresh_and_006_ledgers(tmp_path, upgrade):
    ledger = tmp_path / "ledger.sqlite3"
    expected = {"evidence_record", "risk_debate", "risk_debate_event", "risk_overlay"}
    if upgrade:
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        with closing(sqlite3.connect(ledger)) as db, db:
            for migration in sorted(migrations.glob("00[1-6]_*.sqlite.sql")):
                db.executescript(migration.read_text("utf-8"))
            db.execute(
                "INSERT INTO research_run (id, prompt, universe_json, max_iterations, created_at, updated_at) "
                "VALUES ('old-run', 'Old hypothesis', '[]', 1, '2024-01-01Z', '2024-01-01Z')"
            )
            assert not expected & {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
    with TestClient(create_app(tmp_path)) as client:
        assert client.get(LATEST).json() == {"overlay": None, "evidence": []}
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert expected <= {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        if upgrade:
            assert db.execute("SELECT prompt FROM research_run WHERE id='old-run'").fetchone() == ("Old hypothesis",)
