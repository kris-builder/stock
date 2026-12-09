import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from math import sin
from shutil import copytree

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.market.models import Bar
from backend.quant import ml_engine, ml_gate
from backend.quant.backtest import MarketHistory
from backend.quant.ml_requests import MLCreateRequest
from test_ml_alpha import BASE, FIRST_SIGNAL, UNIVERSE, Source, _created, _error, _payload, _private_data_absent
from test_risk_debate import EvidenceStub, ModelStub, start, trace


DAYS = [
    day for offset in range(450)
    if (day := date(2024, 1, 2) + timedelta(days=offset)).weekday() < 5
]
MINIMUM = FIRST_SIGNAL + 1 + 270
PAPER = "/api/v1/paper/portfolios"


class LongSource(Source):
    def trading_days(self, start, end):
        return [day for day in DAYS if start <= day <= end]

    def bars(self, symbol, start, end, adjust):
        index = UNIVERSE.index(symbol)
        rows = []
        for step, day in enumerate(DAYS):
            if not start <= day <= end:
                continue
            price = 3 + index * 0.2 + step * (0.003 + index * 0.005) + 0.07 * sin(step / 3 + index)
            if index and adjust == "qfq" and self.change_after is not None and day > self.change_after:
                price *= 1 + index * 0.02
            close = Decimal(f"{price:.6f}")
            spread = Decimal("0.01")
            volume = 100000 + 1000 * ((step + index) % 9)
            rows.append(Bar(day, close, close + spread, close - spread, close, volume, close * volume, None))
        return rows


def sync(client, *, first=DAYS[0], key="load"):
    response = client.post("/api/v1/market/sync", headers={"Idempotency-Key": key}, json={
        "start_date": str(first), "end_date": str(DAYS[-1]), "symbols": UNIVERSE,
    })
    assert response.status_code == 200, response.text
    return response.json()


def train(client, **options):
    response = client.post(BASE, headers={"Idempotency-Key": "train"}, json=_payload(
        **{"start_date": str(DAYS[0]), "end_date": str(DAYS[MINIMUM - 1]), **options},
    ))
    return _created(response)


def promote(client, path, *, cash="100000.00", key="train"):
    headers = {"Idempotency-Key": key} if key is not None else {}
    return client.post(f"{path}/promote", headers=headers, json={"initial_cash": cash})


def checked(response):
    assert response.status_code == 200, response.text
    _private_data_absent(response)
    return response.json()


def test_evaluate_minimum_and_promotion_errors(tmp_path):
    source = LongSource()
    with TestClient(create_app(tmp_path, source, source)) as client:
        missing = f"{BASE}/missing"
        _error(client.post(f"{missing}/evaluate"), 404, "ML_MODEL_NOT_FOUND")
        _error(promote(client, missing), 404, "ML_MODEL_NOT_FOUND")
        for key in (None, " "):
            _error(promote(client, missing, key=key), 400, "MISSING_IDEMPOTENCY_KEY")
        for cash in ("0", "-1", "NaN", 100):
            _error(promote(client, missing, cash=cash), 422, "VALIDATION_ERROR")

        sync(client)
        model = train(client, end_date=str(DAYS[MINIMUM - 2]), retrain_every_days=20)
        path = f"{BASE}/{model['model_id']}"
        _error(client.post(f"{path}/evaluate", json={}), 422, "INSUFFICIENT_MARKET_DATA")
        assert checked(client.get(path)) == model
        _error(promote(client, path), 422, "GATE_NOT_PASSED")


