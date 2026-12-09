import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.market.adapter import SupplyDailyBars
from backend.market.models import Bar
from backend.quant.matching import ExecutionTerms, Portfolio

SYMBOL = "510300.SH"
DAYS = [date(2024, 2, day) for day in (19, 20, 21, 22, 23, 26, 27)]
BASE = "/api/v1/strategies"
SIGNATURE = "def generate_target_weights(history_df, current_positions, params):\n"
BUY = SIGNATURE + '    return {"510300.SH": 0.5}\n'


def row(day, price="4", *, upper=None, lower=None, suspended=False):
    value = Decimal(price)
    return Bar(day, value, value, value, value, 1000, value * 1000, None,
               Decimal(upper) if upper else None, Decimal(lower) if lower else None, suspended)


class Source(SupplyDailyBars):
    name = "fixture"

    def __init__(self):
        self.rows = [row(day) for day in DAYS]
        self.raw = None

    def trading_days(self, start, end):
        return [day for day in DAYS if start <= day <= end]

    def bars(self, symbol, start, end, adjust):
        rows = self.raw if adjust == "raw" and self.raw is not None else self.rows
        return [item for item in rows if start <= item.trade_date <= end]


@pytest.fixture
def setup(tmp_path):
    source = Source()
    with TestClient(create_app(tmp_path, source, source)) as client:
        yield client, source


def sync(client, symbols=None):
    response = client.post("/api/v1/market/sync", headers={"Idempotency-Key": "load"}, json={
        "symbols": symbols or [SYMBOL], "start_date": str(DAYS[0]), "end_date": str(DAYS[-1]),
    })
    assert response.status_code == 200, response.text


def strategy(client, code=BUY, **kwargs):
    response = client.post(BASE, json={
        "name": "ETF", "universe": [SYMBOL], "code": code, **kwargs,
    })
    assert response.status_code == 201, response.text
    assert response.headers["X-Request-Id"]
    return response.json()


def backtest(client, created, **kwargs):
    response = client.post(f'{BASE}/{created["strategy_id"]}/backtest', headers={"X-Request-Id": "bt"}, json={
        "version_id": created["version_id"], "start_date": str(DAYS[0]), "end_date": str(DAYS[-1]),
        "initial_cash": "10000.00", **kwargs,
    })
    assert response.headers["X-Request-Id"] == "bt"
    return response


def error(response, status, code):
    assert response.status_code == status, response.text
    assert set(response.json()) == {"code", "message", "details"}
    assert response.json()["code"] == code


def test_strategy_versions_and_report_survive_restart(tmp_path):
    source = Source()
    with TestClient(create_app(tmp_path, source, source)) as client:
        sync(client)
        created = strategy(client, name="Trend", description="ETF signal", params={"period": 2})
        url = f'{BASE}/{created["strategy_id"]}'
        assert client.get(url).json()["latest_report"] is None
        response = client.post(f"{url}/versions", json={"code": BUY, "params": {"fraction": 0.5}})
        assert response.status_code == 201, response.text
        assert response.json()["version_no"] == 2
        report = backtest(client, created)
        assert report.status_code == 200, report.text
        assert report.json()["trials_count"] == 1
    with TestClient(create_app(tmp_path, source, source)) as client:
        detail = client.get(url).json()
        assert detail["description"] == "ETF signal"
        assert detail["latest_report"] == report.json()
        assert [version["params"] for version in detail["versions"]] == [{"fraction": 0.5}, {"period": 2}]
        assert client.get(BASE).json()["items"] == [{
            "strategy_id": created["strategy_id"], "name": "Trend", "status": "DRAFT",
            "latest_version_id": response.json()["version_id"], "latest_version_no": 2,
            "universe": [SYMBOL], "benchmark_symbol": SYMBOL, "trials_count": 1,
            "updated_at": client.get(BASE).json()["items"][0]["updated_at"],
        }]


def test_migration_upgrades_wave_one_receipt(tmp_path):
    source = Source()
    with TestClient(create_app(tmp_path, source, source)) as client:
        sync(client)
    with sqlite3.connect(tmp_path / "ledger.sqlite3") as db:
        for table in ("backtest_report", "strategy_version", "strategy"):
            db.execute(f"DROP TABLE IF EXISTS {table}")
        before = db.execute("SELECT * FROM operation_receipt").fetchall()
    with TestClient(create_app(tmp_path, source, source)) as client:
        strategy(client)
    with sqlite3.connect(tmp_path / "ledger.sqlite3") as db:
        assert db.execute("SELECT * FROM operation_receipt").fetchall() == before
        assert db.execute("SELECT version_no FROM strategy_version").fetchall() == [(1,)]
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)


