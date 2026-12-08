from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from decimal import Decimal
import sqlite3
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.market.adapter import SupplyDailyBars
from backend.market.models import Bar

SYMBOL = "510300.SH"
FIRST = date(2024, 2, 8)
LAST = date(2024, 2, 19)
BODY = {"symbols": [SYMBOL], "start_date": FIRST.isoformat(), "end_date": LAST.isoformat()}


def bar(day, close):
    price = Decimal(close)
    return Bar(day, price, price, price, price, 100, price * 100, Decimal("0"),
               upper_limit=Decimal("6"), lower_limit=Decimal("3"), is_suspended=False)


class StubSource(SupplyDailyBars):
    def __init__(self, name):
        self.name = name
        self.days = [FIRST, LAST]
        self.rows = [bar(FIRST, "4"), bar(LAST, "4.1")]
        self.symbol_rows = {}
        self.failure = None
        self.calls = 0

    def trading_days(self, start, end):
        return [day for day in self.days if start <= day <= end]

    def bars(self, symbol, start, end, adjust):
        self.calls += 1
        if self.failure:
            raise self.failure
        rows = self.symbol_rows.get(symbol, self.rows)
        if adjust == "raw":
            return [replace(row, open=row.open * 2, high=row.high * 2, low=row.low * 2,
                            close=row.close * 2) for row in rows]
        return rows


@pytest.fixture
def setup(tmp_path):
    primary = StubSource("akshare")
    fallback = StubSource("baostock")
    with TestClient(create_app(tmp_path, primary, fallback)) as client:
        yield client, primary, fallback


