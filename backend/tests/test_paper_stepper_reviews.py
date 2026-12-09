import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from backend.agent.evidence import utc_text
from backend.app import create_app
from backend.market.store import MIGRATIONS

from test_paper_trading import BASE, CODE, DAYS, SYMBOL, Source, error, ok, promote, settle, sync
from test_risk_debate import EvidenceStub, ModelStub, start, trace


def settle_with_overlay(client, portfolio, day, key):
    return client.post(f"{BASE}/{portfolio}/run-eod", headers={"Idempotency-Key": key}, json={
        "as_of_date": str(day), "apply_risk_overlay": True,
    })


def test_backtest_and_paper_match_decimal_strings_across_sessions(tmp_path):
    class OrderedHistorySource(Source):
        def bars(self, symbol, start, end, adjust):
            rows = super().bars(symbol, start, end, adjust)
            if symbol == SYMBOL and adjust == "qfq":
                return [replace(row, open=row.open + 1, high=row.high + 1, low=row.low + 1, close=row.close + 1)
                        for row in rows]
            return rows

    source = OrderedHistorySource()
    ledger = tmp_path / "ledger.sqlite3"
    with TestClient(create_app(tmp_path, source, source)) as client:
        extra_symbol = "510050.SH"
        sync(client)
        sync(client, extra_symbol)
        portfolio = promote(client, ledger, (SYMBOL, extra_symbol))
        account, = ok(client.get(BASE))["items"]
        backtest = ok(client.post(f"/api/v1/strategies/{account['strategy_id']}/backtest", json={
            "version_id": account["version_id"], "start_date": str(DAYS[0]), "end_date": str(DAYS[-1]),
            "initial_cash": "10000.00",
        }))
        trades, curve = [], []
        prior_equity = Decimal("10000.00")
        reviews = []
        for day in DAYS:
            result = ok(settle(client, portfolio, day, f"parity-{day}"))
            trades.extend({k: v for k, v in order.items() if k != "order_id"} for order in result["orders"])
            point = result["snapshot"]
            curve.append({
                "trade_date": point["trade_date"], "equity": point["total_equity"], "cash": point["cash"],
                "benchmark_equity": point["benchmark_equity"],
            })
            review = result["attribution_summary"]
            reviews.append(review)
            equity = Decimal(point["total_equity"])
            assert sum(Decimal(item["pnl"]) for item in (
                review["top_contributors"] + review["top_detractors"]
            )) == equity - prior_equity
            prior_equity = equity

        backtest_trades = [{k: v for k, v in order.items() if k != "order_id"} for order in backtest["trades"]]
        assert json.dumps(trades, sort_keys=True).encode() == json.dumps(backtest_trades, sort_keys=True).encode()
        assert curve == [{k: v for k, v in point.items() if k != "drawdown"} for point in backtest["equity_curve"]]
        assert {trade["side"] for trade in trades if trade["status"] == "FILLED"} == {"BUY", "SELL"}
        assert {trade["reject_reason"] for trade in trades if trade["status"] == "REJECTED"} == {
            "LIMIT_DOWN_SELL_REJECTED", "SUSPENDED",
        }
        assert ok(client.get(f"{BASE}/{portfolio}/reviews"))["items"] == reviews[::-1]
        assert ok(client.get(f"{BASE}/{portfolio}/reviews?limit=1"))["items"] == [reviews[-1]]


