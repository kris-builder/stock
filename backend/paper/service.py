import json
import sqlite3
from concurrent.futures import Executor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal, localcontext
from hashlib import sha256
from itertools import groupby

import duckdb

from ..market.models import MarketError
from ..market.store import MIGRATIONS, MarketStore
from ..quant.backtest import _monthly_returns, _signal_rows
from ..quant.matching import ExecutionTerms, Portfolio, ZERO
from ..quant.sandbox import SandboxRunner
from ..quant.stepper import RiskOverlayConstraint, step_session
from ..quant.strategy_store import _json, _now, new_id
from .reviews import record_review, review_data


SETTLE_SCOPE = "paper.run-eod"
BENCHMARK = "510300.SH"
SNAPSHOT_FIELDS = ("trade_date", "cash", "market_value", "total_equity", "drawdown", "benchmark_equity")
ACCOUNT_QUERY = """
    SELECT p.id AS portfolio_id, p.strategy_id, s.name AS strategy_name,
           p.active_strategy_version_id AS version_id, p.status, p.cash, p.initial_cash,
           s.universe_json, n.trade_date AS last_trade_date, n.total_equity, n.max_drawdown
    FROM paper_portfolio p JOIN strategy s ON s.id = p.strategy_id
    LEFT JOIN paper_nav_snapshot n ON n.portfolio_id = p.id AND n.trade_date = (
        SELECT MAX(trade_date) FROM paper_nav_snapshot WHERE portfolio_id = p.id
    )
"""


