import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.market.adapter import SupplyDailyBars
from backend.market.models import Bar
from backend.quant.matching import ExecutionTerms


BASE = "/api/v1/paper/portfolios"
SYMBOL = "510300.SH"
DAYS = [date.fromisoformat(day) for day in (
    "2024-01-29", "2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02", "2024-02-05",
)]
CODE = """
def generate_target_weights(history_df, current_positions, params):
    if history_df["close"].iloc[-1] == 10:
        return {"510300.SH": params["weight"]}
    return {}
"""


class Source(SupplyDailyBars):
    name = "paper-fixture"
    limit_up_on_signal_day = False

    def trading_days(self, start, end):
        return [day for day in DAYS if start <= day <= end]

    def bars(self, symbol, start, end, adjust):
        rows = []
        for index, day in enumerate(DAYS):
            if not start <= day <= end:
                continue
            adjusted = adjust == "qfq"
            opened = Decimal(10 + index) if adjusted else Decimal("4")
            closed = opened if adjusted else Decimal(("4", "5", "3", "3.5", "4", "4")[index])
            rows.append(Bar(
                day, opened, max(opened, closed), min(opened, closed), closed, 1000, None, None,
                opened if self.limit_up_on_signal_day and not adjusted and index == 1 else None,
                Decimal("4") if not adjusted and index == 2 else None,
                not adjusted and index == 3,
            ))
        return rows


def sync(client, symbol=SYMBOL):
    response = client.post("/api/v1/market/sync", headers={"Idempotency-Key": f"bars-{symbol}"}, json={
        "symbols": [symbol], "start_date": str(DAYS[0]), "end_date": str(DAYS[-1]),
    })
    assert response.status_code == 200, response.text


def promote(client, ledger, universe=(SYMBOL,)):
    result = client.post("/api/v1/strategies", json={
        "name": "ETF", "universe": list(universe), "code": CODE, "params": {"weight": 0.5},
    })
    assert result.status_code == 201, result.text
    strategy = result.json()
    strategy_id, version = strategy["strategy_id"], strategy["version_id"]
    # The completed Wave 3 gate is a precondition. The real promote route still verifies it.
    with closing(sqlite3.connect(ledger)) as db, db:
        db.execute("UPDATE strategy SET status = 'VERIFIED', trials_count = 1 WHERE id = ?", (strategy_id,))
        db.execute("INSERT INTO strategy_gate_attempt VALUES (?, 1)", (strategy_id,))
        db.execute("INSERT INTO backtest_report VALUES (?, ?, ?, ?)", (
            version, version, json.dumps({"gate": {"passed": True}, "trials_count": 1}), strategy["created_at"],
        ))
    response = client.post(f"/api/v1/strategies/{strategy_id}/promote",
                           headers={"Idempotency-Key": strategy_id},
                           json={"version_id": version, "initial_cash": "10000.00"})
    assert response.status_code == 200, response.text
    return response.json()["portfolio_id"]


@pytest.fixture
def setup(tmp_path):
    source = Source()
    ledger = tmp_path / "ledger.sqlite3"
    with TestClient(create_app(tmp_path, source, source), raise_server_exceptions=False) as client:
        sync(client)
        yield client, ledger, promote(client, ledger)


def settle(client, portfolio, day, key):
    headers = {"Idempotency-Key": key} if key is not None else {}
    return client.post(f"{BASE}/{portfolio}/run-eod", headers=headers, json={"as_of_date": str(day)})


def ok(response):
    assert response.status_code == 200, response.text
    assert response.headers["X-Request-Id"]
    return response.json()


def error(response, status, code):
    assert response.status_code == status, response.text
    assert response.headers["X-Request-Id"]
    assert set(response.json()) == {"code", "message", "details"}
    assert response.json()["code"] == code


