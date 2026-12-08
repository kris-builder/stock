import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.market.adapter import SupplyDailyBars
from test_quant_backtest import BASE, SIGNATURE, SYMBOL, backtest, error, row, strategy


BENCHMARK = "510500.SH"
SIGNAL = SIGNATURE + '''
    if len(history_df) % 10 < 5:
        return {"510300.SH": params["weight"]}
    return {}
'''


class LongHistory(SupplyDailyBars):
    name = "walk-forward-fixture"

    def __init__(self):
        start = date(2023, 1, 3)
        days = [start + timedelta(days=i) for i in range(430)]
        self.days = [day for day in days if day.weekday() < 5][:300]
        self.asset = [row(day, str(4 + Decimal("0.012") * i)) for i, day in enumerate(self.days)]
        self.benchmark = [
            row(day, str(4 + Decimal("0.004") * climb))
            for day, climb in zip(self.days, [0] * 30 + list(range(1, 91)) + list(range(89, -1, -1)) + [0] * 90)
        ]

    def trading_days(self, start, end):
        return [day for day in self.days if start <= day <= end]

    def bars(self, symbol, start, end, adjust):
        return [item for item in (self.asset if symbol == SYMBOL else self.benchmark)
                if start <= item.trade_date <= end]


@pytest.fixture
def history(tmp_path):
    source = LongHistory()
    with TestClient(create_app(tmp_path, source, source)) as client:
        response = client.post("/api/v1/market/sync", headers={"Idempotency-Key": "history"}, json={
            "symbols": [SYMBOL, BENCHMARK], "start_date": str(source.days[0]), "end_date": str(source.days[-1]),
        })
        assert response.status_code == 200, response.text
        yield client, source.days


def evaluate(client, days, created):
    response = backtest(client, created, start_date=str(days[0]), end_date=str(days[-1]), walk_forward=True)
    assert response.status_code == 200, response.text
    return response.json()


def promote(client, created, key="promotion", **kwargs):
    headers = {"Idempotency-Key": key} if key is not None else {}
    return client.post(f'{BASE}/{created["strategy_id"]}/promote', headers=headers, json={
        "version_id": created["version_id"], "initial_cash": "10000.00", **kwargs,
    })


def test_walkforward_verification_and_atomic_promotion(history, tmp_path):
    client, days = history
    created = strategy(client, SIGNAL, benchmark_symbol=BENCHMARK, params={"weight": 0.5, "enabled": True})
    url = f'{BASE}/{created["strategy_id"]}'
    report = evaluate(client, days, created)
    assert report["status"] == "VERIFIED" and report["gate"] == {"passed": True, "reasons": []}
    assert report["trials_count"] == 1
    assert client.get(url).json()["status"] == "VERIFIED"
    assert client.get(url).json()["latest_report"] == report

    oos = report["walk_forward"]
    assert [(fold["is_start"], fold["is_end"], fold["oos_start"], fold["oos_end"]) for fold in oos["folds"]] == [
        (str(days[0]), str(days[start - 1]), str(days[start]), str(days[start + 89]))
        for start in (30, 120, 210)
    ]
    assert [point["trade_date"] for point in report["equity_curve"]] == list(map(str, days[30:]))
    assert all(Decimal(report["equity_curve"][i]["equity"]) > Decimal("10000") for i in (90, 180))
    fills = [trade for trade in report["trades"] if trade["status"] == "FILLED"]
    assert fills[0]["trade_date"] == str(days[30])
    assert fills[0]["side"] == "BUY"
    assert oos["oos_metrics"] == report["metrics"]
    assert oos["oos_metrics"]["total_trades"] == len(fills) >= 6
    assert oos["oos_metrics"]["max_underwater_days"] > 0
    assert {item["regime"]: item["days"] for item in oos["regime_breakdown"]} == {
        "BULL": 90, "BEAR": 90, "SIDEWAYS": 90,
    }
    assert report["robustness"]["passed"] is True
    assert {(item["param"], item["delta_pct"], item["perturbed_value"])
            for item in report["robustness"]["perturbations"]} == {
                ("weight", -10, "0.45"), ("weight", 10, "0.55"),
            }
    error(backtest(client, created, start_date=str(days[0]), end_date=str(days[6]), walk_forward=True),
          422, "INSUFFICIENT_MARKET_DATA")
    assert client.get(url).json()["status"] == "VERIFIED"

    error(promote(client, created, None), 400, "MISSING_IDEMPOTENCY_KEY")
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: promote(client, created), range(2)))
    assert all(response.status_code == 200 for response in responses)
    promoted = responses[0].json()
    assert responses[1].json() == promoted
    assert promoted == {
        "portfolio_id": promoted["portfolio_id"], "strategy_id": created["strategy_id"],
        "version_id": created["version_id"], "status": "PAPER_ACTIVE",
        "initial_cash": "10000.00", "created_at": promoted["created_at"],
    }
    assert responses[0].headers["X-Request-Id"]
    assert client.get(url).json()["status"] == "PAPER_ACTIVE"
    candidate = client.post(f"{url}/versions", json={"code": SIGNAL}).json()
    assert client.get(url).json()["status"] == "PAPER_ACTIVE"
    error(promote(client, candidate, "candidate"), 409, "GATE_NOT_PASSED")
    error(promote(client, created, "other-key"), 409, "ALREADY_ACTIVE")
    error(promote(client, created, initial_cash="20000"), 409, "IDEMPOTENCY_KEY_CONFLICT")
    other = strategy(client)
    error(promote(client, other), 409, "IDEMPOTENCY_KEY_CONFLICT")
    error(promote(client, {**created, "strategy_id": "missing"}, "missing"), 404, "STRATEGY_NOT_FOUND")
    with sqlite3.connect(tmp_path / "ledger.sqlite3") as db:
        assert db.execute("SELECT initial_cash, cash, status FROM paper_portfolio").fetchall() == [
            ("10000.00", "10000.00", "PAPER_ACTIVE"),
        ]
        assert db.execute("SELECT count(*) FROM operation_receipt WHERE actor_scope = 'strategy.promote'").fetchone() == (1,)