def test_overlay_review_and_replays_use_the_original_settlement(tmp_path):
    source = Source()
    model = ModelStub({"exposure_scale": "0.50", "symbol_caps": {SYMBOL: "0.40"}}, patch_chief=False)
    app = create_app(tmp_path, source, source, llm_provider=model, evidence_provider=EvidenceStub())
    ledger = tmp_path / "ledger.sqlite3"
    with TestClient(app) as client:
        sync(client)
        baseline, scaled = (promote(client, ledger) for _ in range(2))
        day = DAYS[1]
        debate = start(client, payload={"symbols": [SYMBOL], "as_of_date": str(day)})
        overlay = trace(client, debate["debate_id"])[-1][1]["payload"]["overlay"]
        model.patch = {"exposure_scale": "0.10", "symbol_caps": {}}
        unrelated = start(client, key={"Idempotency-Key": "unrelated"}, payload={
            "symbols": ["159915.SZ"], "as_of_date": str(day),
        })
        assert trace(client, unrelated["debate_id"])[-1][0] == "debate_completed"

        unscaled = ok(settle(client, baseline, day, "default"))
        original = settle_with_overlay(client, scaled, day, "scaled")
        result = ok(original)
        assert result["applied_overlay"] == overlay
        assert unscaled["applied_overlay"] is None
        assert unscaled["attribution_summary"]["overlay_applied"] is False
        buy, = result["orders"]
        for field in ("requested_qty", "filled_qty"):
            assert buy[field] * 2 == unscaled["orders"][0][field]
        review = result["attribution_summary"]
        assert review["overlay_applied"] is True
        contributor, = review["top_contributors"]
        assert contributor["symbol"] == SYMBOL
        assert Decimal(contributor["pnl"]) == Decimal("593.8")
        assert review["top_detractors"] == []
        assert Decimal(review["commission_total"]) == Decimal("5")
        assert Decimal(review["slippage_total"]) == Decimal("1.2")
        assert "¥10,593.80" in review["headline"]
        assert "50.00% 调整为 25.00%" in review["summary"]
        assert "¥6.20" in review["summary"]
        assert 2 <= len(review["suggested_prompts"]) <= 3

        with closing(sqlite3.connect(ledger)) as db, db:
            # Withdraw the live overlay. Replays must still return its original snapshot.
            db.execute("DELETE FROM risk_overlay WHERE id = ?", (overlay["overlay_id"],))
        error(settle(client, scaled, day, "scaled"), 409, "IDEMPOTENCY_KEY_CONFLICT")
        assert settle_with_overlay(client, scaled, day, "scaled").content == original.content
        assert settle(client, scaled, day, "same-day-new-key").content == original.content
        assert ok(client.get(f"{BASE}/{scaled}/reviews")) == {"items": [review]}
        with closing(sqlite3.connect(ledger)) as db:
            assert db.execute("SELECT COUNT(*) FROM attribution_review").fetchone()[0] == 2


def test_future_and_expired_overlays_are_not_used(tmp_path):
    source = Source()
    model = ModelStub({"exposure_scale": "0.50"})
    ledger = tmp_path / "ledger.sqlite3"
    with TestClient(create_app(tmp_path, source, source, llm_provider=model, evidence_provider=EvidenceStub())) as client:
        sync(client)
        portfolio = promote(client, ledger)
        for key, day in (("expired", DAYS[1]), ("future", DAYS[2])):
            debate = start(client, key={"Idempotency-Key": key}, payload={"symbols": [SYMBOL], "as_of_date": str(day)})
            assert trace(client, debate["debate_id"])[-1][0] == "debate_completed"
            if key == "expired":
                start_time = datetime.combine(day, datetime.min.time(), UTC)
                with closing(sqlite3.connect(ledger)) as db, db:
                    db.execute("UPDATE risk_overlay SET created_at = ?, expires_at = ? WHERE debate_id = ?", (
                        utc_text(start_time), utc_text(start_time + timedelta(hours=10)), debate["debate_id"],
                    ))
        result = ok(settle_with_overlay(client, portfolio, DAYS[1], "ignore"))
        assert result["applied_overlay"] is None
        assert result["attribution_summary"]["overlay_applied"] is False
        assert result["orders"][0]["requested_qty"] == 1250


