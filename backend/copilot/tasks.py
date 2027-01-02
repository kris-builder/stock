import hashlib
import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from backend.copilot.models import MarketError

from .chat_store import env_int
from .deadline import deadline_scope, remaining

log = logging.getLogger(__name__)


def missing():
    raise MarketError(404, "NOT_FOUND", "Resource not found")


def uid(value):
    try:
        return UUID(str(value))
    except ValueError:
        missing()


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def payload(data):
    if not isinstance(data, dict) or set(data) - {"trade_date"}:
        raise MarketError(400, "INVALID_REQUEST", "Invalid payload")
    day = data.get("trade_date")
    if day is not None:
        try:
            if datetime.strptime(day, "%Y-%m-%d").date().isoformat() != day:
                raise ValueError
        except (TypeError, ValueError) as e:
            raise MarketError(400, "INVALID_REQUEST", "Invalid trade date") from e
    return {"trade_date": day}


def _task_lock(c, owner):
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('copilot:task:' || %s, 0))", (owner,))


class ApprovalWorkflowSeam(Protocol):
    def resume(self, owner_id: str, task_id: str, decision: dict) -> dict: ...


def cfg(name, default):
    return env_int(
        "COPILOT_TASK_" + name,
        default,
        minimum=0 if name in ("DEFAULT_MAX_RETRIES", "LEASE_GRACE_SECONDS") else 1,
    )


def now(c):
    return c.execute("SELECT clock_timestamp() AS ts").fetchone()["ts"]