def test_prior_qfq_raw_execution_freeze_and_dashboard(setup):
    client, ledger, portfolio = setup
    item, = ok(client.get(BASE))["items"]
    assert item["last_trade_date"] is None
    assert item["strategy_name"] == "ETF"
    assert item["total_equity"] == "10000.00"
    dashboard_url = f"{BASE}/{portfolio}/dashboard"
    assert ok(client.get(dashboard_url))["nav_curve"] == []

    first = ok(settle(client, portfolio, DAYS[0], "first"))
    assert first["settled"] is True
    assert first["orders"] == []
    assert Decimal(first["snapshot"]["benchmark_equity"]) == 10000

    buy = ok(settle(client, portfolio, DAYS[1], "buy"))
    order, = buy["orders"]
    assert set(order) == {"order_id", "trade_date", "symbol", "side", "requested_qty", "filled_qty",
                          "price", "commission", "slippage", "status", "reject_reason"}
    assert (order["side"], order["requested_qty"], order["filled_qty"], order["status"]) == (
        "BUY", 1250, 1200, "FILLED",
    )
    assert Decimal(order["price"]) == Decimal("4.002")
    assert Decimal(order["commission"]) == 5
    snapshot = buy["snapshot"]
    assert Decimal(snapshot["cash"]) == Decimal("5192.600")
    assert Decimal(snapshot["market_value"]) == 6000
    assert Decimal(snapshot["total_equity"]) == Decimal("11192.600")
    assert Decimal(snapshot["benchmark_equity"]) == 11000
    position, = ok(client.get(dashboard_url))["positions"]
    assert set(position) == {"symbol", "total_qty", "available_qty", "frozen_qty", "avg_cost", "last_price",
                             "market_value", "unrealized_pnl"}
    assert (position["total_qty"], position["available_qty"], position["frozen_qty"]) == (1200, 0, 1200)
    assert Decimal(position["unrealized_pnl"]) == Decimal("1192.600")
    assert Decimal(position["last_price"]) == 5
    assert Decimal(position["avg_cost"]).quantize(Decimal("0.000001")) == Decimal("4.006167")

    down = ok(settle(client, portfolio, DAYS[2], "down"))
    assert down["orders"][0]["reject_reason"] == "LIMIT_DOWN_SELL_REJECTED"
    position, = ok(client.get(dashboard_url))["positions"]
    assert (position["available_qty"], position["frozen_qty"]) == (1200, 0)
    stopped = ok(settle(client, portfolio, DAYS[3], "stopped"))
    assert stopped["orders"][0]["reject_reason"] == "SUSPENDED"
    sold = ok(settle(client, portfolio, DAYS[4], "sold"))
    assert sold["orders"][0]["filled_qty"] == 1200
    assert Decimal(sold["snapshot"]["cash"]) == Decimal("9985.200")

    dashboard = ok(client.get(dashboard_url))
    assert set(dashboard) == {"portfolio_id", "strategy_id", "version_id", "status", "cash", "total_equity",
                              "total_return", "max_drawdown", "positions", "nav_curve", "monthly_returns", "orders"}
    assert dashboard["positions"] == []
    assert dashboard["orders"] == [order, down["orders"][0], stopped["orders"][0], sold["orders"][0]]
    assert [point["trade_date"] for point in dashboard["nav_curve"]] == list(map(str, DAYS[:5]))
    assert Decimal(dashboard["max_drawdown"]) == Decimal(down["snapshot"]["drawdown"]) > 0
    assert Decimal(dashboard["total_return"]) == Decimal("-0.00148")
    january, february = dashboard["monthly_returns"]
    assert (january["year"], january["month"], Decimal(january["return_pct"])) == (2024, 1, Decimal("-0.12074"))
    assert (february["year"], february["month"]) == (2024, 2)
    assert Decimal(february["return_pct"]).quantize(Decimal("0.00001")) == Decimal("0.13564")
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT COUNT(*) FROM paper_fill").fetchone()[0] == 2
        assert db.execute("SELECT typeof(cash) FROM paper_portfolio").fetchone()[0] == "text"


def test_replay_conflicts_calendar_and_out_of_order(setup):
    client, _, portfolio = setup
    error(settle(client, portfolio, DAYS[1], None), 400, "MISSING_IDEMPOTENCY_KEY")
    error(settle(client, "missing", DAYS[1], "missing"), 404, "PORTFOLIO_NOT_FOUND")
    error(client.get(f"{BASE}/missing/dashboard"), 404, "PORTFOLIO_NOT_FOUND")
    error(settle(client, portfolio, "2024-02-03", "closed"), 409, "NOT_TRADING_DAY")
    original = ok(settle(client, portfolio, DAYS[1], "original"))
    error(settle(client, portfolio, DAYS[2], "original"), 409, "IDEMPOTENCY_KEY_CONFLICT")
    error(settle(client, "another-portfolio", DAYS[1], "original"), 409, "IDEMPOTENCY_KEY_CONFLICT")
    ok(settle(client, portfolio, DAYS[2], "advance"))
    assert ok(settle(client, portfolio, DAYS[1], "original")) == original
    assert ok(settle(client, portfolio, DAYS[1], "same-day")) == original
    error(settle(client, portfolio, DAYS[3], "same-day"), 409, "IDEMPOTENCY_KEY_CONFLICT")
    error(settle(client, portfolio, DAYS[0], "out-of-order"), 409, "OUT_OF_ORDER_SETTLEMENT_DATE")


