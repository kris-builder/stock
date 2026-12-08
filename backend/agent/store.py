import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from ..market.models import MarketError
from ..quant.strategy_store import new_id
from .llm import Completion


TERMINAL = {"run_completed": "COMPLETED", "run_failed": "FAILED"}
TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class ResearchStore:
    def __init__(self, ledger: Path):
        self.ledger = ledger
        migration = Path(__file__).resolve().parents[1] / "migrations" / "005_research_run.sqlite.sql"
        with self._db() as db:
            db.executescript(migration.read_text("utf-8"))

    @contextmanager
    def _db(self, *, write=False):
        with closing(sqlite3.connect(self.ledger)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def create(self, prompt, universe, model_profile, max_iterations):
        run_id, now = new_id(), utc_now()
        with self._db(write=True) as db:
            db.execute(
                "INSERT INTO research_run (id, prompt, universe_json, model_profile, max_iterations, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run_id, prompt, json.dumps(universe), model_profile, max_iterations, now, now),
            )
        return run_id

    def claim(self, run_id):
        with self._db(write=True) as db:
            return db.execute(
                "UPDATE research_run SET status = 'RUNNING', updated_at = ? WHERE id = ? AND status = 'PENDING'",
                (utc_now(), run_id),
            ).rowcount == 1

    def add_usage(self, run_id, completion: Completion):
        with self._db(write=True) as db:
            current = db.execute("SELECT estimated_cost_usd FROM research_run WHERE id = ?", (run_id,)).fetchone()
            cost = Decimal(current[0]) + completion.estimated_cost_usd
            db.execute(
                "UPDATE research_run SET prompt_tokens = prompt_tokens + ?, completion_tokens = completion_tokens + ?, "
                "total_tokens = total_tokens + ?, estimated_cost_usd = ?, updated_at = ? WHERE id = ?",
                (completion.prompt_tokens, completion.completion_tokens, completion.total_tokens,
                 format(cost, "f"), utc_now(), run_id),
            )

    def emit(self, run_id, event_type, node, iteration, summary, payload=None):
        with self._db(write=True) as db:
            run = db.execute("SELECT * FROM research_run WHERE id = ?", (run_id,)).fetchone()
            if run["status"] in TERMINAL.values():
                return
            now, event_id = utc_now(), new_id()
            data = {
                "event_id": event_id, "run_id": run_id, "node": node, "iteration": iteration,
                "timestamp": now, "summary": summary, "payload": payload if payload is not None else {},
                "token_usage": {field: run[field] for field in TOKEN_FIELDS},
                "estimated_cost_usd": run["estimated_cost_usd"],
            }
            db.execute(
                "INSERT INTO research_event (id, run_id, event_type, data_json) VALUES (?, ?, ?, ?)",
                (event_id, run_id, event_type, json.dumps(data, allow_nan=False)),
            )
            db.execute(
                "UPDATE research_run SET status = ?, updated_at = ? WHERE id = ?",
                (TERMINAL.get(event_type, run["status"]), now, run_id),
            )

    def cursor(self, run_id, last_event_id):
        with self._db() as db:
            if db.execute("SELECT 1 FROM research_run WHERE id = ?", (run_id,)).fetchone() is None:
                raise MarketError(404, "RESEARCH_RUN_NOT_FOUND", "Research run does not exist")
            if not last_event_id:
                return 0
            row = db.execute(
                "SELECT sequence FROM research_event WHERE run_id = ? AND id = ?", (run_id, last_event_id),
            ).fetchone()
            if row is None:
                raise MarketError(422, "VALIDATION_ERROR", "Last-Event-ID does not belong to this run")
            return row["sequence"]

    def page(self, run_id, cursor):
        with self._db() as db:
            rows = db.execute(
                "SELECT sequence, id, event_type, data_json FROM research_event "
                "WHERE run_id = ? AND sequence > ? ORDER BY sequence LIMIT 100", (run_id, cursor),
            ).fetchall()
            status = db.execute("SELECT status FROM research_run WHERE id = ?", (run_id,)).fetchone()[0]
        return rows, status in TERMINAL.values()

    def fail(self, run_id, code, summary):
        with self._db() as db:
            row = db.execute(
                "SELECT data_json FROM research_event WHERE run_id = ? ORDER BY sequence DESC LIMIT 1",
                (run_id,),
            ).fetchone()
        last = json.loads(row[0]) if row else {}
        self.emit(run_id, "run_failed", last.get("node", "Strategist"), last.get("iteration", 1),
                  summary, {"code": code})

    def fail_interrupted_runs(self):
        with self._db() as db:
            runs = db.execute("SELECT id FROM research_run WHERE status IN ('PENDING', 'RUNNING')").fetchall()
        for run in runs:
            self.fail(run["id"], "RUN_INTERRUPTED", "Research run was interrupted by an application restart")

    def apply_gate_status(self, strategy_id, version_id, trials, status):
        # The Wave 2 store persists reports without changing the strategy status.
        # Guard against an HTTP caller adding a version or starting another trial meanwhile.
        with self._db(write=True) as db:
            updated = db.execute(
                "UPDATE strategy SET status = ?, updated_at = ? WHERE id = ? AND trials_count = ? "
                "AND status IN ('DRAFT', 'BACKTESTING', 'GATE_FAILED', 'VERIFIED') AND ? = ("
                "SELECT id FROM strategy_version WHERE strategy_id = ? ORDER BY version_no DESC LIMIT 1)",
                (status, utc_now(), strategy_id, trials, version_id, strategy_id),
            )
            return updated.rowcount == 1
