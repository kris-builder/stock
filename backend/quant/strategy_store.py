from contextlib import closing, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from secrets import randbits
import sqlite3
from time import time_ns
from uuid import UUID

from ..market.models import MarketError


PROMOTE_SCOPE = "strategy.promote"


def new_id() -> str:
    # UUIDv7 layout for Python 3.11.
    milliseconds = time_ns() // 1_000_000
    bits = (milliseconds << 80) | (7 << 76) | (randbits(12) << 64) | (2 << 62) | randbits(62)
    return str(UUID(int=bits))


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _decimal_string(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def _json(value):
    return json.dumps(value, default=_decimal_string, allow_nan=False)


class StrategyStore:
    def __init__(self, ledger: Path):
        self.ledger = ledger
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        with self._db() as db:
            for filename in ("002_strategy.sqlite.sql", "003_walkforward_promote.sqlite.sql"):
                db.executescript((migrations / filename).read_text("utf-8"))

    @contextmanager
    def _db(self, *, write=False):
        with closing(sqlite3.connect(self.ledger)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    @staticmethod
    def _strategy(db, strategy_id):
        row = db.execute("SELECT * FROM strategy WHERE id = ?", (strategy_id,)).fetchone()
        if row is None:
            raise MarketError(404, "STRATEGY_NOT_FOUND", "Strategy does not exist")
        return row

    @staticmethod
    def _insert_version(db, strategy_id, number, code, params, now):
        version_id = new_id()
        db.execute(
            "INSERT INTO strategy_version (id, strategy_id, version_no, code, params_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (version_id, strategy_id, number, code, _json(params), now),
        )
        return {
            "strategy_id": strategy_id, "version_id": version_id, "version_no": number,
            "status": "DRAFT", "created_at": now,
        }

    def create(self, name, description, universe, benchmark, code, params):
        with self._db(write=True) as db:
            strategy_id, now = new_id(), _now()
            db.execute(
                "INSERT INTO strategy (id, name, description, universe_json, benchmark_symbol, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (strategy_id, name, description, _json(universe), benchmark, now, now),
            )
            version = self._insert_version(db, strategy_id, 1, code, params, now)
            return {**version, "name": name, "universe": universe, "benchmark_symbol": benchmark}

    def add_version(self, strategy_id, code, params):
        with self._db(write=True) as db:
            self._strategy(db, strategy_id)
            number = db.execute(
                "SELECT MAX(version_no) + 1 FROM strategy_version WHERE strategy_id = ?", (strategy_id,),
            ).fetchone()[0]
            now = _now()
            db.execute(
                "UPDATE strategy SET status = CASE WHEN status = 'PAPER_ACTIVE' THEN status ELSE 'DRAFT' END, "
                "updated_at = ? WHERE id = ?", (now, strategy_id),
            )
            return self._insert_version(db, strategy_id, number, code, params, now)

    @staticmethod
    def _strategy_fields(row):
        return {
            "strategy_id": row["id"], "name": row["name"], "status": row["status"],
            "universe": json.loads(row["universe_json"]), "benchmark_symbol": row["benchmark_symbol"],
            "trials_count": row["trials_count"],
        }

    def list(self):
        with self._db() as db:
            rows = db.execute(
                """
                SELECT s.*, v.id AS version_id, v.version_no
                FROM strategy s JOIN strategy_version v ON v.id = (
                    SELECT id FROM strategy_version WHERE strategy_id = s.id
                    ORDER BY version_no DESC LIMIT 1
                )
                ORDER BY s.updated_at DESC, s.id
                """
            ).fetchall()
        return [
            {
                **self._strategy_fields(row), "latest_version_id": row["version_id"],
                "latest_version_no": row["version_no"], "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def detail(self, strategy_id):
        with self._db() as db:
            strategy = self._strategy(db, strategy_id)
            versions = db.execute(
                "SELECT * FROM strategy_version WHERE strategy_id = ? ORDER BY version_no DESC", (strategy_id,),
            ).fetchall()
            report = db.execute(
                """
                SELECT r.payload_json FROM backtest_report r JOIN strategy_version v
                ON v.id = r.strategy_version_id WHERE v.strategy_id = ?
                ORDER BY json_extract(r.payload_json, '$.trials_count') DESC, r.rowid DESC LIMIT 1
                """,
                (strategy_id,),
            ).fetchone()
        return {
            **self._strategy_fields(strategy), "description": strategy["description"],
            "versions": [
                {"version_id": row["id"], "version_no": row["version_no"], "code": row["code"],
                 "params": json.loads(row["params_json"]), "created_at": row["created_at"]}
                for row in versions
            ],
            "latest_report": json.loads(report[0]) if report else None,
        }

    def backtest_input(self, strategy_id, version_id):
        with self._db() as db:
            strategy = self._strategy(db, strategy_id)
            version = db.execute(
                "SELECT code, params_json FROM strategy_version WHERE strategy_id = ? AND id = ?",
                (strategy_id, version_id),
            ).fetchone()
            if version is None:
                raise MarketError(404, "VERSION_NOT_FOUND", "Strategy version does not exist")
        return json.loads(strategy["universe_json"]), strategy["benchmark_symbol"], version["code"], json.loads(version["params_json"])

    @staticmethod
    def _latest_version_id(db, strategy_id):
        return db.execute(
            "SELECT id FROM strategy_version WHERE strategy_id = ? ORDER BY version_no DESC LIMIT 1",
            (strategy_id,),
        ).fetchone()[0]

    def start_trial(self, strategy_id, version_id, walk_forward):
        with self._db(write=True) as db:
            attempt = db.execute(
                "UPDATE strategy SET trials_count = trials_count + 1, updated_at = ? "
                "WHERE id = ? RETURNING trials_count, status",
                (_now(), strategy_id),
            ).fetchone()
            trials = attempt["trials_count"]
            if (walk_forward and attempt["status"] in ("DRAFT", "BACKTESTING", "VERIFIED", "GATE_FAILED")
                    and version_id == self._latest_version_id(db, strategy_id)):
                db.execute(
                    "INSERT INTO strategy_gate_attempt (strategy_id, trials_count) VALUES (?, ?) "
                    "ON CONFLICT(strategy_id) DO UPDATE SET trials_count = excluded.trials_count",
                    (strategy_id, trials),
                )
                db.execute("UPDATE strategy SET status = 'BACKTESTING' WHERE id = ?", (strategy_id,))
            return trials

    @staticmethod
    def _finish_gate_attempt(db, strategy_id, trials, status, now):
        db.execute(
            "UPDATE strategy SET status = ?, updated_at = ? WHERE id = ? AND status = 'BACKTESTING' "
            "AND EXISTS (SELECT 1 FROM strategy_gate_attempt "
            "WHERE strategy_id = strategy.id AND trials_count = ?)",
            (status, now, strategy_id, trials),
        )

    def abort_trial(self, strategy_id, trials):
        with self._db(write=True) as db:
            self._finish_gate_attempt(db, strategy_id, trials, "DRAFT", _now())

    def save_report(self, strategy_id, version_id, trials_count, result):
        report = {
            **result, "report_id": new_id(), "strategy_id": strategy_id, "version_id": version_id,
            "trials_count": trials_count,
            "trades": [{"order_id": new_id(), **trade} for trade in result["trades"]],
        }
        payload = _json(report)
        with self._db(write=True) as db:
            now = _now()
            db.execute(
                "INSERT INTO backtest_report (id, strategy_version_id, payload_json, created_at) VALUES (?, ?, ?, ?)",
                (report["report_id"], version_id, payload, now),
            )
            if report["status"] in ("VERIFIED", "GATE_FAILED"):
                self._finish_gate_attempt(db, strategy_id, trials_count, report["status"], now)
            else:
                self._finish_gate_attempt(db, strategy_id, trials_count, "DRAFT", now)
        return json.loads(payload)

    def promote(self, strategy_id, version_id, initial_cash, key, request_id):
        digest = sha256(_json([strategy_id, version_id, initial_cash]).encode("utf-8")).hexdigest()
        with self._db(write=True) as db:
            receipt = db.execute(
                "SELECT request_hash, response_json FROM operation_receipt "
                "WHERE actor_scope = ? AND idempotency_key = ?", (PROMOTE_SCOPE, key),
            ).fetchone()
            if receipt is not None:
                if receipt["request_hash"] != digest:
                    raise MarketError(409, "IDEMPOTENCY_KEY_CONFLICT", "Key already used with a different request")
                return json.loads(receipt["response_json"])

            strategy = self._strategy(db, strategy_id)
            active = db.execute(
                "SELECT 1 FROM paper_portfolio WHERE active_strategy_version_id = ? AND strategy_id = ?",
                (version_id, strategy_id),
            ).fetchone()
            if active is not None:
                raise MarketError(409, "ALREADY_ACTIVE", "Strategy version has already been promoted")
            gate = db.execute(
                "SELECT json_extract(r.payload_json, '$.gate') FROM strategy_gate_attempt a "
                "JOIN strategy_version v ON v.strategy_id = a.strategy_id AND v.id = ? "
                "JOIN backtest_report r ON r.strategy_version_id = v.id "
                "AND json_extract(r.payload_json, '$.trials_count') = a.trials_count "
                "WHERE a.strategy_id = ?", (version_id, strategy_id),
            ).fetchone()
            gate = json.loads(gate[0]) if gate and gate[0] else None
            if (strategy["status"] != "VERIFIED" or version_id != self._latest_version_id(db, strategy_id)
                    or not gate or not gate["passed"]):
                reasons = gate["reasons"] if gate else []
                raise MarketError(
                    409, "GATE_NOT_PASSED", "Strategy version has not passed the promotion gate",
                    [{"reason": reason} for reason in reasons],
                )

            now, portfolio_id, receipt_id = _now(), new_id(), new_id()
            db.execute(
                "INSERT INTO operation_receipt "
                "(actor_scope, idempotency_key, request_hash, request_id, receipt_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)", (PROMOTE_SCOPE, key, digest, request_id, receipt_id, now),
            )
            db.execute(
                "INSERT INTO paper_portfolio "
                "(id, strategy_id, active_strategy_version_id, initial_cash, cash, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'PAPER_ACTIVE', ?, ?)",
                (portfolio_id, strategy_id, version_id, initial_cash, initial_cash, now, now),
            )
            db.execute("UPDATE strategy SET status = 'PAPER_ACTIVE', updated_at = ? WHERE id = ?", (now, strategy_id))
            response = {
                "portfolio_id": portfolio_id, "strategy_id": strategy_id, "version_id": version_id,
                "status": "PAPER_ACTIVE", "initial_cash": initial_cash, "created_at": now,
            }
            db.execute("UPDATE operation_receipt SET response_json = ? WHERE receipt_id = ?", (_json(response), receipt_id))
            return response