def test_parallel_same_day_commits_one_set_of_trades(setup):
    client, ledger, portfolio = setup
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda key: ok(settle(client, portfolio, DAYS[1], key)), ["one", "one", "two"]))
    assert results[0] == results[1] == results[2]
    with closing(sqlite3.connect(ledger)) as db:
        for table in ("paper_order", "paper_fill", "paper_nav_snapshot"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1


def test_receipt_failure_rolls_back_entire_ledger_and_key_is_retryable(setup):
    client, ledger, portfolio = setup
    with closing(sqlite3.connect(ledger)) as db, db:
        db.execute("""
            CREATE TRIGGER block_receipt BEFORE INSERT ON operation_receipt
            WHEN NEW.idempotency_key = 'retry'
            BEGIN SELECT RAISE(ABORT, 'fixture failure'); END
        """)
    error(settle(client, portfolio, DAYS[1], "retry"), 500, "INTERNAL_ERROR")
    dashboard = ok(client.get(f"{BASE}/{portfolio}/dashboard"))
    assert dashboard["cash"] == "10000.00"
    assert dashboard["nav_curve"] == dashboard["orders"] == dashboard["positions"] == []
    with closing(sqlite3.connect(ledger)) as db, db:
        assert db.execute("SELECT COUNT(*) FROM paper_fill").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM operation_receipt WHERE idempotency_key = 'retry'").fetchone()[0] == 0
        db.execute("DROP TRIGGER block_receipt")
    assert ok(settle(client, portfolio, DAYS[1], "retry"))["orders"][0]["status"] == "FILLED"


def test_missing_raw_bars_block_settlement_and_limit_up_refuses_buy(tmp_path):
    source = Source()
    source.limit_up_on_signal_day = True
    extra_symbol = "510050.SH"
    with TestClient(create_app(tmp_path, source, source)) as client:
        sync(client)
        portfolio = promote(client, tmp_path / "ledger.sqlite3", (SYMBOL, extra_symbol))
        error(settle(client, portfolio, DAYS[1], "retry"), 422, "INSUFFICIENT_MARKET_DATA")
        assert ok(client.get(f"{BASE}/{portfolio}/dashboard"))["nav_curve"] == []

        sync(client, extra_symbol)
        result = ok(settle(client, portfolio, DAYS[1], "retry"))
        order, = result["orders"]
        assert (order["status"], order["reject_reason"], order["filled_qty"]) == (
            "REJECTED", "LIMIT_UP_BUY_REJECTED", 0,
        )
        assert result["snapshot"]["cash"] == "10000.00"


def test_migration_preserves_promoted_account_and_supports_custom_execution_terms(tmp_path):
    ledger = tmp_path / "ledger.sqlite3"
    migrations = Path(__file__).resolve().parents[1] / "migrations"
    with closing(sqlite3.connect(ledger)) as db, db:
        for version in ("001", "002", "003", "005"):
            path, = migrations.glob(f"{version}*.sqlite.sql")
            db.executescript(path.read_text("utf-8"))
        now = "2024-01-29T00:00:00Z"
        db.execute("INSERT INTO strategy VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   ("strategy", "ETF", "", "PAPER_ACTIVE", json.dumps([SYMBOL]), SYMBOL, 1, now, now))
        db.execute("INSERT INTO strategy_version VALUES (?, ?, ?, ?, ?, ?)",
                   ("version", "strategy", 1, CODE, '{"weight": 0.5}', now))
        db.execute("INSERT INTO paper_portfolio VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   ("legacy", "strategy", "version", "10000.00", "10000.00", "PAPER_ACTIVE", now, now))
        before = db.execute("SELECT * FROM paper_portfolio").fetchall()

    source = Source()
    terms = ExecutionTerms(Decimal("0.001"), Decimal("1"), 25)
    app = create_app(tmp_path, source, source, paper_execution_terms=terms)
    with TestClient(app) as client:
        with closing(sqlite3.connect(ledger)) as db:
            assert db.execute("SELECT * FROM paper_portfolio").fetchall() == before
        sync(client)
        original = ok(settle(client, "legacy", DAYS[1], "legacy"))
        fill, = original["orders"]
        assert Decimal(fill["price"]) == Decimal("4.01")
        assert Decimal(fill["commission"]) == Decimal("4.812")
    with TestClient(app) as client:
        assert ok(settle(client, "legacy", DAYS[1], "legacy")) == original
        assert ok(client.get(BASE))["items"][0]["last_trade_date"] == str(DAYS[1])
