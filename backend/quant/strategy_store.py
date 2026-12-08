from contextlib import closing, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
import json
from pathlib import Path
from secrets import randbits
import sqlite3
from time import time_ns
from uuid import UUID

from ..market.models import MarketError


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
        migration = Path(__file__).resolve().parents[1] / "migrations" / "002_strategy.sqlite.sql"
        with self._db() as db:
            db.executescript(migration.read_text("utf-8"))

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
            db.execute("UPDATE strategy SET status = 'DRAFT', updated_at = ? WHERE id = ?", (now, strategy_id))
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
                ORDER BY r.rowid DESC LIMIT 1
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

    def start_trial(self, strategy_id):
        with self._db(write=True) as db:
            return db.execute(
                "UPDATE strategy SET trials_count = trials_count + 1, updated_at = ? "
                "WHERE id = ? RETURNING trials_count",
                (_now(), strategy_id),
            ).fetchone()[0]

    def save_report(self, strategy_id, version_id, trials_count, result):
        report = {
            **result, "report_id": new_id(), "strategy_id": strategy_id, "version_id": version_id,
            "trials_count": trials_count,
            "trades": [{"order_id": new_id(), **trade} for trade in result["trades"]],
        }
        payload = _json(report)
        with self._db(write=True) as db:
            db.execute(
                "INSERT INTO backtest_report (id, strategy_version_id, payload_json, created_at) VALUES (?, ?, ?, ?)",
                (report["report_id"], version_id, payload, _now()),
            )
        return json.loads(payload)