def test_next_open_uses_raw_and_conserves_decimal_cash(setup):
    client, source = setup
    source.raw = [row(day, "4.1" if day != DAYS[0] else "4") for day in DAYS]
    sync(client)
    code = SIGNATURE + '''
    import numpy as np
    from math import sqrt
    close = history_df["close"]
    if np.mean(close.tail(2)) >= sqrt(16):
        return {"510300.SH": 0.5}
    return {}
'''
    created = strategy(client, code)
    response = backtest(client, created)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["status"] == "BACKTEST_ONLY"
    assert report["walk_forward"] is report["robustness"] is report["gate"] is None
    fill, = [trade for trade in report["trades"] if trade["status"] == "FILLED"]
    assert fill["trade_date"] == str(DAYS[1])
    assert fill["requested_qty"] == 1219 and fill["filled_qty"] == 1200
    assert Decimal(fill["price"]) == Decimal("4.10205")
    assert Decimal(fill["commission"]) == Decimal("5.00")
    assert Decimal(fill["slippage"]) == Decimal("0.00205")
    cash = Decimal("10000") - 1200 * Decimal("4.10205") - Decimal("5")
    assert Decimal(report["equity_curve"][1]["cash"]) == cash
    assert Decimal(report["metrics"]["ending_equity"]) == cash + 1200 * Decimal("4.1")
    assert report["metrics"]["total_trades"] == 1
    assert Decimal(report["monthly_returns"][0]["return_pct"]) == (cash + 4920) / 10000 - 1


def test_market_rejections_then_sell_after_unfreeze(setup):
    client, source = setup
    source.rows[1] = row(DAYS[1], upper="4")
    source.rows[3] = row(DAYS[3], lower="4")
    source.rows[4] = row(DAYS[4], suspended=True)
    sync(client)
    created = strategy(client, SIGNATURE + '''
    if len(history_df) <= 2:
        return {"510300.SH": 0.5}
    return {}
''')
    response = backtest(client, created, min_commission="1.00", commission_rate="0.001", slippage_bps=0)
    assert response.status_code == 200, response.text
    assert [(order["side"], order["status"], order["reject_reason"]) for order in response.json()["trades"]] == [
        ("BUY", "REJECTED", "LIMIT_UP_BUY_REJECTED"),
        ("BUY", "FILLED", None),
        ("SELL", "REJECTED", "LIMIT_DOWN_SELL_REJECTED"),
        ("SELL", "REJECTED", "SUSPENDED"),
        ("SELL", "FILLED", None),
    ]
    assert Decimal(response.json()["metrics"]["total_commission"]) == Decimal("9.6")


def test_same_day_sell_cannot_use_frozen_shares():
    # The HTTP backtest submits one target per day. Exercise the two orders
    # on the same day at the matching seam without adding an HTTP operation.
    account = Portfolio(Decimal("1000"), [SYMBOL], ExecutionTerms())
    bar = {"open": Decimal("4"), "is_suspended": False, "volume": 1000,
           "upper_limit": None, "lower_limit": None}
    account.start_day(DAYS[0])
    assert account.match(SYMBOL, "BUY", 100, bar)["filled_qty"] == 100
    cash = account.cash
    assert account.match(SYMBOL, "SELL", 100, bar)["reject_reason"] == "T_PLUS_1_FROZEN"
    assert account.cash == cash
    account.start_day(DAYS[1])
    assert account.match(SYMBOL, "SELL", 101, bar)["reject_reason"] == "INSUFFICIENT_AVAILABLE_QTY"
    assert account.match(SYMBOL, "SELL", 100, bar)["filled_qty"] == 100


def test_rate_based_commission_preserves_decimal_precision(setup):
    client, _ = setup
    sync(client)
    result = backtest(client, strategy(client), min_commission="0", slippage_bps=5)
    assert result.status_code == 200, result.text
    fill = next(trade for trade in result.json()["trades"] if trade["status"] == "FILLED")
    assert Decimal(fill["commission"]) == Decimal(fill["price"]) * fill["filled_qty"] * Decimal("0.0003")


def test_sandbox_checks_aggregate_weight_and_preserves_prior_report(setup):
    client, _ = setup
    sync(client, [SYMBOL, "510500.SH"])
    created = strategy(client, universe=[SYMBOL, "510500.SH"])
    result = backtest(client, created)
    assert result.status_code == 200, result.text
    url = f'{BASE}/{created["strategy_id"]}'
    bad = client.post(f"{url}/versions", json={
        "code": SIGNATURE + '    return {"510300.SH": 0.6, "510500.SH": 0.4000000000000001}\n',
    })
    assert bad.status_code == 201, bad.text
    error(backtest(client, created, version_id=bad.json()["version_id"]), 400, "SANDBOX_VIOLATION")
    detail = client.get(url).json()
    assert detail["trials_count"] == 2
    assert detail["latest_report"] == result.json()


