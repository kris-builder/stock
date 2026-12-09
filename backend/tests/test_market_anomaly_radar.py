import json
import sqlite3
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app

from test_market_sync import FIRST, SYMBOL, StubSource, bar, sync

OTHER = "159915.SZ"
RADAR = "/api/v1/market/anomalies"
THRESHOLDS = {"pct_chg_abs": "0.02", "volume_ratio": "1.8", "drawdown_alert": "0.10"}


@pytest.fixture
def radar(tmp_path):
    source = StubSource("akshare")
    with TestClient(create_app(tmp_path, source, StubSource("baostock"))) as client:
        yield client, source, tmp_path / "ledger.sqlite3"


def seed_bars(client, source, sessions, final_rows):
    days = [FIRST + timedelta(days=offset) for offset in range(sessions)]
    source.days = days
    source.symbol_rows = {
        symbol: [bar(day, "4") for day in days[:-1]] + [replace(final, trade_date=days[-1])]
        for symbol, final in final_rows.items()
    }
    result = sync(client, body={
        "symbols": list(final_rows), "start_date": str(days[0]), "end_date": str(days[-1]),
    })
    assert result.status_code == 200, result.text
    return days[-1]


def test_price_and_volume_anomalies(radar):
    client, source, _ = radar
    target = seed_bars(client, source, 21, {
        SYMBOL: replace(bar(FIRST, "4"), pct_chg=Decimal("4"), volume=250),
        OTHER: replace(bar(FIRST, "3.92"), pct_chg=None, volume=180),
    })
    response = client.get(RADAR, params={"symbols": f" {SYMBOL.lower()}, {OTHER}, {SYMBOL}"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["as_of_date"] == str(target)
    assert result["thresholds"] == THRESHOLDS
    items = result["items"]
    assert len(items) == 4
    assert {
        (item["symbol"], item["anomaly_type"], item["severity"], item["metric_value"], item["threshold"])
        for item in items
    } == {
        (SYMBOL, "PRICE_SPIKE", "HIGH", "0.04000000", "0.02"),
        (SYMBOL, "VOLUME_SURGE", "HIGH", "2.50", "1.8"),
        (OTHER, "PRICE_DROP", "MEDIUM", "-0.02", "0.02"),
        (OTHER, "VOLUME_SURGE", "MEDIUM", "1.80", "1.8"),
    }
    for item in items:
        assert item["trade_date"] == str(target)
        assert item["portfolio_id"] is None
        assert item["summary"] and item["suggested_prompt"]


def test_short_history_and_quiet_dates(radar):
    client, source, _ = radar
    target = seed_bars(client, source, 20, {SYMBOL: replace(bar(FIRST, "4"), volume=1000)})
    for params, day in [({}, target), ({"as_of_date": str(FIRST)}, FIRST),
                        ({"as_of_date": str(target + timedelta(days=1))}, target + timedelta(days=1))]:
        response = client.get(RADAR, params=params)
        assert response.status_code == 200, response.text
        assert response.json() == {"as_of_date": str(day), "items": [], "thresholds": THRESHOLDS}


def test_portfolio_universe_and_as_of_snapshot(radar):
    client, source, ledger = radar
    final = replace(bar(FIRST, "4"), pct_chg=Decimal("2"))
    target = seed_bars(client, source, 3, {SYMBOL: final, OTHER: final})
    snapshot_day = target - timedelta(days=1)
    with sqlite3.connect(ledger) as db:
        db.execute(
            """INSERT INTO strategy
               (id, name, description, universe_json, benchmark_symbol, created_at, updated_at)
               VALUES ('strategy', 'test', '', ?, ?, '', '')""",
            (json.dumps([SYMBOL]), SYMBOL),
        )
        db.execute(
            "INSERT INTO strategy_version VALUES ('version', 'strategy', 1, '', '{}', '')",
        )
        db.execute(
            """INSERT INTO paper_portfolio
               VALUES ('portfolio', 'strategy', 'version', '100', '88', 'PAPER_ACTIVE', '', '')""",
        )
        db.executemany(
            """INSERT INTO paper_nav_snapshot
               VALUES ('portfolio', ?, '88', '0', '88', ?, '100', '100', '0.12', '4')""",
            [(str(snapshot_day), "-0.12"), (str(target + timedelta(days=1)), "0")],
        )

    for params, symbol in [({}, SYMBOL), ({"symbols": OTHER}, OTHER)]:
        response = client.get(RADAR, params={"portfolio_id": "portfolio", **params})
        assert response.status_code == 200, response.text
        assert response.json()["as_of_date"] == str(target)
        price, drawdown = response.json()["items"]
        assert (price["symbol"], price["anomaly_type"], price["severity"]) == (symbol, "PRICE_SPIKE", "MEDIUM")
        assert drawdown == {
            "symbol": None, "portfolio_id": "portfolio", "trade_date": str(snapshot_day),
            "anomaly_type": "DRAWDOWN_ALERT", "severity": "HIGH", "metric_value": "-0.12",
            "threshold": "0.10", "summary": drawdown["summary"], "suggested_prompt": drawdown["suggested_prompt"],
        }
        assert drawdown["summary"] and drawdown["suggested_prompt"]


def test_empty_warehouse(radar):
    client, _, _ = radar
    response = client.get(RADAR)
    assert response.status_code == 200, response.text
    assert response.json() == {"as_of_date": str(date.today()), "items": [], "thresholds": THRESHOLDS}


@pytest.mark.parametrize("invalid", ["20240208", "2024-02-30", "2024-2-08", ""])
def test_invalid_anomaly_date(radar, invalid):
    client, _, _ = radar
    response = client.get(RADAR, params={"as_of_date": invalid})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_DATE_RANGE"


def test_unknown_portfolio_with_explicit_symbols(radar):
    client, _, _ = radar
    response = client.get(RADAR, params={"portfolio_id": "missing", "symbols": SYMBOL})
    assert response.status_code == 404
    assert response.json()["code"] == "PORTFOLIO_NOT_FOUND"
