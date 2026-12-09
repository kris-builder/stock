from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from ..market.models import MarketError
from .strategy_store import _json, _now, new_id


CREATE_SCOPE = "ml.create"
IDENTITY_FIELDS = ("name", "model_type", "universe", "benchmark_symbol", "start_date", "end_date")
JSON_FIELDS = ("universe", "config", "diagnostics", "oos_summary", "equity_curve", "refit_audit", "gate")


def create_digest(payload):
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode("utf-8")).hexdigest()


class MLStore:
    def __init__(self, ledger: Path):
        self.ledger = ledger
        migration = Path(__file__).resolve().parents[1] / "migrations" / "009_ml_model.sqlite.sql"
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
    def _receipt(db, key, digest):
        receipt = db.execute(
            "SELECT request_hash, response_json FROM operation_receipt "
            "WHERE actor_scope = ? AND idempotency_key = ?", (CREATE_SCOPE, key),
        ).fetchone()
        if receipt is None:
            return None
        if receipt["request_hash"] != digest:
            raise MarketError(409, "IDEMPOTENCY_KEY_CONFLICT", "Key already used with a different request")
        return json.loads(receipt["response_json"])

    def replay(self, key, digest):
        with self._db() as db:
            return self._receipt(db, key, digest)

    def save(self, key, digest, request_id, payload, result):
        # Training runs outside SQLite. Recheck under the write lock so a
        # concurrent contender can only replay or conflict, never create twice.
        with self._db(write=True) as db:
            if (replayed := self._receipt(db, key, digest)) is not None:
                return replayed
            now, model_id, receipt_id = _now(), new_id(), new_id()
            response = {
                **{field: payload[field] for field in IDENTITY_FIELDS}, **result,
                "model_id": model_id, "status": "TRAINED", "created_at": now,
                "strategy_id": None, "version_id": None, "gate": None,
                "config": {key: value for key, value in payload.items() if key not in IDENTITY_FIELDS},
            }
            encoded = _json(response)
            db.execute(
                "INSERT INTO operation_receipt "
                "(actor_scope, idempotency_key, request_hash, request_id, receipt_id, response_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (CREATE_SCOPE, key, digest, request_id, receipt_id, encoded, now),
            )
            db.execute(
                """INSERT INTO ml_model_run (
                    id, name, model_type, status, benchmark_symbol, start_date, end_date, created_at,
                    universe_json, config_json, diagnostics_json, oos_summary_json,
                    equity_curve_json, refit_audit_json, gate_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    model_id, response["name"], response["model_type"], response["status"],
                    response["benchmark_symbol"], response["start_date"], response["end_date"], now,
                    *(_json(response[field]) for field in JSON_FIELDS if field != "gate"), None,
                ),
            )
            return json.loads(encoded)

    def detail(self, model_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM ml_model_run WHERE id = ?", (model_id,)).fetchone()
        if row is None:
            raise MarketError(404, "ML_MODEL_NOT_FOUND", "ML model does not exist")
        fields = ("name", "model_type", "status", "strategy_id", "version_id",
                  "benchmark_symbol", "start_date", "end_date", "created_at")
        result = {field: row[field] for field in fields}
        result["model_id"] = row["id"]
        for field in JSON_FIELDS:
            value = row[f"{field}_json"]
            result[field] = json.loads(value) if value is not None else None
        return result

    def list(self):
        with self._db() as db:
            rows = db.execute(
                """SELECT id AS model_id, name, model_type, status, strategy_id, version_id,
                    start_date, end_date, created_at, universe_json, oos_summary_json,
                    json_extract(diagnostics_json, '$.oos_rank_ic_mean') AS oos_rank_ic_mean,
                    json_extract(diagnostics_json, '$.oos_rank_icir') AS oos_rank_icir
                FROM ml_model_run ORDER BY created_at DESC, id DESC"""
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["universe"] = json.loads(item.pop("universe_json"))
            item["oos_summary"] = json.loads(item.pop("oos_summary_json"))
            items.append(item)
        return items