def test_fragile_int_parameter_fails_gate(history):
    client, days = history
    code = SIGNATURE + '''
    if params["period"] == 10 and len(history_df) % 10 < 5:
        return {"510300.SH": 0.5}
    return {}
'''
    created = strategy(client, code, benchmark_symbol=BENCHMARK, params={"period": 10, "label": "10"})
    report = evaluate(client, days, created)
    assert report["status"] == "GATE_FAILED"
    assert report["metrics"]["total_trades"] >= 6
    assert report["robustness"]["passed"] is False
    assert [Decimal(item["sharpe_drop_pct"]) for item in report["robustness"]["perturbations"]] == [100, 100]
    response = promote(client, created)
    error(response, 409, "GATE_NOT_PASSED")
    assert response.json()["details"] == [{"reason": reason} for reason in report["gate"]["reasons"]]
    assert client.get(f'{BASE}/{created["strategy_id"]}').json()["status"] == "GATE_FAILED"
    other = strategy(client, SIGNATURE + "    return None\n")
    error(backtest(client, other, start_date=str(days[0]), end_date=str(days[-1]), walk_forward=True),
          400, "SANDBOX_VIOLATION")
    response = promote(client, {**other, "version_id": created["version_id"]}, "foreign")
    error(response, 409, "GATE_NOT_PASSED")
    assert response.json()["details"] == []


def test_invalid_perturbations_fail_gate_without_fabricated_metrics(history):
    client, days = history
    code = SIGNATURE + '''
    if len(range(params["period"])) == 5 and len(history_df) % 10 < 5:
        return {"510300.SH": 0.5}
    return {}
'''
    created = strategy(client, code, benchmark_symbol=BENCHMARK, params={"period": 5})
    report = evaluate(client, days, created)
    assert report["status"] == "GATE_FAILED"
    assert report["robustness"]["passed"] is False
    assert report["robustness"]["perturbations"] == []
    for delta in ("-10%", "+10%"):
        assert any(f"period ({delta})" in reason and "SANDBOX_VIOLATION" in reason
                   for reason in report["gate"]["reasons"])
    error(promote(client, created), 409, "GATE_NOT_PASSED")


@pytest.mark.parametrize(("code", "rate", "reason"), [
    (SIGNAL.replace('params["weight"]', "0.5"), "0.20", "OOS maximum drawdown > 0.15"),
    (SIGNATURE + "    return {}\n", "0.0003", "OOS filled trades < 6"),
])
def test_oos_risk_and_trade_floors_block_promotion(history, code, rate, reason):
    client, days = history
    created = strategy(client, code, benchmark_symbol=BENCHMARK)
    result = backtest(
        client, created, start_date=str(days[0]), end_date=str(days[-1]),
        walk_forward=True, commission_rate=rate,
    )
    assert result.status_code == 200, result.text
    assert reason in result.json()["gate"]["reasons"]
    response = promote(client, created)
    error(response, 409, "GATE_NOT_PASSED")
    assert {"reason": reason} in response.json()["details"]


def test_basic_or_short_history_cannot_be_promoted(history):
    client, days = history
    created = strategy(client)
    filtered = dict(start_date=str(days[0]), end_date=str(days[6]))
    assert backtest(client, created, **filtered).json()["status"] == "BACKTEST_ONLY"
    error(backtest(client, created, walk_forward=True, **filtered), 422, "INSUFFICIENT_MARKET_DATA")
    error(promote(client, created), 409, "GATE_NOT_PASSED")


def test_migration_preserves_existing_strategy(tmp_path):
    migrations = Path(__file__).resolve().parents[1] / "migrations"
    db_path = tmp_path / "ledger.sqlite3"
    with sqlite3.connect(db_path) as db:
        for script in ("001_operation_receipt.sqlite.sql", "002_strategy.sqlite.sql"):
            db.executescript((migrations / script).read_text("utf-8-sig"))
        db.execute(
            "INSERT INTO strategy (id, name, description, universe_json, benchmark_symbol, created_at, updated_at) "
            "VALUES ('existing', 'Existing', '', '[]', ?, '2024-01-01T00:00:00Z', '2024-01-01T00:00:00Z')",
            (SYMBOL,),
        )
    with TestClient(create_app(tmp_path)) as client:
        assert client.get(f"{BASE}/existing").json()["status"] == "DRAFT"
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT count(*) FROM paper_portfolio").fetchone() == (0,)