def event(c, t, kind):
    c.execute(
        """INSERT INTO task_event(task_id,owner_id,lease_epoch,event_type,stage,progress,detail_json)
     VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (
            t["id"],
            t["owner_id"],
            t["lease_epoch"],
            kind,
            t["stage"],
            t["progress"],
            Jsonb({"error": t["error_code"]}),
        ),
    )


def terminal(c, t, status, error=None, ref=None, summary=None):
    if t["task_type"] == "stock_research":
        c.execute(
            "update research_run set stop_reason=coalesce(stop_reason,%s) where task_id=%s",
            (error or status, t["id"]),
        )
    row = c.execute(
        """UPDATE background_task SET status=%s,stage=%s,finished_at=clock_timestamp(),updated_at=clock_timestamp(),
     progress=CASE WHEN %s='succeeded' THEN 100 ELSE progress END,error_code=%s,error_message=%s,
     result_ref_json=%s,result_summary_json=%s WHERE id=%s RETURNING *""",
        (status, status, status, error, error, Jsonb(ref), Jsonb(summary), t["id"]),
    ).fetchone()
    event(c, row, status)
    c.execute(
        """INSERT INTO task_callback_outbox(task_id,owner_id,consumer_name,terminal_status,payload_json,max_attempts)
     VALUES(%s,%s,'local_history',%s,%s,%s)""",
        (
            t["id"],
            t["owner_id"],
            status,
            Jsonb({"status": status, "result": summary}),
            cfg("CALLBACK_MAX_ATTEMPTS", 5),
        ),
    )
    return row


def retry(c, t, error):
    if t["cancel_requested_at"]:
        return terminal(c, t, "cancelled")
    if t["retry_count"] >= t["max_retries"]:
        return terminal(c, t, "failed", error)
    delay = min(cfg("RETRY_MAX_SECONDS", 300), cfg("RETRY_BASE_SECONDS", 5) * 2 ** t["retry_count"])
    row = c.execute(
        """UPDATE background_task SET status='pending',stage='retry',retry_count=retry_count+1,
     next_retry_at=clock_timestamp()+%s,worker_id=NULL,error_code=%s,error_message=%s,updated_at=now()
     WHERE id=%s RETURNING *""",
        (timedelta(seconds=delay), error, error, t["id"]),
    ).fetchone()
    event(c, row, "retry")
    return row


class Tasks:
    def __init__(self, service):
        self.service = service
        self.db = service.database
        self.worker = str(uuid4())
        self.slots = threading.BoundedSemaphore(cfg("MAX_WORKERS", 2))
        self._signals = {}
        self._signal_lock = threading.Lock()
        self.stop = threading.Event()
        self.validators = {"eod_brief": payload}
        self.handlers = {"eod_brief": self.brief}

    def dispatch(self, owner, task_type, payload, key=None, channel="http", context=None):
        if (
            channel == "http"
            and not context
            and (not isinstance(payload, dict) or set(payload) != {"trade_date"})
        ):
            raise MarketError(400, "INVALID_REQUEST", "Expected trade_date or null")
        if channel == "http" and key:
            key = "manual:" + key
        if context:
            channel = "agent"
            owner = context.owner_id
            key = "agent:" + digest([context.conversation_id, context.turn_id, context.tool_call_id])
        with self.db.connect() as c:
            _task_lock(c, owner)
            result = self._enqueue(c, owner, task_type, payload, key, channel, context)
            if context:
                from .runs import check_context

                check_context(c, context)
            return result

    def _enqueue(self, c, owner, kind, data, key, channel, context=None):
        if kind != "eod_brief":
            raise MarketError(400, "INVALID_REQUEST", "Unsupported task")
        return self.enqueue(c, owner, kind, data, key, channel, context)

    def enqueue(self, c, owner, kind, data, key, channel, context=None):
        p = self.validators[kind](data)
        fingerprint = digest([None, kind, p, channel])
        if key:
            prior = c.execute(
                "SELECT * FROM background_task WHERE owner_id=%s AND idempotency_key=%s", (owner, key)
            ).fetchone()
            if prior:
                if prior["request_hash"] != fingerprint:
                    raise MarketError(409, "IDEMPOTENCY_CONFLICT", "Request changed")
                return prior
        if kind == "eod_brief" and p["trade_date"] is None:
            latest = c.execute(
                """SELECT max(trade_date) AS d FROM market_bar_cache JOIN watchlist_item USING(symbol)"""
            ).fetchone()["d"]
            if latest:
                p["trade_date"] = latest.isoformat()
        return self._insert(c, owner, kind, p, key, channel, fingerprint, context)

    def _insert(
        self,
        c,
        owner,
        kind,
        p,
        key,
        channel,
        fingerprint,
        context=None,
        conversation=None,
        created_at=None,
    ):
        trigger = {"scheduler": "scheduled", "event": "event"}.get(channel, "once")
        t = c.execute(
            """INSERT INTO background_task(owner_id,source_channel,trigger_type,conversation_id,turn_id,
         task_type,idempotency_key,request_hash,payload_json,payload_summary,max_retries,created_at)
         VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,coalesce(%s,now())) RETURNING *""",
            (
                owner,
                channel,
                trigger,
                context.conversation_id if context else conversation,
                context and context.turn_id,
                kind,
                key,
                fingerprint,
                Jsonb(p),
                json.dumps(p),
                cfg("DEFAULT_MAX_RETRIES", 3),
                created_at,
            ),
        ).fetchone()
        event(c, t, "pending")
        return t

    def read(self, owner, tid=None, action=None):
        with self.db.connect() as c:
            if tid is None:
                return {
                    "items": c.execute(
                        "SELECT * FROM background_task WHERE owner_id=%s ORDER BY created_at DESC", (owner,)
                    ).fetchall()
                }
            t = (
                c.execute(
                    "SELECT * FROM background_task WHERE owner_id=%s AND id=%s FOR UPDATE", (owner, uid(tid))
                ).fetchone()
                or missing()
            )
            if action == "cancel":
                return self._cancel(c, t)
            if action == "redrive":
                c.execute(
                    """UPDATE task_callback_outbox SET attempts=0,next_attempt_at=now(),delivery_status='pending'
                 WHERE task_id=%s AND delivery_status='dead'""",
                    (t["id"],),
                )
            if action in ("callbacks", "redrive"):
                return {
                    "items": c.execute(
                        "SELECT * FROM task_callback_outbox WHERE task_id=%s", (t["id"],)
                    ).fetchall()
                }
            if action != "artifact":
                return t
            if not (t["result_ref_json"] or {}).get("artifact_id"):
                raise MarketError(404, "ARTIFACT_NOT_AVAILABLE", "Artifact not available")
            if t["finished_at"] + timedelta(days=cfg("RESULT_TTL_DAYS", 30)) <= now(c):
                missing()
        try:
            return json.loads(self.service.artifact_store.read(t["result_ref_json"]["artifact_id"]))
        except FileNotFoundError:
            missing()

    def protected_artifact_ids(self):
        with self.db.connect() as c:
            return {
                r["artifact"]
                for r in c.execute(
                    """SELECT result_ref_json->>'artifact_id' AS artifact FROM background_task
             WHERE status='succeeded' AND result_ref_json ? 'artifact_id' AND finished_at>now()-%s""",
                    (timedelta(days=cfg("RESULT_TTL_DAYS", 30)),),
                )
            }

    def _signal(self, t):
        with self._signal_lock:
            return self._signals.get((t["id"], t["lease_epoch"]))

    def cancelled(self, t):
        signal = self._signal(t)
        return bool(t.get("cancel_requested_at") or (signal and signal.is_set()))

    def _cancel(self, c, t):
        if t["status"] == "pending":
            return terminal(c, t, "cancelled")
        if t["status"] == "running" and not t["cancel_requested_at"]:
            t = c.execute(
                "UPDATE background_task SET cancel_requested_at=clock_timestamp(),updated_at=now() WHERE id=%s RETURNING *",
                (t["id"],),
            ).fetchone()
            event(c, t, "cancel_requested")
            if signal := self._signal(t):
                signal.set()
        return t

    def claim(self):
        with self.db.connect() as c:
            rows = c.execute("""select * from background_task where status='pending'
                 and (next_retry_at is null or next_retry_at<=now()) order by created_at""").fetchall()
        for row in rows:
            if result := self._claim(row):
                return result

    def _claim(self, candidate):
        with self.db.connect() as c:
            t = c.execute(
                """select * from background_task where id=%s and status='pending'
                 and (next_retry_at is null or next_retry_at<=now()) for update skip locked""",
                (candidate["id"],),
            ).fetchone()
            if not t:
                return
            deadline = now(c) + timedelta(seconds=cfg("EXECUTION_TIMEOUT_SECONDS", 300))
            if candidate["task_type"] == "stock_research":
                deadline = self.service.research.deadline(c, t["id"])
                if deadline is None or deadline <= now(c):
                    terminal(
                        c,
                        c.execute("select * from background_task where id=%s", (t["id"],)).fetchone(),
                        "failed",
                        "budget_exhausted" if deadline else "invalid_plan",
                    )
                    return None
            t = c.execute(
                """UPDATE background_task SET status='running',stage='started',progress=0,started_at=clock_timestamp(),
             worker_id=%s,lease_epoch=lease_epoch+1,lease_expires_at=%s,
             execution_deadline_at=%s,updated_at=now() WHERE id=%s RETURNING *""",
                (
                    self.worker,
                    deadline,
                    deadline,
                    t["id"],
                ),
            ).fetchone()
            event(c, t, "running")
            return t

    def advance_with_publish(self, token, publish_fn):
        return self.advance(token, publish_fn=publish_fn)

    def advance(
        self, token, stage=None, progress=0, *, result=None, error=None, retryable=True, publish_fn=None
    ):
        with self.db.connect() as c:
            t = c.execute("SELECT * FROM background_task WHERE id=%s FOR UPDATE", (token["id"],)).fetchone()
            if (
                t["status"] != "running"
                or t["worker_id"] != self.worker
                or t["lease_epoch"] != token["lease_epoch"]
                or min(t["lease_expires_at"], t["execution_deadline_at"]) <= now(c)
            ):
                return False
            if t["cancel_requested_at"]:
                terminal(c, t, "cancelled")
                return False
            if result and t["task_type"] == "stock_research":
                raise ValueError("Research requires atomic publication")
            if publish_fn:
                run = self.service.research.lock_run(c, t, guarded=True)
                if token["handled_supplement_version"] != run["supplement_version"]:
                    return "supplement"
                if error is None:
                    result = publish_fn(c, run)
                    self.service.research.check(c, t, run, token)
            if error:
                if retryable:
                    retry(c, t, error)
                else:
                    terminal(c, t, "failed", error)
            elif result:
                terminal(c, t, "succeeded", None, *result)
            elif stage:
                row = c.execute(
                    "UPDATE background_task SET stage=%s,progress=%s,updated_at=now() WHERE id=%s RETURNING *",
                    (stage, progress, t["id"]),
                ).fetchone()
                event(c, row, "progress")
            return True

    def recover(self):
        with self.db.connect() as c:
            grace = timedelta(seconds=cfg("LEASE_GRACE_SECONDS", 10))
            candidates = c.execute(
                """select * from background_task where status='running'
                and (worker_id<>%s or least(lease_expires_at,execution_deadline_at)+%s<=now())""",
                (self.worker, grace),
            ).fetchall()
        for candidate in candidates:
            with self.db.connect() as c:
                t = c.execute(
                    """select * from background_task where id=%s and status='running'
                    and (worker_id<>%s or least(lease_expires_at,execution_deadline_at)+%s<=now())
                    for update skip locked""",
                    (candidate["id"], self.worker, grace),
                ).fetchone()
                if t:
                    if signal := self._signal(t):
                        signal.set()
                    retry(c, t, "TIMEOUT")

    def brief(self, t):
        if not self.advance(t, "collect", 10):
            return
        data = self.service.brief.get_brief(t["payload_json"]["trade_date"])
        if not self.advance(t, "publish", 85):
            return
        artifact = self.service.artifact_store.put(json.dumps(data, ensure_ascii=False, default=str))
        self.advance(
            t, result=({"artifact_id": artifact}, {k: data[k] for k in ("trade_date", "watchlist_count")})
        )

    def execute(self, t):
        key = (t["id"], t["lease_epoch"])
        signal = threading.Event()
        with self._signal_lock:
            self._signals[key] = signal
        try:
            # Close the gap between the claim transaction and local registration.
            if not self.advance(t):
                return
            seconds = (t["execution_deadline_at"] - datetime.now(UTC)).total_seconds()
            with deadline_scope(seconds):
                remaining(seconds)
                if signal.is_set():
                    self.advance(t)
                else:
                    self.handlers[t["task_type"]](t)
        except Exception as exc:
            log.exception("Task failed")
            self.advance(t, error=type(exc).__name__)
        finally:
            with self._signal_lock:
                self._signals.pop(key, None)

    def launch(self):
        if not self.slots.acquire(False):
            return False

        def work():
            try:
                self.execute(t)
            finally:
                self.slots.release()

        try:
            t = self.claim()
            if t:
                threading.Thread(target=work, daemon=True).start()
                return True
        except BaseException:
            self.slots.release()
            raise
        self.slots.release()
        return False

    def consume(self, c, row):
        if c.execute(
            """INSERT INTO task_callback_receipt(consumer_name,task_id) VALUES(%s,%s)
         ON CONFLICT DO NOTHING RETURNING id""",
            (row["consumer_name"], row["task_id"]),
        ).fetchone():
            t = c.execute("SELECT * FROM background_task WHERE id=%s", (row["task_id"],)).fetchone()
            if (
                t["task_type"] == "stock_research"
                and t["conversation_id"]
                and row["consumer_name"] == "local_history"
            ):
                self.service.research.callback(c, t)
            event(c, t, "callback_processed")

    def deliver(self):
        with self.db.connect() as c:
            row = c.execute("""SELECT * FROM task_callback_outbox WHERE
             (delivery_status='pending' AND next_attempt_at<=now()) OR (delivery_status='delivering' AND lease_expires_at<=now())
             ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED""").fetchone()
            if not row:
                return False
            if row["attempts"] >= row["max_attempts"]:
                c.execute(
                    "UPDATE task_callback_outbox SET delivery_status='dead',last_error='expired' WHERE id=%s",
                    (row["id"],),
                )
                return True
            row = c.execute(
                """UPDATE task_callback_outbox SET worker_id=%s,lease_epoch=lease_epoch+1,attempts=attempts+1,
             delivery_status='delivering',lease_expires_at=clock_timestamp()+%s WHERE id=%s RETURNING *""",
                (self.worker, timedelta(seconds=cfg("CALLBACK_LEASE_SECONDS", 30)), row["id"]),
            ).fetchone()
        error = None
        try:
            with self.db.connect() as c:
                self.consume(c, row)
        except Exception as exc:
            log.exception("Callback delivery failed")
            error = type(exc).__name__
        status = ("dead" if row["attempts"] >= row["max_attempts"] else "pending") if error else "delivered"
        with self.db.connect() as c:
            c.execute(
                """UPDATE task_callback_outbox SET delivery_status=%s,last_error=%s,next_attempt_at=now()+%s,
             delivered_at=CASE WHEN %s='delivered' THEN now() END WHERE id=%s AND worker_id=%s AND lease_epoch=%s
             AND delivery_status='delivering' AND lease_expires_at>clock_timestamp()""",
                (
                    status,
                    error,
                    timedelta(seconds=cfg("CALLBACK_RETRY_BASE_SECONDS", 5) * 2 ** (row["attempts"] - 1)),
                    status,
                    row["id"],
                    self.worker,
                    row["lease_epoch"],
                ),
            )
        return True

    def loop(self):
        while not self.stop.is_set():
            try:
                self.recover()
                self.service.proactive.tick()
                while not self.stop.is_set() and self.launch():
                    pass
                while not self.stop.is_set() and self.deliver():
                    pass
            except Exception:
                log.exception("Background poll failed")
            self.stop.wait(cfg("POLL_INTERVAL_SECONDS", 2))