@pytest.mark.parametrize(("cash", "reason"), [
    ("400.00", "LOT_SIZE_BELOW_100"),
    ("800.00", "INSUFFICIENT_CASH"),
])
def test_size_and_cash_guards(setup, cash, reason):
    client, _ = setup
    sync(client)
    created = strategy(client, SIGNATURE + '    return {"510300.SH": 1 if params["full"] else 0.5}\n',
                       params={"full": cash == "800.00"})
    response = backtest(client, created, initial_cash=cash)
    assert response.status_code == 200, response.text
    assert {trade["reject_reason"] for trade in response.json()["trades"]} == {reason}
    assert Decimal(response.json()["metrics"]["ending_equity"]) == Decimal(cash)


def test_sandbox_allows_forward_fill(setup):
    client, _ = setup
    sync(client)
    code = SIGNATURE + '    close = history_df["close"].ffill().iloc[-1]\n    return {"510300.SH": 0.5} if close > 0 else {}\n'
    response = backtest(client, strategy(client, code))
    assert response.status_code == 200, response.text


def test_sandbox_allows_append_astype_and_simple_lambda(setup):
    client, _ = setup
    sync(client)
    code = SIGNATURE + """    scores = []
    close = history_df["close"].astype(float).iloc[-1]
    scores.append(("510300.SH", close))
    ranked = sorted(scores, key=lambda item: item[1])
    return {ranked[0][0]: 0.5}
"""
    response = backtest(client, strategy(client, code))
    assert response.status_code == 200, response.text


def test_sandbox_allows_nan_checks_concat_and_merge(setup):
    client, _ = setup
    sync(client)
    code = "import numpy as np\nimport pandas as pd\n" + SIGNATURE + """    latest = history_df.tail(1)
    missing = pd.Series([np.nan], index=latest.index, name="factor")
    factors = pd.concat([latest[["symbol"]], missing], axis=1)
    merged = latest.merge(factors, on="symbol")
    if np.isnan(merged["factor"].iloc[0]):
        return {merged["symbol"].iloc[0]: 0.5}
    return {}
"""
    response = backtest(client, strategy(client, code))
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("code", [
    "import os\n" + BUY,
    SIGNATURE + '    open("orders.csv")\n    return {}\n',
    SIGNATURE + '    history_df.to_csv("orders.csv")\n    return {}\n',
    SIGNATURE + '    history_df["close"].bfill()\n    return {}\n',
    SIGNATURE + '    history_df.pivot_table(index="trade_date", columns="symbol", values="close")\n    return {}\n',
    SIGNATURE + "    sorted([1], key=lambda x=1: x)\n    return {}\n",
    SIGNATURE + "    sorted([1], key=lambda _x: _x)\n    return {}\n",
    SIGNATURE + "    try:\n        return {}\n    except:\n        return {}\n",
    SIGNATURE + '    return {"510300.SH": -0.1}\n',
    SIGNATURE + '    return {"510300.SH": 1.01}\n',
    SIGNATURE + '    return {"510500.SH": 0.5}\n',
    SIGNATURE + '    return {"510300.SH": float("nan")}\n',
    SIGNATURE + '    return {"510300.SH": True}\n',
    SIGNATURE + '    future = history_df.iloc[1]["close"]\n    return {}\n',
    SIGNATURE + '    future = history_df.loc[history_df["trade_date"] == "2024-02-20"].iloc[0]\n    return {}\n',
    "def generate_target_weights(history_df, params):\n    return {}\n",
])
def test_sandbox_violation(setup, code):
    client, _ = setup
    sync(client)
    created = strategy(client, code)
    error(backtest(client, created), 400, "SANDBOX_VIOLATION")
    assert client.get(f'{BASE}/{created["strategy_id"]}').json()["trials_count"] == 1


def test_sandbox_timeout(setup):
    client, _ = setup
    sync(client)
    created = strategy(client, SIGNATURE + "    while True:\n        pass\n")
    error(backtest(client, created), 408, "SANDBOX_TIMEOUT")
    assert backtest(client, strategy(client)).status_code == 200


def test_scope_validation_and_concurrent_version_numbers(setup):
    client, _ = setup
    created = strategy(client)
    other = strategy(client)
    url = f'{BASE}/{created["strategy_id"]}'
    error(client.get(f"{BASE}/unknown"), 404, "STRATEGY_NOT_FOUND")
    error(backtest(client, created, version_id=other["version_id"]), 404, "VERSION_NOT_FOUND")
    error(backtest(client, created, end_date="2024-02-18"), 400, "INVALID_DATE_RANGE")
    error(backtest(client, created), 422, "INSUFFICIENT_MARKET_DATA")
    error(backtest(client, created, initial_cash="NaN"), 422, "VALIDATION_ERROR")
    with ThreadPoolExecutor(4) as pool:
        responses = list(pool.map(lambda _: client.post(f"{url}/versions", json={"code": BUY}), range(4)))
    assert all(response.status_code == 201 for response in responses)
    assert {response.json()["version_no"] for response in responses} == {2, 3, 4, 5}