class PaperTradingService:
    def __init__(self, store: MarketStore, writer: Executor, sandbox: SandboxRunner, terms: ExecutionTerms):
        self.store = store
        self.writer = writer
        self.sandbox = sandbox
        self.terms = replace(terms, fill_on="open")
        with closing(sqlite3.connect(store.ledger)) as db:
            for migration in (
                "004_paper_trading.sqlite.sql", "008_attribution_review.sqlite.sql", "009_ml_model.sqlite.sql",
            ):
                db.executescript((MIGRATIONS / migration).read_text("utf-8"))

    @contextmanager
    def _db(self, *, write=False):
        with closing(sqlite3.connect(self.store.ledger)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    @staticmethod
    def _account(db, portfolio_id):
        row = db.execute(ACCOUNT_QUERY + " WHERE p.id = ?", (portfolio_id,)).fetchone()
        if row is None:
            raise MarketError(404, "PORTFOLIO_NOT_FOUND", "Paper portfolio does not exist")
        return row

    @staticmethod
    def _overview(account):
        equity = account["total_equity"] or account["cash"]
        return {
            **{key: account[key] for key in ("portfolio_id", "strategy_id", "version_id", "status", "cash")},
            "total_equity": equity,
            "total_return": format(Decimal(equity) / Decimal(account["initial_cash"]) - 1, "f"),
            "max_drawdown": account["max_drawdown"] or "0",
        }

    def list_portfolios(self):
        with self._db() as db, localcontext(prec=80):
            return {"items": [
                {**self._overview(account), "strategy_name": account["strategy_name"],
                 "last_trade_date": account["last_trade_date"]}
                for account in db.execute(ACCOUNT_QUERY + " ORDER BY p.created_at, p.id")
            ]}

    @staticmethod
    def _positions(db, portfolio_id):
        return db.execute(
            "SELECT * FROM paper_position WHERE portfolio_id = ? ORDER BY symbol", (portfolio_id,),
        ).fetchall()

    @staticmethod
    def _orders(db, portfolio_id, day=None):
        sql = """
            SELECT o.id AS order_id, o.trade_date, o.symbol, o.side, o.requested_qty,
                   COALESCE(f.filled_qty, 0) AS filled_qty, COALESCE(f.price, '0') AS price,
                   COALESCE(f.commission, '0') AS commission, COALESCE(f.slippage, '0') AS slippage,
                   o.status, o.reject_reason
            FROM paper_order o LEFT JOIN paper_fill f ON f.order_id = o.id
            WHERE o.portfolio_id = ?
        """
        params = (portfolio_id,)
        if day is not None:
            sql += " AND o.trade_date = ?"
            params += (day,)
        return [dict(row) for row in db.execute(sql + " ORDER BY o.trade_date, o.sequence_no", params)]

    def dashboard(self, portfolio_id):
        with self._db() as db, localcontext(prec=80):
            account = self._account(db, portfolio_id)
            positions = []
            for row in self._positions(db, portfolio_id):
                available, frozen = row["available_qty"], row["frozen_qty"]
                qty = available + frozen
                cost, price = Decimal(row["cost_basis"]), Decimal(row["last_price"])
                value = qty * price
                positions.append({
                    "symbol": row["symbol"], "total_qty": qty, "available_qty": available, "frozen_qty": frozen,
                    "avg_cost": cost / qty, "last_price": price, "market_value": value, "unrealized_pnl": value - cost,
                })
            curve = [dict(row) for row in db.execute("""
                SELECT trade_date, total_equity AS equity, benchmark_equity, drawdown
                FROM paper_nav_snapshot WHERE portfolio_id = ? ORDER BY trade_date
            """, (portfolio_id,))]
            monthly = _monthly_returns(
                [{"trade_date": row["trade_date"], "equity": Decimal(row["equity"])} for row in curve],
                Decimal(account["initial_cash"]),
            )
            return json.loads(_json({
                **self._overview(account), "positions": positions, "nav_curve": curve,
                "monthly_returns": monthly, "orders": self._orders(db, portfolio_id),
            }))

    def reviews(self, portfolio_id, limit):
        with self._db() as db:
            self._account(db, portfolio_id)
            rows = db.execute("""
                SELECT * FROM attribution_review WHERE portfolio_id = ? ORDER BY trade_date DESC LIMIT ?
            """, (portfolio_id, limit))
            return {"items": [review_data(row) for row in rows]}

    def _market_snapshot(self, day, universe, latest):
        # Run on the market writer so sync cannot interleave with these reads.
        with duckdb.connect(str(self.store.warehouse)) as db:
            if db.execute(
                "SELECT 1 FROM trading_calendar WHERE market = 'CN_ETF' AND trade_date = ?", [day],
            ).fetchone() is None:
                raise MarketError(409, "NOT_TRADING_DAY", "as_of_date is absent from the trading calendar")
            self._check_order(day.isoformat(), latest)
            execution = dict(db.execute("""
                SELECT symbol, raw FROM market_bars_daily
                WHERE market = 'CN_ETF' AND trade_date = ? AND symbol IN (SELECT unnest(?))
            """, [day, universe]).fetchall())
            benchmark = db.execute("""
                SELECT qfq.close FROM market_bars_daily
                WHERE market = 'CN_ETF' AND trade_date = ? AND symbol = ?
            """, [day, BENCHMARK]).fetchone()
            if len(execution) != len(universe) or benchmark is None:
                raise MarketError(422, "INSUFFICIENT_MARKET_DATA", "Missing settlement-day bars")
            rows = db.execute("""
                SELECT trade_date, symbol, qfq FROM market_bars_daily
                WHERE market = 'CN_ETF' AND trade_date < ? AND symbol IN (SELECT unnest(?))
                ORDER BY trade_date, symbol
            """, [day, universe]).fetchall()
        return execution, benchmark[0], rows

    def _read_settlement(self, db, portfolio_id, day, key, digest):
        receipt = db.execute("""
            SELECT request_hash, response_json FROM operation_receipt
            WHERE actor_scope = ? AND idempotency_key = ?
        """, (SETTLE_SCOPE, key)).fetchone()
        if receipt is not None:
            if receipt["request_hash"] != digest:
                raise MarketError(409, "IDEMPOTENCY_KEY_CONFLICT", "Key already used with a different request")
            return self._receipt_response(receipt), True
        receipt = db.execute("""
            SELECT response_json FROM operation_receipt
            WHERE actor_scope = ? AND json_extract(response_json, '$.portfolio_id') = ?
              AND json_extract(response_json, '$.as_of_date') = ?
            LIMIT 1
        """, (SETTLE_SCOPE, portfolio_id, day)).fetchone()
        if receipt is not None:
            return self._receipt_response(receipt), False
        snapshot = db.execute("""
            SELECT * FROM paper_nav_snapshot WHERE portfolio_id = ? AND trade_date = ?
        """, (portfolio_id, day)).fetchone()
        if snapshot is None:
            return None, False
        return self._response(portfolio_id, day, snapshot, self._orders(db, portfolio_id, day)), False

    @staticmethod
    def _receipt_response(receipt):
        response = json.loads(receipt["response_json"])
        # Receipts written before migration 008 have no overlay or review.
        response.setdefault("applied_overlay", None)
        response.setdefault("attribution_summary", None)
        return response

    @staticmethod
    def _response(portfolio_id, day, snapshot, orders, overlay=None, review=None):
        return {
            "portfolio_id": portfolio_id, "as_of_date": day, "settled": True, "orders": orders,
            "snapshot": {field: snapshot[field] for field in SNAPSHOT_FIELDS},
            "applied_overlay": overlay, "attribution_summary": review,
        }

    @staticmethod
    def _active_overlay(db, day, universe_json):
        now = datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        cutoff = max(now, f"{day}T00:00:00.000000Z")
        # A live debate can explicitly target a historical session. Earlier-dated
        # overlays also qualify if they had been published by the session date.
        row = db.execute("""
            SELECT o.id AS overlay_id, o.debate_id, o.as_of_date, o.exposure_scale,
                   o.symbol_caps_json, o.rationale, o.evidence_ids_json, o.created_at, o.expires_at
            FROM risk_overlay o JOIN risk_debate d ON d.id = o.debate_id
            WHERE o.as_of_date <= :day AND o.created_at <= :now AND o.expires_at > :cutoff
              AND (o.as_of_date = :day OR substr(o.created_at, 1, 10) <= :day)
              AND EXISTS (
                  SELECT 1 FROM json_each(d.symbols_json) AS debated
                  JOIN json_each(:universe) AS candidate ON candidate.value = debated.value
              )
            ORDER BY o.created_at DESC, o.id DESC LIMIT 1
        """, {"day": day, "now": now, "cutoff": cutoff, "universe": universe_json}).fetchone()
        if row is None:
            return None
        overlay = dict(row)
        overlay["symbol_caps"] = json.loads(overlay.pop("symbol_caps_json"))
        overlay["evidence_ids"] = json.loads(overlay.pop("evidence_ids_json"))
        return overlay

    @staticmethod
    def _check_order(day, latest):
        if latest is not None and day < latest:
            raise MarketError(409, "OUT_OF_ORDER_SETTLEMENT_DATE", "An unsettled day must follow the last settlement")

    def settle(self, portfolio_id: str, day: date, key: str, request_id: str, *, apply_risk_overlay: bool = False):
        trade_date = day.isoformat()
        intent = [portfolio_id, trade_date]
        if apply_risk_overlay:
            intent.append(True)  # Preserve the digest of pre-008 requests when disabled.
        digest = sha256(_json(intent).encode("utf-8")).hexdigest()
        # Use a consistent ledger snapshot before calculation. Another request may commit
        # while the sandbox runs, so the write transaction rechecks both guards.
        while True:
            with self._db() as db:
                replay, from_receipt = self._read_settlement(db, portfolio_id, trade_date, key, digest)
                if from_receipt:
                    return replay
                account = self._account(db, portfolio_id)
                if replay is None:
                    previous = db.execute("""
                        SELECT * FROM paper_nav_snapshot WHERE portfolio_id = ? ORDER BY trade_date DESC LIMIT 1
                    """, (portfolio_id,)).fetchone()
                    positions = self._positions(db, portfolio_id)
                    strategy = db.execute(
                        """SELECT v.code, v.params_json, m.model_type AS ml_model_type, m.config_json AS ml_config
                        FROM strategy_version v LEFT JOIN ml_model_run m
                          ON m.version_id = v.id AND m.strategy_id = v.strategy_id
                        WHERE v.id = ? AND v.strategy_id = ?""",
                        (account["version_id"], account["strategy_id"]),
                    ).fetchone()
                    overlay = self._active_overlay(db, trade_date, account["universe_json"]) if apply_risk_overlay else None
            if replay is None:
                universe = json.loads(account["universe_json"])
                market = self.writer.submit(self._market_snapshot, day, universe, account["last_trade_date"]).result()
                with localcontext(prec=80):
                    snapshot, orders, holdings, exposure_change = self._calculate(
                        day, universe, account, strategy, positions, previous, market, overlay,
                    )

            with self._db(write=True) as db:
                response, from_receipt = self._read_settlement(db, portfolio_id, trade_date, key, digest)
                if from_receipt:
                    return response
                now = _now()
                if response is None:
                    latest = self._account(db, portfolio_id)["last_trade_date"]
                    self._check_order(trade_date, latest)
                    if latest != account["last_trade_date"] or replay is not None:
                        continue
                    self._persist(db, portfolio_id, now, snapshot, orders, holdings)
                    review = record_review(db, portfolio_id, now, snapshot, positions, holdings, orders, exposure_change)
                    response = self._response(portfolio_id, trade_date, snapshot, orders, overlay, review)
                db.execute("""
                    INSERT INTO operation_receipt
                    (actor_scope, idempotency_key, request_hash, request_id, receipt_id, created_at, response_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (SETTLE_SCOPE, key, digest, request_id, new_id(), now, _json(response)))
                return response

    def _calculate(self, day, universe, account, strategy, positions, previous, market, overlay):
        bars, benchmark_close, prior_bars = market
        portfolio = Portfolio(Decimal(account["cash"]), universe, self.terms)
        costs = {}
        for row in positions:
            symbol = row["symbol"]
            portfolio.positions[symbol].available = row["available_qty"]
            portfolio.positions[symbol].frozen = row["frozen_qty"]
            costs[symbol] = Decimal(row["cost_basis"])
        quantities = {symbol: position.total for symbol, position in portfolio.positions.items()}
        weights = {}
        if strategy["ml_model_type"] is not None:
            from ..quant.ml_engine import paper_target_weights
            from ..quant.ml_requests import MLConfig

            adjusted = {}
            for trade_date, rows in groupby(prior_bars, key=lambda row: row[0]):
                daily = {symbol: bar for _, symbol, bar in rows}
                if len(daily) == len(universe):
                    adjusted[trade_date] = daily
            config = MLConfig.model_validate_json(strategy["ml_config"])
            weights = paper_target_weights(strategy["ml_model_type"], config, universe, adjusted)
        elif prior_bars:
            history = []
            for trade_date, rows in groupby(prior_bars, key=lambda row: row[0]):
                daily = {symbol: bar for _, symbol, bar in rows}
                history.extend(_signal_rows({
                    symbol: {"trade_date": trade_date, **daily[symbol]} for symbol in universe if symbol in daily
                }))
            with self.sandbox.open(strategy["code"], universe) as signal:
                weights = signal.weights(history, quantities, json.loads(strategy["params_json"]))

        constraint = None if overlay is None else RiskOverlayConstraint(
            Decimal(overlay["exposure_scale"]),
            {symbol: Decimal(cap) for symbol, cap in overlay["symbol_caps"].items()},
        )
        result = step_session(portfolio, day, bars, weights=weights, overlay=constraint)
        exposure_change = None
        if constraint is not None:
            exposure_change = (sum(weights.values(), ZERO), sum(result.target_weights.values(), ZERO))
        for order in result.orders:
            order["order_id"] = new_id()
        for order in result.fills:
            symbol, qty = order["symbol"], order["filled_qty"]
            if order["side"] == "BUY":
                costs[symbol] = costs.get(symbol, ZERO) + qty * order["price"] + order["commission"]
            else:
                costs[symbol] = costs[symbol] * portfolio.positions[symbol].total / quantities[symbol]

        equity = result.snapshot["equity"]
        initial = Decimal(account["initial_cash"])
        peak = max(equity, Decimal(previous["peak_equity"]) if previous else initial)
        drawdown = (peak - equity) / peak
        base_close = Decimal(previous["benchmark_base_close"]) if previous else benchmark_close
        snapshot = {
            "trade_date": day.isoformat(), "cash": portfolio.cash, "market_value": equity - portfolio.cash,
            "total_equity": equity, "drawdown": drawdown, "benchmark_equity": initial * benchmark_close / base_close,
            "peak_equity": peak, "max_drawdown": max(drawdown, Decimal(previous["max_drawdown"]) if previous else ZERO),
            "benchmark_base_close": base_close,
        }
        holdings = [
            (symbol, position.available, position.frozen, format(costs[symbol], "f"), format(bars[symbol]["close"], "f"))
            for symbol, position in portfolio.positions.items() if position.total
        ]
        return json.loads(_json(snapshot)), json.loads(_json(result.orders)), holdings, exposure_change

    @staticmethod
    def _persist(db, portfolio_id, now, snapshot, orders, holdings):
        db.execute("UPDATE paper_portfolio SET cash = ?, updated_at = ? WHERE id = ?",
                   (snapshot["cash"], now, portfolio_id))
        db.execute("DELETE FROM paper_position WHERE portfolio_id = ?", (portfolio_id,))
        db.executemany("""
            INSERT INTO paper_position (portfolio_id, symbol, available_qty, frozen_qty, cost_basis, last_price)
            VALUES (?, ?, ?, ?, ?, ?)
        """, [(portfolio_id, *position) for position in holdings])
        for index, order in enumerate(orders):
            db.execute("""
                INSERT INTO paper_order (portfolio_id, sequence_no, id, trade_date, symbol, side, requested_qty,
                                         status, reject_reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (portfolio_id, index, order["order_id"], order["trade_date"], order["symbol"], order["side"],
                  order["requested_qty"], order["status"], order["reject_reason"]))
            if order["status"] == "FILLED":
                db.execute("""
                    INSERT INTO paper_fill (id, order_id, filled_qty, price, commission, slippage)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (new_id(), order["order_id"], order["filled_qty"], order["price"],
                      order["commission"], order["slippage"]))
        db.execute("""
            INSERT INTO paper_nav_snapshot (portfolio_id, trade_date, cash, market_value, total_equity, drawdown,
                                            benchmark_equity, peak_equity, max_drawdown, benchmark_base_close)
            VALUES (:portfolio_id, :trade_date, :cash, :market_value, :total_equity, :drawdown,
                    :benchmark_equity, :peak_equity, :max_drawdown, :benchmark_base_close)
        """, {**snapshot, "portfolio_id": portfolio_id})