def sync(client, key="sync", body=BODY):
    headers = {"X-Request-Id": "market-test"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/api/v1/market/sync", json=body, headers=headers)


def bars(client, **extra):
    return client.get("/api/v1/market/bars", params={
        "symbol": SYMBOL, "start_date": FIRST, "end_date": LAST, **extra,
    })


def test_sync_and_query_both_adjustments(setup):
    client, primary, fallback = setup
    response = sync(client)
    assert response.status_code == 200, response.text
    assert response.headers["X-Request-Id"] == "market-test"
    assert response.json() == {
        "market": "CN_ETF", "synced_symbols": [SYMBOL], "inserted_rows": 2,
        "updated_rows": 0, "latest_trade_date": LAST.isoformat(), "source_used": "akshare",
    }
    result = bars(client)
    assert result.status_code == 200
    assert result.headers["X-Request-Id"]
    assert result.json() == {
        "symbol": SYMBOL, "market": "CN_ETF", "adjust": "qfq",
        "bars": [
            {"trade_date": FIRST.isoformat(), "open": 4, "high": 4, "low": 4, "close": 4,
             "volume": 100, "amount": 400, "pct_chg": 0, "upper_limit": 6,
             "lower_limit": 3, "is_suspended": False},
            {"trade_date": LAST.isoformat(), "open": 4.1, "high": 4.1, "low": 4.1,
             "close": 4.1, "volume": 100, "amount": 410, "pct_chg": 0, "upper_limit": 6,
             "lower_limit": 3, "is_suspended": False},
        ],
    }
    assert bars(client, adjust="raw").json()["bars"][0]["close"] == 8
    assert fallback.calls == 0
    primary.rows[1] = bar(LAST, "4.2")
    result = sync(client, "refresh").json()
    assert (result["inserted_rows"], result["updated_rows"]) == (0, 1)
    assert bars(client).json()["bars"][1]["close"] == 4.2


@pytest.mark.parametrize(("bad", "issue"), [
    ([bar(LAST, "4")], "MISSING_TRADING_DAYS"),
    ([bar(FIRST, "4"), bar(LAST, "0")], "INVALID_OHLC"),
    ([bar(FIRST, "4"), replace(bar(LAST, "4"), high=Decimal("3"))], "INVALID_OHLC"),
    ([bar(FIRST, "4"), bar(LAST, "5.5")], "ADJUSTMENT_JUMP"),
    ([bar(FIRST, "4"), bar(FIRST, "4"), bar(LAST, "4")], "DUPLICATE_TRADING_DAY"),
])
def test_hygiene_preserves_clean_data(setup, bad, issue):
    client, primary, fallback = setup
    assert sync(client).status_code == 200
    before = bars(client).json()
    primary.rows = bad
    response = sync(client, "dirty")
    assert response.status_code == 422, response.text
    assert response.headers["X-Request-Id"] == "market-test"
    assert response.json()["code"] == "DATA_QUALITY_VIOLATION"
    assert response.json()["message"]
    assert issue in [detail["code"] for detail in response.json()["details"]]
    assert bars(client).json() == before
    assert fallback.calls == 0


def test_fallback_then_both_unavailable(setup):
    client, primary, fallback = setup
    primary.failure = TimeoutError("source timed out")
    result = sync(client)
    assert result.status_code == 200, result.text
    assert result.json()["source_used"] == "baostock"
    fallback.failure = OSError("offline")
    result = sync(client, "dual-outage")
    assert result.status_code == 502
    assert result.json()["code"] == "UPSTREAM_DATA_ERROR"


def test_concurrent_idempotency_and_conflicting_payload(setup):
    client, primary, _ = setup
    start = Barrier(2)

    def request():
        start.wait(timeout=5)
        return sync(client)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [future.result(timeout=15) for future in [pool.submit(request), pool.submit(request)]]
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert primary.calls == 2
    assert len(bars(client).json()["bars"]) == 2
    assert sync(client, body={**BODY, "end_date": "2024-02-20"}).status_code == 409


def test_restart_recovers_receipt_after_warehouse_commit(tmp_path):
    primary = StubSource("akshare")
    fallback = StubSource("baostock")
    with TestClient(create_app(tmp_path, primary, fallback)) as client:
        assert sync(client, "initial").status_code == 200
    with sqlite3.connect(tmp_path / "ledger.sqlite3") as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        db.execute(
            "UPDATE operation_receipt SET response_json = NULL WHERE idempotency_key = ?",
            ["initial"],
        )
    primary.failure = RuntimeError("must use persisted snapshot")
    with TestClient(create_app(tmp_path, primary, fallback)) as client:
        replay = sync(client, "initial")
        assert replay.status_code == 200, replay.text
        assert replay.json()["inserted_rows"] == 2
        assert len(bars(client).json()["bars"]) == 2
        assert primary.calls == 2
    with sqlite3.connect(tmp_path / "ledger.sqlite3") as db:
        assert db.execute("SELECT response_json FROM operation_receipt").fetchone()[0]


@pytest.mark.parametrize("bad_dates", [
    {"start_date": "2024-02-30"}, {"end_date": "2024-02-01"},
    {"start_date": "20240208"}, {"end_date": "invalid"},
])
def test_invalid_date_range(setup, bad_dates):
    client, primary, _ = setup
    for response in (sync(client, body={**BODY, **bad_dates}), bars(client, **bad_dates)):
        assert response.status_code == 400
        assert response.json()["code"] == "INVALID_DATE_RANGE"
    assert primary.calls == 0


def test_missing_key_unknown_symbol_and_us_contract(setup):
    client, primary, _ = setup
    missing_key = sync(client, None)
    assert missing_key.status_code == 400
    assert missing_key.json()["code"] == "MISSING_IDEMPOTENCY_KEY"
    result = bars(client, symbol="159915.SZ")
    assert result.status_code == 404
    assert result.json()["code"] == "SYMBOL_NOT_FOUND"
    assert sync(client, body={**BODY, "market": "US"}).status_code == 501
    assert primary.calls == 0


def test_qfq_window_boundary_does_not_bypass_gate(setup):
    client, primary, _ = setup
    primary.rows = [bar(FIRST, "4")]
    assert sync(client, body={**BODY, "end_date": FIRST.isoformat()}).status_code == 200
    primary.rows = [bar(LAST, "8")]
    result = sync(client, "append", {**BODY, "start_date": LAST.isoformat()})
    assert result.status_code == 422
    assert result.json()["details"][0]["code"] == "ADJUSTMENT_JUMP"
    assert len(bars(client).json()["bars"]) == 1


def test_one_dirty_symbol_aborts_the_entire_batch(setup):
    client, primary, _ = setup
    other = "159915.SZ"
    primary.symbol_rows[other] = [bar(FIRST, "4")]
    failed = sync(client, body={**BODY, "symbols": [SYMBOL, other]})
    assert failed.status_code == 422
    assert all(issue["symbol"] == other for issue in failed.json()["details"])
    assert bars(client).status_code == 404
    assert bars(client, symbol=other).status_code == 404

    primary.symbol_rows[other].append(bar(LAST, "4.1"))
    retried = sync(client, body={**BODY, "symbols": [other, SYMBOL, other]})
    assert retried.status_code == 200
    assert retried.json()["inserted_rows"] == 4


def test_closed_days_return_empty_window_for_known_symbol(setup):
    client, _, _ = setup
    assert sync(client).status_code == 200
    response = bars(client, start_date="2024-02-10", end_date="2024-02-11")
    assert response.status_code == 200
    assert response.json()["bars"] == []