def test_lightgbm_gate_failure_reports_perturbations_and_reasons(tmp_path):
    source = LongSource()
    with TestClient(create_app(tmp_path, source, source)) as client:
        sync(client)
        model = train(client, model_type="lightgbm", min_score="1", retrain_every_days=60,
                      hyperparams={"n_estimators": 10, "learning_rate": 0.5})
        path = f"{BASE}/{model['model_id']}"
        evaluated = checked(client.post(f"{path}/evaluate"))
        assert evaluated["status"] == "GATE_FAILED"
        assert checked(client.get(path)) == evaluated
        gate = evaluated["gate"]
        assert gate["passed"] is False
        assert set(gate["reasons"]) == {
            "OOS Sharpe < 0.8 and OOS annualized excess return <= 0", "OOS filled trades < 6",
        }
        variants = gate["robustness"]["variants"]
        assert {(x["param"], x["factor"], x["value"]) for x in variants} == {
            ("retrain_every_days", "0.9", "54"), ("horizon_days", "0.9", "4"), ("horizon_days", "1.1", "6"),
            ("n_estimators", "1.1", "11"), ("learning_rate", "0.9", "0.45"), ("learning_rate", "1.1", "0.5"),
        }
        assert all(Decimal(x["sharpe_ratio"]) == Decimal(x["total_return"]) == 0 and x["passed"] for x in variants)
        response = promote(client, path)
        _error(response, 422, "GATE_NOT_PASSED")
        assert response.json()["details"] == [{"reason": reason} for reason in gate["reasons"]]


@pytest.mark.parametrize(("sharpe", "changed_sharpe", "changed_return", "drawdown", "variant_ok", "gate_ok"), [
    ("1", "0.6", "-0.149", "0.15", True, True),
    ("1", "0.5999", "0", "0.15", False, False),
    ("1", "1", "-0.15", "0.15", False, False),
    ("0", "-0.001", "0", "0.15", False, False),
    ("-1", "-1", "0", "0.15", True, True),
    ("1", "1", "0", "0.1501", True, False),
])
def test_gate_thresholds(monkeypatch, sharpe, changed_sharpe, changed_return, drawdown, variant_ok, gate_ok):
    metrics = {
        "sharpe_ratio": Decimal(sharpe), "total_return": Decimal("0.1"),
        "max_drawdown": Decimal(drawdown), "excess_annualized_return": Decimal("0.01"), "total_trades": 6,
    }
    changed = {**metrics, "sharpe_ratio": Decimal(changed_sharpe), "total_return": Decimal(changed_return)}
    config = MLCreateRequest.model_validate(_payload())
    monkeypatch.setattr(ml_gate, "ml_oos_metrics", lambda market, active: metrics if active is config else changed)
    report = ml_gate.evaluate_ml_gate(MarketHistory(DAYS[:MINIMUM], {}, {}, {}), config)
    assert report["passed"] is gate_ok
    assert {item["passed"] for item in report["robustness"]["variants"]} == {variant_ok}


@pytest.fixture
def promoted_model(tmp_path):
    root = tmp_path / "original"
    source = LongSource()
    with TestClient(create_app(root, source, source)) as client:
        sync(client)
        model = train(client, retrain_every_days=5)
        path = f"{BASE}/{model['model_id']}"
        evaluated = checked(client.post(f"{path}/evaluate", json={}))
        assert evaluated["status"] == "VERIFIED", evaluated["gate"]
        assert evaluated["gate"]["passed"] and not evaluated["gate"]["reasons"]
        assert checked(client.get(path)) == evaluated
        variants = evaluated["gate"]["robustness"]["variants"]
        assert {(x["param"], x["factor"], x["value"]) for x in variants} == {
            ("retrain_every_days", "1.1", "6"), ("horizon_days", "0.9", "4"), ("horizon_days", "1.1", "6"),
            ("alpha", "0.9", "0.9"), ("alpha", "1.1", "1.1"),
        }
        assert all(x["passed"] and Decimal(x["sharpe_ratio"]).is_finite()
                   and Decimal(x["total_return"]).is_finite() for x in variants)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, replay = pool.map(lambda _: promote(client, path), range(2))
        active = checked(first)
        assert replay.status_code == 200 and replay.content == first.content
        assert set(active) == {"portfolio_id", "strategy_id", "version_id", "model_id", "status"}
        assert active["model_id"] == model["model_id"]
        assert active["status"] == "PAPER_ACTIVE"
        verified = checked(client.get(path))
        assert verified == {**evaluated, **{field: active[field] for field in ("strategy_id", "version_id", "status")}}
        _error(promote(client, path, cash="9999"), 409, "IDEMPOTENCY_KEY_CONFLICT")
        _error(promote(client, path, key="fresh"), 409, "ALREADY_ACTIVE")
        _error(client.post(f"{path}/evaluate"), 409, "ALREADY_ACTIVE")
        account, = checked(client.get(PAPER))["items"]
        assert account["cash"] == "100000.00"
        assert all(account[field] == active[field] for field in ("strategy_id", "version_id", "portfolio_id", "status"))

    with sqlite3.connect(root / "ledger.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM strategy").fetchone() == (1,)
        assert db.execute(
            "SELECT version_no, code, json_extract(params_json, '$.ml_model_id') FROM strategy_version",
        ).fetchone() == (1, "# ML-backed strategy", model["model_id"])
        assert db.execute("SELECT count(*) FROM operation_receipt WHERE actor_scope = 'ml.promote'").fetchone() == (1,)
    return root, active


