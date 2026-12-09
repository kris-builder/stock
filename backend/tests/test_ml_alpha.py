import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from math import sin

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.market.adapter import SupplyDailyBars
from backend.market.models import Bar
from backend.market.store import MarketStore
from backend.quant import ml_engine

UNIVERSE = ["510300.SH", "510500.SH", "518880.SH", "513100.SH", "159915.SZ"]
DAYS = [
    day for offset in range(112)
    if (day := date(2024, 1, 2) + timedelta(days=offset)).weekday() < 5
]
BASE = "/api/v1/ml/models"
WINDOW = 40
HORIZON = 5
FIRST_SIGNAL = WINDOW + HORIZON - 1


class Source(SupplyDailyBars):
    name = "fixture"

    def __init__(self, *, constant=False, change_after=None):
        self.constant = constant
        self.change_after = change_after

    def trading_days(self, start, end):
        return [day for day in DAYS if start <= day <= end]

    def bars(self, symbol, start, end, adjust):
        index = UNIVERSE.index(symbol)
        result = []
        for step, day in enumerate(DAYS):
            if not start <= day <= end:
                continue
            if self.constant:
                price, volume = Decimal("4"), 100000
            else:
                value = 3 + index * 0.2 + step * (0.009 + index * 0.003) + 0.07 * sin(step / 3 + index)
                if adjust == "qfq" and self.change_after is not None and day > self.change_after:
                    value *= 1 + (index + 1) * 0.015
                price, volume = Decimal(f"{value:.6f}"), 100000 + 1000 * ((step + index) % 9)
            spread = Decimal("0.01")
            result.append(Bar(
                day, price, price + spread, price - spread, price, volume, price * volume, None,
            ))
        return result


def _payload(**options):
    return {
        "name": "ETF 轮动", "model_type": "ridge", "universe": UNIVERSE,
        "start_date": DAYS[0].isoformat(), "end_date": DAYS[-1].isoformat(),
        "train_window_days": WINDOW, "retrain_every_days": 5,
        **options,
    }


def _sync(client):
    payload = _payload()
    response = client.post("/api/v1/market/sync", headers={"Idempotency-Key": "load"}, json={
        field: payload[field] for field in ("start_date", "end_date")
    } | {"symbols": UNIVERSE})
    assert response.status_code == 200, response.text


def _train(client, key="train", **options):
    headers = {"Idempotency-Key": key} if key is not None else {}
    return client.post(BASE, headers=headers, json=_payload(**options))


def _created(response):
    assert response.status_code == 201, response.text
    return response.json()


def _error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def _private_data_absent(response):
    for key in ("formula", "scaler", "mean_", "var_", "scale_", "statistics_", "feature_matrix"):
        assert f'"{key}"' not in response.text


