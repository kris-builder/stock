import json
import logging
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, date, datetime, time
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from ..market.models import MarketError
from ..quant.strategy_store import new_id
from .evidence import EvidenceStore, canonical_json, utc_text
from .llm import Completion
from .store import TOKEN_FIELDS, ledger_transaction


TERMINAL = {"debate_completed": "COMPLETED", "debate_failed": "FAILED"}
LOGGER = logging.getLogger(__name__)


def overlay_data(row):
    if row is None:
        return None
    result = dict(row)
    result["overlay_id"] = result.pop("id")
    result["symbol_caps"] = json.loads(result.pop("symbol_caps_json"))
    result["evidence_ids"] = json.loads(result.pop("evidence_ids_json"))
    return result


class RiskDebateStore:
    def __init__(self, ledger: Path):
        self.ledger = ledger
        self.evidence = EvidenceStore()
        migration = Path(__file__).resolve().parents[1] / "migrations" / "007_risk_debate_and_overlay.sqlite.sql"
        with closing(sqlite3.connect(ledger)) as db:
            db.executescript(migration.read_text("utf-8"))

    def reserve(self, key: str, request: dict) -> tuple[dict, bool]:
        digest = sha256(canonical_json(request).encode()).hexdigest()
        with ledger_transaction(self.ledger, write=True) as db:
            existing = db.execute("SELECT * FROM risk_debate WHERE idempotency_key = ?", (key,)).fetchone()
            if existing:
                if existing["request_hash"] != digest:
                    raise MarketError(409, "IDEMPOTENCY_KEY_CONFLICT", "Idempotency-Key was used with a different payload")
                overlay = db.execute("SELECT * FROM risk_overlay WHERE debate_id = ?", (existing["id"],)).fetchone()
                return {
                    "debate_id": existing["id"], "status": existing["status"], "overlay": overlay_data(overlay),
                }, False
            debate_id, now = new_id(), utc_text(datetime.now(UTC))
            db.execute(
                """
                INSERT INTO risk_debate (id, idempotency_key, request_hash, as_of_date, symbols_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (debate_id, key, digest, request["as_of_date"], canonical_json(request["symbols"]), now, now),
            )
        return {"debate_id": debate_id, "status": "PENDING", "overlay": None}, True

    def claim(self, debate_id: str) -> bool:
        with ledger_transaction(self.ledger, write=True) as db:
            return db.execute(
                "UPDATE risk_debate SET status = 'RUNNING', updated_at = ? WHERE id = ? AND status = 'PENDING'",
                (utc_text(datetime.now(UTC)), debate_id),
            ).rowcount == 1

    def add_usage(self, debate_id: str, completion: Completion):
        with ledger_transaction(self.ledger, write=True) as db:
            cost = db.execute("SELECT estimated_cost_usd FROM risk_debate WHERE id = ?", (debate_id,)).fetchone()[0]
            db.execute(
                """
                UPDATE risk_debate SET prompt_tokens = prompt_tokens + ?, completion_tokens = completion_tokens + ?,
                total_tokens = total_tokens + ?, estimated_cost_usd = ?, updated_at = ? WHERE id = ?
                """,
                (completion.prompt_tokens, completion.completion_tokens, completion.total_tokens,
                 format(Decimal(cost) + completion.estimated_cost_usd, "f"), utc_text(datetime.now(UTC)), debate_id),
            )

    def persist_evidence(self, debate_id, fields):
        with ledger_transaction(self.ledger, write=True) as db:
            records = self.evidence.persist(db, fields)
            ids = [record.evidence_id for record in records]
            db.execute("UPDATE risk_debate SET evidence_ids_json = ? WHERE id = ?", (canonical_json(ids), debate_id))
        return [asdict(record) for record in records]

    def validate_citations(self, debate_id, ids):
        if not isinstance(ids, list) or not ids or any(not isinstance(x, str) for x in ids):
            raise MarketError(422, "EVIDENCE_REQUIRED", "Cite persisted evidence from this debate")
        with ledger_transaction(self.ledger) as db:
            debate = db.execute("SELECT evidence_ids_json FROM risk_debate WHERE id = ?", (debate_id,)).fetchone()
            unique_ids = list(dict.fromkeys(ids))
            if set(unique_ids) <= set(json.loads(debate[0])) and len(self.evidence.load(db, unique_ids)) == len(unique_ids):
                return unique_ids
        raise MarketError(422, "EVIDENCE_REQUIRED", "Cite persisted evidence from this debate")

    def emit(self, debate_id, event_type, role, summary, *, ids=(), payload=None):
        with ledger_transaction(self.ledger, write=True) as db:
            debate = db.execute("SELECT * FROM risk_debate WHERE id = ?", (debate_id,)).fetchone()
            if debate["status"] not in TERMINAL.values():
                self._event(db, debate, event_type, role, summary, ids, payload)

    @staticmethod
    def _event(db, debate, event_type, role, summary, ids, payload):
        now, event_id = utc_text(datetime.now(UTC)), new_id()
        data = {
            "event_id": event_id, "debate_id": debate["id"], "role": role,
            "timestamp": now, "summary": summary, "evidence_ids": list(ids), "payload": payload or {},
            "token_usage": {field: debate[field] for field in TOKEN_FIELDS},
            "estimated_cost_usd": debate["estimated_cost_usd"],
        }
        db.execute(
            "INSERT INTO risk_debate_event (id, debate_id, event_type, data_json) VALUES (?, ?, ?, ?)",
            (event_id, debate["id"], event_type, canonical_json(data)),
        )
        db.execute(
            "UPDATE risk_debate SET status = ?, updated_at = ? WHERE id = ?",
            (TERMINAL.get(event_type, debate["status"]), now, debate["id"]),
        )

    def finish(self, overlay, role):
        with ledger_transaction(self.ledger, write=True) as db:
            debate = db.execute("SELECT * FROM risk_debate WHERE id = ?", (overlay["debate_id"],)).fetchone()
            db.execute(
                """
                INSERT INTO risk_overlay (id, debate_id, as_of_date, exposure_scale, symbol_caps_json, rationale,
                                          evidence_ids_json, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (overlay["overlay_id"], overlay["debate_id"], overlay["as_of_date"], overlay["exposure_scale"],
                 canonical_json(overlay["symbol_caps"]), overlay["rationale"], canonical_json(overlay["evidence_ids"]),
                 overlay["created_at"], overlay["expires_at"]),
            )
            self._event(db, debate, "overlay_decided", role, overlay["rationale"], overlay["evidence_ids"], {"overlay": overlay})
            self._event(db, debate, "debate_completed", role, "风控辩论完成", overlay["evidence_ids"], {"overlay": overlay})

    def fail_interrupted(self):
        with ledger_transaction(self.ledger, write=True) as db:
            rows = db.execute("SELECT * FROM risk_debate WHERE status IN ('PENDING', 'RUNNING')").fetchall()
            for debate in rows:
                self._event(
                    db, debate, "debate_failed", None, "Risk debate interrupted by application restart",
                    (), {"code": "DEBATE_INTERRUPTED", "status": 500},
                )

    def fail(self, debate_id, error: MarketError):
        for attempt in range(2):
            try:
                self._fail(debate_id, error)
                return
            except sqlite3.Error as exc:
                primary_code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
                if attempt == 0 and primary_code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    continue
                LOGGER.exception("Could not persist failure for risk debate %s", debate_id)
                raise

    def _fail(self, debate_id, error: MarketError):
        with ledger_transaction(self.ledger, write=True) as db:
            debate = db.execute("SELECT * FROM risk_debate WHERE id = ?", (debate_id,)).fetchone()
            if debate["status"] in TERMINAL.values():
                return
            row = db.execute(
                "SELECT data_json FROM risk_debate_event WHERE debate_id = ? ORDER BY sequence DESC LIMIT 1",
                (debate_id,),
            ).fetchone()
            role = json.loads(row[0])["role"] if row else None
            self._event(db, debate, "debate_failed", role, str(error), (), {
                "code": error.code, "status": error.status, "details": error.details,
            })

    def cursor(self, debate_id, last_event_id):
        with ledger_transaction(self.ledger) as db:
            if db.execute("SELECT 1 FROM risk_debate WHERE id = ?", (debate_id,)).fetchone() is None:
                raise MarketError(404, "DEBATE_NOT_FOUND", "Risk debate does not exist")
            if not last_event_id:
                return 0
            row = db.execute(
                "SELECT sequence FROM risk_debate_event WHERE debate_id = ? AND id = ?", (debate_id, last_event_id),
            ).fetchone()
            if row is None:
                raise MarketError(422, "VALIDATION_ERROR", "Last-Event-ID does not belong to this debate")
            return row["sequence"]

    def page(self, debate_id, cursor):
        with ledger_transaction(self.ledger) as db:
            rows = db.execute(
                "SELECT sequence, id, event_type, data_json FROM risk_debate_event "
                "WHERE debate_id = ? AND sequence > ? ORDER BY sequence LIMIT 100", (debate_id, cursor),
            ).fetchall()
            status = db.execute("SELECT status FROM risk_debate WHERE id = ?", (debate_id,)).fetchone()[0]
        return rows, status in TERMINAL.values()

    def latest(self, symbol: str | None, target: date | None) -> dict:
        now = datetime.now(UTC)
        params = {"symbol": symbol, "now": utc_text(now), "day": (target or now.date()).isoformat()}
        # The explicit as-of date can select a still-live debate run on historical input.
        active = "o.created_at <= :now AND o.expires_at > :now AND o.as_of_date <= :day"
        if target is not None and target != now.date():
            params["day_start"] = utc_text(datetime.combine(target, time.min, UTC))
            params["day_end"] = utc_text(datetime.combine(target, time.max, UTC))
            active = """
                (o.as_of_date = :day AND o.expires_at > :now AND o.created_at <= :now)
                OR (o.as_of_date <= :day AND o.created_at <= :day_end AND o.expires_at > :day_start)
            """
        with ledger_transaction(self.ledger) as db:
            row = db.execute(
                f"""
                SELECT o.* FROM risk_overlay o JOIN risk_debate d ON o.debate_id = d.id
                WHERE ({active}) AND (:symbol IS NULL OR EXISTS (
                    SELECT 1 FROM json_each(d.symbols_json) WHERE value = :symbol
                ))
                ORDER BY o.created_at DESC, o.id DESC LIMIT 1
                """, params,
            ).fetchone()
            overlay = overlay_data(row)
            evidence = self.evidence.load(db, overlay["evidence_ids"]) if overlay else []
        return {"overlay": overlay, "evidence": evidence}