def test_review_and_ledger_roll_back_when_receipt_insert_fails(tmp_path):
    source = Source()
    ledger = tmp_path / "ledger.sqlite3"
    with TestClient(create_app(tmp_path, source, source), raise_server_exceptions=False) as client:
        sync(client)
        portfolio = promote(client, ledger)
        with closing(sqlite3.connect(ledger)) as db, db:
            db.executescript("""
                CREATE TRIGGER fail_paper_receipt BEFORE INSERT ON operation_receipt
                WHEN NEW.actor_scope = 'paper.run-eod'
                BEGIN SELECT RAISE(ABORT, 'receipt failure'); END;
            """)
        error(settle(client, portfolio, DAYS[1], "retry"), 500, "INTERNAL_ERROR")
        assert ok(client.get(f"{BASE}/{portfolio}/reviews")) == {"items": []}
        assert ok(client.get(f"{BASE}/{portfolio}/dashboard"))["cash"] == "10000.00"
        with closing(sqlite3.connect(ledger)) as db, db:
            for table in ("paper_nav_snapshot", "paper_order", "paper_fill", "paper_position", "attribution_review"):
                assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
            db.execute("DROP TRIGGER fail_paper_receipt")
        assert ok(settle(client, portfolio, DAYS[1], "retry"))["attribution_summary"]["trade_date"] == str(DAYS[1])


@pytest.mark.parametrize("upgrade", [False, True], ids=["fresh", "from-007"])
def test_review_migration_and_legacy_receipts(tmp_path, upgrade):
    ledger = tmp_path / "ledger.sqlite3"
    now = "2024-01-29T00:00:00Z"
    day = str(DAYS[0])
    legacy = {
        "portfolio_id": "legacy", "as_of_date": day, "settled": True, "orders": [],
        "snapshot": {"trade_date": day, "cash": "10000.00", "market_value": "0", "total_equity": "10000.00",
                     "drawdown": "0", "benchmark_equity": "10000.00"},
    }
    if upgrade:
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            for migration in sorted(MIGRATIONS.glob("00[1-7]_*.sqlite.sql")):
                db.executescript(migration.read_text("utf-8-sig"))
            assert db.execute("SELECT name FROM sqlite_master WHERE name = 'risk_overlay'").fetchone()
            assert db.execute("SELECT name FROM sqlite_master WHERE name = 'attribution_review'").fetchone() is None
            db.execute("INSERT INTO strategy VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       ("strategy", "ETF", "", "PAPER_ACTIVE", json.dumps([SYMBOL]), SYMBOL, 1, now, now))
            db.execute("INSERT INTO strategy_version VALUES (?, ?, ?, ?, ?, ?)",
                       ("version", "strategy", 1, CODE, '{"weight": 0.5}', now))
            db.execute("INSERT INTO paper_portfolio VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       ("legacy", "strategy", "version", "10000.00", "10000.00", "PAPER_ACTIVE", now, now))
            db.execute("INSERT INTO paper_nav_snapshot VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       ("legacy", day, "10000.00", "0", "10000.00", "0", "10000.00", "10000.00", "0", "10"))
            old_hash = sha256(json.dumps(["legacy", day]).encode()).hexdigest()
            db.execute("""
                INSERT INTO operation_receipt
                (actor_scope, idempotency_key, request_hash, request_id, receipt_id, response_json, created_at)
                VALUES ('paper.run-eod', 'legacy-key', ?, 'legacy-request', 'legacy-receipt', ?, ?)
            """, (old_hash, json.dumps(legacy), now))

    source = Source()
    with TestClient(create_app(tmp_path, source, source)) as client:
        error(client.get(f"{BASE}/missing/reviews"), 404, "PORTFOLIO_NOT_FOUND")
        sync(client)
        portfolio = "legacy" if upgrade else promote(client, ledger)
        reviews = f"{BASE}/{portfolio}/reviews"
        error(client.get(reviews, params={"limit": 0}), 422, "VALIDATION_ERROR")
        error(client.get(reviews, params={"limit": 101}), 422, "VALIDATION_ERROR")
        if upgrade:
            expected = {**legacy, "applied_overlay": None, "attribution_summary": None}
            assert ok(settle(client, portfolio, DAYS[0], "legacy-key")) == expected
            assert ok(settle(client, portfolio, DAYS[0], "legacy-day")) == expected
            assert ok(client.get(reviews)) == {"items": []}
        result = ok(settle(client, portfolio, DAYS[1], "new-review"))
        assert ok(client.get(reviews)) == {"items": [result["attribution_summary"]]}
        with closing(sqlite3.connect(ledger)) as db:
            assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            assert db.execute("SELECT COUNT(*) FROM attribution_review").fetchone()[0] == 1