@pytest.mark.parametrize(("model_type", "mode"), [("ridge", "expanding"), ("lightgbm", "rolling")])
def test_train_list_detail_and_restart(tmp_path, model_type, mode):
    source = Source()
    with TestClient(create_app(tmp_path, source, source)) as client:
        _sync(client)
        response = _train(client, model_type=model_type, window_mode=mode)
        report = _created(response)
        _private_data_absent(response)

    with TestClient(create_app(tmp_path, source, source)) as client:
        detail = client.get(f'{BASE}/{report["model_id"]}')
        listing = client.get(BASE)
        assert detail.status_code == listing.status_code == 200
        assert detail.json() == report
        for response in (detail, listing):
            _private_data_absent(response)

    assert report["status"] == "TRAINED"
    assert report["model_type"] == model_type
    assert report["gate"] is report["strategy_id"] is report["version_id"] is None
    assert report["created_at"].endswith("Z")
    assert report["config"]["hyperparams"] == (
        {"alpha": 1.0} if model_type == "ridge" else {
            "n_estimators": 60, "learning_rate": 0.05, "max_depth": 3, "num_leaves": 7, "min_child_samples": 10,
        }
    )
    assert set(report["oos_summary"]) == {"total_return", "annualized_return", "sharpe_ratio", "max_drawdown"}
    assert all(isinstance(value, str) and Decimal(value).is_finite() for value in report["oos_summary"].values())
    diagnostics = report["diagnostics"]
    assert diagnostics["valid_ic_days"] > 2
    assert diagnostics["is_ic_mean"] is not None
    if diagnostics["oos_ic_mean"] is not None:
        assert float(diagnostics["ic_decay"]) == pytest.approx(
            float(diagnostics["is_ic_mean"]) - float(diagnostics["oos_ic_mean"])
        )
    top = diagnostics["top_features"]
    assert len(top) == 8
    assert all(set(feature) == {"feature_name", "label", "importance"} for feature in top)
    assert all(any("\u4e00" <= char <= "\u9fff" for char in feature["label"]) for feature in top)
    weights = [Decimal(feature["importance"]) for feature in top]
    assert weights == sorted(weights, reverse=True)
    assert all(weight >= 0 for weight in weights)
    assert sum(weights) <= Decimal("1.000000000000001")

    curve = report["equity_curve"]
    assert [point["trade_date"] for point in curve] == [day.isoformat() for day in DAYS[FIRST_SIGNAL + 1:]]
    assert Decimal(curve[-1]["equity"]) > Decimal(report["config"]["initial_cash"])
    benchmark = source.bars(UNIVERSE[0], DAYS[FIRST_SIGNAL], DAYS[FIRST_SIGNAL + 1], "qfq")
    expected = Decimal(report["config"]["initial_cash"]) * benchmark[1].close / benchmark[0].close
    assert Decimal(curve[0]["benchmark_equity"]) == pytest.approx(expected)
    assert set(curve[0]) == {"trade_date", "equity", "benchmark_equity", "drawdown", "cash"}
    refits = list(range(FIRST_SIGNAL, len(DAYS) - 1, 5))
    assert len(report["refit_audit"]) == diagnostics["refit_count"] == len(refits)
    for index, audit in zip(refits, report["refit_audit"]):
        start = index - HORIZON - WINDOW + 1 if mode == "rolling" else 0
        assert audit == {
            "signal_date": DAYS[index].isoformat(), "train_start_date": DAYS[start].isoformat(),
            "train_end_date": DAYS[index - HORIZON].isoformat(),
            "max_label_date": DAYS[index].isoformat(),
            "train_samples": (index - HORIZON - start + 1) * len(UNIVERSE),
        }
        assert audit["max_label_date"] <= audit["signal_date"]

    fields = (
        "model_id", "name", "model_type", "status", "universe", "start_date", "end_date",
        "oos_summary", "strategy_id", "version_id", "created_at",
    )
    assert listing.json() == {"items": [{
        **{field: report[field] for field in fields},
        "oos_rank_ic_mean": diagnostics["oos_rank_ic_mean"], "oos_rank_icir": diagnostics["oos_rank_icir"],
    }]}


@pytest.mark.parametrize("model_type", ["ridge", "lightgbm"])
def test_future_qfq_changes_do_not_change_earlier_targets(tmp_path, monkeypatch, model_type):
    cutoff = DAYS[FIRST_SIGNAL + 5]
    targets = {}
    step = ml_engine.step_session

    def observe(account, day, bars, *, weights):
        targets[day] = tuple((symbol, str(weight)) for symbol, weight in weights.items())
        return step(account, day, bars, weights=weights)

    monkeypatch.setattr(ml_engine, "step_session", observe)
    runs = []
    for directory, source in [("baseline", Source()), ("perturbed", Source(change_after=cutoff))]:
        targets.clear()
        with TestClient(create_app(tmp_path / directory, source, source)) as client:
            _sync(client)
            report = _created(_train(client, model_type=model_type))
        runs.append((
            {day: weights for day, weights in targets.items() if day <= DAYS[FIRST_SIGNAL + 6]},
            [audit for audit in report["refit_audit"] if audit["signal_date"] <= cutoff.isoformat()],
            report["equity_curve"][-1]["benchmark_equity"],
        ))

    baseline, perturbed = runs
    assert baseline[:2] == perturbed[:2]
    assert sum(bool(weights) for weights in baseline[0].values()) == 6
    assert len(baseline[1]) == 2
    assert baseline[2] != perturbed[2]