def test_paper_eod_causal_refit_overlay_and_replay(tmp_path, promoted_model, monkeypatch):
    root, active = promoted_model
    portfolio_path = f"{PAPER}/{active['portfolio_id']}"
    other = tmp_path / "perturbed"
    copytree(root, other)
    session_days = DAYS[FIRST_SIGNAL:FIRST_SIGNAL + 7]
    overlay_day = session_days[1]
    fit_inputs = []
    fit = ml_engine._fit

    def record_fit(model_type, hyperparams, features, labels):
        fit_inputs.append((features.copy(), labels.copy()))
        return fit(model_type, hyperparams, features, labels)

    monkeypatch.setattr(ml_engine, "_fit", record_fit)
    runs = []
    for directory, varied in ((root, False), (other, True)):
        source = LongSource(change_after=session_days[-2] if varied else None)
        model = ModelStub({"exposure_scale": "0.50", "symbol_caps": {}}, patch_chief=False)
        app = create_app(directory, source, source, llm_provider=model, evidence_provider=EvidenceStub())
        with TestClient(app) as client:
            if varied:
                sync(client, first=session_days[-1], key="perturb")
            debate = start(client, payload={"symbols": [UNIVERSE[0]], "as_of_date": str(overlay_day)})
            overlay = trace(client, debate["debate_id"])[-1][1]["payload"]["overlay"]

            fit_inputs.clear()
            results = []
            for day in session_days:
                data = {"as_of_date": str(day), "apply_risk_overlay": True}
                result = client.post(f"{portfolio_path}/run-eod", headers={"Idempotency-Key": str(day)}, json=data)
                body = checked(result)
                replay = client.post(f"{portfolio_path}/run-eod", headers={"Idempotency-Key": str(day)}, json=data)
                assert replay.content == result.content
                results.append(body)
            assert not results[0]["orders"] and Decimal(results[0]["snapshot"]["cash"]) == 100000
            assert results[1]["applied_overlay"] == overlay
            assert results[1]["attribution_summary"]["overlay_applied"] is True
            assert any(order["status"] == "FILLED" for order in results[1]["orders"])
            assert checked(client.get(f"{portfolio_path}/reviews"))["items"] == [
                result["attribution_summary"] for result in reversed(results)
            ]
        assert len(fit_inputs) == 6
        assert [len(labels) for _, labels in fit_inputs] == [40 * len(UNIVERSE)] * 5 + [45 * len(UNIVERSE)]
        for features, labels in fit_inputs[1:5]:
            np.testing.assert_array_equal(features, fit_inputs[0][0])
            np.testing.assert_array_equal(labels, fit_inputs[0][1])
        outcomes = [
            (result["snapshot"], [{k: v for k, v in order.items() if k != "order_id"} for order in result["orders"]])
            for result in results
        ]
        runs.append((outcomes, fit_inputs.copy()))

    assert runs[0][0] == runs[1][0]
    for left, right in zip(runs[0][1], runs[1][1], strict=True):
        np.testing.assert_array_equal(left[0], right[0])
        np.testing.assert_array_equal(left[1], right[1])
