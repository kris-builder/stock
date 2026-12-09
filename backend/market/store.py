import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import duckdb

from .hygiene import validate_batch
from .models import Adjustment, MarketBatch, MarketError

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
SYNC_SCOPE = "market.sync"


class MarketStore:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.warehouse = data_dir / "market.duckdb"
        self.ledger = data_dir / "ledger.sqlite3"
        with self._receipt_db() as db:
            mode = db.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if mode != "wal":
                raise RuntimeError("SQLite WAL is unavailable")
            db.executescript((MIGRATIONS / "001_operation_receipt.sqlite.sql").read_text("utf-8-sig"))
        with duckdb.connect(str(self.warehouse)) as db:
            db.execute((MIGRATIONS / "001_market.duckdb.sql").read_text("utf-8-sig"))

    @contextmanager
    def _receipt_db(self):
        with closing(sqlite3.connect(self.ledger)) as db, db:
            yield db

    def reserve(self, key: str, digest: str, request_id: str) -> tuple[str, dict | None]:
        with self._receipt_db() as db:
            db.execute("BEGIN IMMEDIATE")
            receipt = db.execute(
                """
                SELECT receipt_id, request_hash, response_json FROM operation_receipt
                WHERE actor_scope = ? AND idempotency_key = ?
                """,
                (SYNC_SCOPE, key),
            ).fetchone()
            if receipt is None:
                receipt_id = uuid4().hex
                db.execute(
                    """
                    INSERT INTO operation_receipt (
                        actor_scope, idempotency_key, request_hash, request_id, receipt_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (SYNC_SCOPE, key, digest, request_id, receipt_id, datetime.now(UTC).isoformat()),
                )
                return receipt_id, None

        receipt_id, request_hash, response = receipt
        if request_hash != digest:
            raise MarketError(409, "IDEMPOTENCY_KEY_CONFLICT", "Key already used with a different request")
        if response is None:
            with duckdb.connect(str(self.warehouse)) as db:
                snapshot = db.execute(
                    "SELECT response_json FROM market_sync_snapshot WHERE receipt_id = ?", [receipt_id],
                ).fetchone()
            if snapshot is not None:
                response = snapshot[0]
                self.finalize(receipt_id, response)
        return receipt_id, json.loads(response) if response is not None else None

    def finalize(self, receipt_id: str, snapshot: str) -> None:
        with self._receipt_db() as db:
            db.execute(
                "UPDATE operation_receipt SET response_json = ? WHERE receipt_id = ?",
                (snapshot, receipt_id),
            )

    def write_batch(
        self, market: str, batch: MarketBatch, start: date, end: date, receipt_id: str,
    ) -> dict:
        with duckdb.connect(str(self.warehouse)) as db:
            previous = max((day for day in batch.calendar if day < start), default=None)
            following = min((day for day in batch.calendar if day > end), default=None)
            boundary = db.execute(
                """
                SELECT symbol, trade_date, qfq.close FROM market_bars_daily
                WHERE market = ? AND symbol IN (SELECT unnest(?)) AND trade_date IN (?, ?)
                """,
                [market, list(batch.bars), previous, following],
            ).fetchall()
            validate_batch(batch, start, end, {(symbol, day): price for symbol, day, price in boundary})

            incoming = []
            for symbol, series in batch.bars.items():
                raw = {row.trade_date: asdict(row) for row in series["raw"]}
                for row in series["qfq"]:
                    qfq_values = asdict(row)
                    day = qfq_values.pop("trade_date")
                    raw_values = raw[day]
                    raw_values.pop("trade_date")
                    incoming.append({"symbol": symbol, "trade_date": day, "qfq": qfq_values, "raw": raw_values})

            db.begin()
            inserted, updated = self._upsert(db, market, batch.source, incoming) if incoming else (0, 0)
            db.execute(
                "INSERT INTO trading_calendar SELECT ?, unnest(?::DATE[]) ON CONFLICT DO NOTHING",
                [market, sorted({day for day in batch.calendar if start <= day <= end})],
            )
            result = {
                "market": market,
                "synced_symbols": list(batch.bars),
                "inserted_rows": inserted,
                "updated_rows": updated,
                "latest_trade_date": str(max(row["trade_date"] for row in incoming)) if incoming else None,
                "source_used": batch.source,
            }
            snapshot = json.dumps(result)
            db.execute("INSERT INTO market_sync_snapshot VALUES (?, ?)", [receipt_id, snapshot])
            db.commit()
        self.finalize(receipt_id, snapshot)
        return result

    @staticmethod
    def _upsert(db, market: str, source: str, rows: list[dict]) -> tuple[int, int]:
        db.execute(
            """
            CREATE TEMP TABLE incoming AS
            SELECT ? AS market, item.symbol AS symbol, item.trade_date AS trade_date,
                item.qfq AS qfq, item.raw AS raw, ? AS source
            FROM (
                SELECT unnest(?::STRUCT(symbol VARCHAR, trade_date DATE,
                    qfq daily_bar_values, raw daily_bar_values)[]) AS item
            )
            """,
            [market, source, rows],
        )
        inserted, updated = db.execute(
            """
            SELECT count(*) FILTER (WHERE old.symbol IS NULL),
                count(*) FILTER (WHERE old.symbol IS NOT NULL
                    AND (old.qfq IS DISTINCT FROM new.qfq OR old.raw IS DISTINCT FROM new.raw))
            FROM incoming new LEFT JOIN market_bars_daily old USING (market, symbol, trade_date)
            """
        ).fetchone()
        db.execute(
            """
            INSERT INTO market_bars_daily SELECT * FROM incoming
            ON CONFLICT (market, symbol, trade_date) DO UPDATE SET
                qfq = excluded.qfq, raw = excluded.raw, source = excluded.source
            """
        )
        return inserted, updated

    def bars(self, market: str, symbol: str, adjust: Adjustment, start: date, end: date) -> list[dict]:
        with duckdb.connect(str(self.warehouse)) as db:
            if db.execute(
                "SELECT 1 FROM market_bars_daily WHERE market = ? AND symbol = ? LIMIT 1",
                [market, symbol],
            ).fetchone() is None:
                raise MarketError(404, "SYMBOL_NOT_FOUND", "Symbol does not exist in the warehouse")
            rows = db.execute(
                """
                SELECT trade_date, CASE WHEN ? = 'qfq' THEN qfq ELSE raw END
                FROM market_bars_daily
                WHERE market = ? AND symbol = ? AND trade_date BETWEEN ? AND ?
                ORDER BY trade_date
                """,
                [adjust, market, symbol, start, end],
            ).fetchall()
        return [{"trade_date": day, **values} for day, values in rows]

    def anomaly_history(
        self, symbols: list[str] | None, target: date | None,
    ) -> tuple[date | None, dict[str, list[dict]]]:
        candidates = """
            FROM market_bars_daily
            WHERE market = 'CN_ETF'
              AND (?::VARCHAR[] IS NULL OR symbol IN (SELECT unnest(?::VARCHAR[])))
        """
        with duckdb.connect(str(self.warehouse)) as db:
            if target is None:
                target = db.execute(
                    "SELECT max(trade_date) " + candidates, [symbols, symbols],
                ).fetchone()[0]
            if target is None:
                return None, {}
            rows = db.execute(
                "SELECT symbol, trade_date, qfq " + candidates + """
                AND trade_date <= ?
                QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY trade_date DESC) <= 25
                ORDER BY symbol, trade_date DESC
                """,
                [symbols, symbols, target],
            ).fetchall()
        history: dict[str, list[dict]] = {}
        for symbol, day, values in rows:
            history.setdefault(symbol, []).append({"trade_date": day, **values})
        return target, history

    def portfolio_universe(self, portfolio_id: str) -> list[str]:
        with self._receipt_db() as db:
            row = db.execute(
                """
                SELECT strategy.universe_json
                FROM paper_portfolio JOIN strategy ON strategy.id = paper_portfolio.strategy_id
                WHERE paper_portfolio.id = ?
                """,
                [portfolio_id],
            ).fetchone()
        if row is None:
            raise MarketError(404, "PORTFOLIO_NOT_FOUND", "Paper portfolio does not exist")
        return json.loads(row[0])

    def portfolio_drawdown(self, portfolio_id: str, target: date) -> tuple[str, str] | None:
        with self._receipt_db() as db:
            return db.execute(
                """
                SELECT trade_date, drawdown FROM paper_nav_snapshot
                WHERE portfolio_id = ? AND trade_date <= ?
                ORDER BY trade_date DESC LIMIT 1
                """,
                [portfolio_id, target.isoformat()],
            ).fetchone()