@pytest.mark.parametrize("options", [
    {"universe": UNIVERSE[:2]}, {"universe": [*UNIVERSE[:2], UNIVERSE[0].lower()]},
    {"top_k": 6}, {"max_weight": "0"}, {"min_score": "NaN"}, {"initial_cash": "0"},
    {"commission_rate": "1.1"}, {"hyperparams": {"n_estimators": 20}},
    {"hyperparams": {"alpha": 0}}, {"model_type": "lightgbm", "hyperparams": {"num_leaves": 64}},
])
def test_validation_errors(tmp_path, options):
    with TestClient(create_app(tmp_path)) as client:
        _error(_train(client, **options), 422, "VALIDATION_ERROR")


def test_short_history_and_minimum_length(tmp_path):
    source = Source()
    with TestClient(create_app(tmp_path, source, source)) as client:
        _sync(client)
        _error(_train(client, end_date=DAYS[WINDOW + HORIZON].isoformat()), 422, "INSUFFICIENT_MARKET_DATA")
        report = _created(_train(client, end_date=DAYS[WINDOW + HORIZON + 1].isoformat()))
        assert len(report["equity_curve"]) == 2
        assert report["diagnostics"]["valid_ic_days"] == 0
        assert report["diagnostics"]["oos_ic_mean"] is None


def test_one_valid_ic_day_has_no_icir(tmp_path):
    source = Source()
    with TestClient(create_app(tmp_path, source, source)) as client:
        _sync(client)
        report = _created(_train(client, end_date=DAYS[FIRST_SIGNAL + HORIZON].isoformat()))
    diagnostics = report["diagnostics"]
    assert diagnostics["valid_ic_days"] == 1
    assert diagnostics["oos_icir"] is diagnostics["oos_rank_icir"] is None


def test_degenerate_cross_sections_return_null_and_stay_in_cash(tmp_path):
    source = Source(constant=True)
    with TestClient(create_app(tmp_path, source, source)) as client:
        _sync(client)
        report = _created(_train(client, min_score="-1"))
    diagnostics = report["diagnostics"]
    assert diagnostics["valid_ic_days"] == 0
    for field in ("oos_ic_mean", "oos_rank_ic_mean", "oos_icir", "oos_rank_icir", "is_ic_mean", "ic_decay"):
        assert diagnostics[field] is None
    assert all(
        Decimal(point["cash"]) == Decimal(point["equity"]) == Decimal("100000.00")
        for point in report["equity_curve"]
    )


def test_idempotency_and_missing_model(tmp_path):
    source = Source()
    with TestClient(create_app(tmp_path, source, source)) as client:
        _sync(client)
        _error(_train(client, key=None), 400, "MISSING_IDEMPOTENCY_KEY")
        _error(_train(client, key=" "), 400, "MISSING_IDEMPOTENCY_KEY")
        _error(client.get(f"{BASE}/missing"), 404, "ML_MODEL_NOT_FOUND")
        # Simultaneous identical requests must converge on one persisted report.
        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = workers.map(lambda _: _created(_train(client)), range(2))
        assert first == second == _created(_train(client, hyperparams={"alpha": 1.0}))
        _error(_train(client, name="different"), 409, "IDEMPOTENCY_KEY_CONFLICT")
        assert len(client.get(BASE).json()["items"]) == 1
    with sqlite3.connect(tmp_path / "ledger.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM ml_model_run").fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM operation_receipt WHERE actor_scope = 'ml.create' AND response_json IS NOT NULL"
        ).fetchone() == (1,)


def test_migration_extends_existing_ledger(tmp_path):
    store = MarketStore(tmp_path)
    with sqlite3.connect(store.ledger) as db:
        db.execute("INSERT INTO operation_receipt VALUES ('market.sync', 'key', 'hash', 'req', 'receipt', '{}', 'now')")
    with TestClient(create_app(tmp_path)) as client:
        assert client.get(BASE).json() == {"items": []}
    with sqlite3.connect(store.ledger) as db:
        assert db.execute("SELECT receipt_id FROM operation_receipt").fetchall() == [("receipt",)]
        assert db.execute(
            "SELECT name FROM pragma_index_info('idx_ml_model_run_created_at')",
        ).fetchall() == [("created_at",)]
