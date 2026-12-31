import logging
import threading
from datetime import timedelta
from uuid import uuid4

from backend.copilot.models import MarketError

from .chat_store import ChatEntry, env_int
from .goals import digest, missing, uid

log = logging.getLogger(__name__)
RELEASE = "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) end return 0"
RENEW = "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('expire',KEYS[1],ARGV[2]) end return 0"


def conversation_for(owner, name):
    if name.startswith("~owner~"):
        missing()
    return name if owner == "default" else "~owner~" + digest(owner) + ":" + name


def duration(key, default):
    return timedelta(seconds=env_int("COPILOT_" + key, default, minimum=0))


def check_context(c, context):
    check_turn(c, context.conversation_id, context.turn_id, context.owner_id)


def check_turn(c, conv, turn, owner=None):
    row = c.execute(
        """SELECT *,least(lease_expires_at,execution_deadline_at)>clock_timestamp() AS live
        FROM chat_run_lease WHERE conversation_id=%s AND turn_id=%s FOR UPDATE""",
        (conv, turn),
    ).fetchone()
    if row and (
        row["status"] != "running"
        or row["cancel_requested_at"]
        or not row["live"]
        or (owner and row["owner_id"] != owner)
    ):
        raise MarketError(409, "RUN_CANCELLED", "Execution no longer active")


class Control:
    def __init__(self):
        self.done = threading.Event()
        self.cancelled = threading.Event()
        self.hook = None
        self.fragments = []

    def bind(self, hook):
        self.hook = hook
        if self.cancelled.is_set():
            self.cancel()

    def cancel(self):
        self.cancelled.set()
        hook, self.hook = self.hook, None
        if hook:
            try:
                hook()
            except Exception:
                log.exception("Stream close failed")

    def check(self):
        if self.cancelled.is_set():
            raise MarketError(409, "RUN_CANCELLED", "Cancelled")


class RunRegistry:
    def __init__(self, service):
        self.service = service
        self.store = service.chat_store
        self.db = service.database
        self.redis = service.lock_redis
        self.worker = str(uuid4())
        self.local = {}
        self.stop = threading.Event()

    def release(self, conv, worker, run):
        try:
            self.redis.eval(RELEASE, 1, "lock:chat:" + conv, f"{worker}:{run}")
        except Exception:
            log.exception("Redis release failed")

    def begin_turn_with_lease(self, owner, conv, message, symbol, request):
        run = str(self.store.allocate_entry_id())
        if request:
            with self.db.connect() as c:
                self.duplicate(c, conv, request)
        self.recover(conv)
        seconds = env_int("COPILOT_CHAT_LEASE_SECONDS", 30)
        acquired = self.redis.set("lock:chat:" + conv, f"{self.worker}:{run}", nx=True, ex=seconds)
        try:
            with self.db.connect() as c:
                from .goals import lock

                self.service.memory_store.lock(c, owner)
                lock(c, owner)
                self.store._lock(c, conv)
                self.duplicate(c, conv, request)
                if (
                    not acquired
                    or not c.execute(
                        """INSERT INTO chat_run_lease(run_id,owner_id,conversation_id,turn_id,worker_id,
                    lease_expires_at,execution_deadline_at) VALUES(%s,%s,%s,%s,%s,clock_timestamp()+%s,clock_timestamp()+%s)
                    ON CONFLICT DO NOTHING RETURNING run_id""",
                        (
                            run,
                            owner,
                            conv,
                            run,
                            self.worker,
                            timedelta(seconds=seconds),
                            duration("CHAT_EXECUTION_TIMEOUT_SECONDS", 180),
                        ),
                    ).fetchone()
                ):
                    raise MarketError(409, "SESSION_BUSY", "Conversation busy")
                turn = self.store.begin_turn(
                    conv, run, message, symbol, request, owner_id=owner, connection=c
                )
        except BaseException:
            if acquired:
                self.release(conv, self.worker, run)
            raise
        control = self.local[run] = Control()
        threading.Thread(target=self.monitor, args=(turn, control), daemon=True).start()
        return turn

    @staticmethod
    def duplicate(c, conv, request):
        if request:
            row = c.execute(
                "SELECT turn_id FROM chat_entry WHERE conversation_id=%s AND request_id=%s", (conv, request)
            ).fetchone()
            if row:
                raise MarketError(409, "DUPLICATE_REQUEST", "Request already accepted", [row])

    def monitor(self, turn, control):
        seconds = env_int("COPILOT_CHAT_LEASE_SECONDS", 30)
        while not control.done.wait(min(seconds / 3, env_int("COPILOT_CANCEL_POLL_INTERVAL_SECONDS", 1))):
            if self.stop.is_set():
                return
            try:
                with self.db.connect() as c:
                    row = c.execute(
                        """UPDATE chat_run_lease SET heartbeat_at=clock_timestamp(),lease_expires_at=clock_timestamp()+%s
                     WHERE run_id=%s AND worker_id=%s AND status='running' AND cancel_requested_at IS NULL
                     AND least(lease_expires_at,execution_deadline_at)>clock_timestamp() RETURNING run_id""",
                        (timedelta(seconds=seconds), turn.turn_id, self.worker),
                    ).fetchone()
                if not row:
                    if not control.done.is_set():
                        control.cancel()
                        self.finalize_chat_run(
                            turn, ChatEntry("turn_failed", payload={"error": "RUN_CANCELLED"})
                        )
                    control.done.set()
                    self.local.pop(turn.turn_id, None)
                    return
                self.redis.eval(
                    RENEW, 1, "lock:chat:" + turn.conversation_id, f"{self.worker}:{turn.turn_id}", seconds
                )
            except Exception:
                log.exception("Chat heartbeat failed")

    def cancel(self, owner, run):
        with self.db.connect() as c:
            row = (
                c.execute(
                    """UPDATE chat_run_lease SET cancel_requested_at=CASE WHEN status='running' THEN
             coalesce(cancel_requested_at,clock_timestamp()) ELSE cancel_requested_at END
             WHERE owner_id=%s AND run_id=%s RETURNING status,run_id""",
                    (owner, uid(run)),
                ).fetchone()
                or missing()
            )
        control = self.local.get(str(row["run_id"]))
        if control and row["status"] == "running":
            threading.Thread(target=control.cancel, daemon=True).start()
        return row

    def finalize_chat_run(self, turn, entry, *, recovery=False):
        conv, run = turn.conversation_id, turn.turn_id
        control = self.local.get(run)
        with self.db.connect() as c:
            self.store._lock(c, conv)
            row = c.execute(
                "SELECT * FROM chat_run_lease WHERE conversation_id=%s AND turn_id=%s FOR UPDATE", (conv, run)
            ).fetchone()
            ts = c.execute("SELECT clock_timestamp() AS ts").fetchone()["ts"]
            if row:
                if row["status"] != "running":
                    return False
                expiry = min(row["lease_expires_at"], row["execution_deadline_at"])
                if recovery:
                    if expiry + duration("CHAT_LEASE_GRACE_SECONDS", 10) > ts:
                        return False
                elif row["worker_id"] != self.worker or expiry <= ts:
                    return False
                if row["cancel_requested_at"]:
                    entry = ChatEntry("turn_failed", payload={"error": "RUN_CANCELLED"}, usage=entry.usage)
                status = (
                    "recovered"
                    if recovery
                    else (
                        "completed"
                        if entry.entry_type == "assistant_final"
                        else "cancelled"
                        if entry.payload.get("error") in ("RUN_CANCELLED", "stream_closed")
                        else "failed"
                    )
                )
                c.execute(
                    """UPDATE chat_run_lease SET status=%s,error_code=%s,finished_at=clock_timestamp(),updated_at=now()
                 WHERE run_id=%s""",
                    (status, entry.payload.get("error"), row["run_id"]),
                )
            elif (
                not recovery
                or not c.execute(
                    """SELECT 1 FROM chat_entry u WHERE u.conversation_id=%s AND u.turn_id=%s
             AND u.entry_type='user_message' AND (u.created_at+%s<=%s OR EXISTS(
              SELECT 1 FROM chat_entry f WHERE f.conversation_id=u.conversation_id AND f.seq>u.seq
              AND f.entry_type IN ('assistant_final','turn_failed') AND f.created_at+%s<=%s))""",
                    (
                        conv,
                        run,
                        duration("LEGACY_TURN_STALE_SECONDS", 86400),
                        self.store.now_fn(),
                        duration("LEGACY_SUPERSEDED_GRACE_SECONDS", 60),
                        self.store.now_fn(),
                    ),
                ).fetchone()
            ):
                return False
            if not c.execute(
                """SELECT 1 FROM chat_entry WHERE conversation_id=%s AND turn_id=%s
             AND entry_type IN ('assistant_final','turn_failed')""",
                (conv, run),
            ).fetchone():
                if entry.entry_type == "turn_failed":
                    entry.payload["partial_text"] = "".join(control.fragments) if control else ""
                    entry.payload["tool_entries"] = [
                        r["id"]
                        for r in c.execute(
                            "SELECT id::text FROM chat_entry WHERE conversation_id=%s AND turn_id=%s AND entry_type='tool_result'",
                            (conv, run),
                        )
                    ]
                self.store._insert(
                    c, conv, run, self.store._latest_seq(c, conv) + 1, entry, self.store.now_fn()
                )
        if row:
            self.release(conv, row["worker_id"], run)
        if control:
            control.done.set()
            self.local.pop(run, None)
            if recovery:
                control.cancel()
        return entry.entry_type == "assistant_final"

    def recover(self, conv=None):
        from types import SimpleNamespace

        with self.db.connect() as c:
            rows = c.execute(
                """SELECT u.conversation_id,u.turn_id FROM chat_entry u
             LEFT JOIN chat_run_lease l USING(conversation_id,turn_id)
             WHERE u.entry_type='user_message' AND (%s::text IS NULL OR u.conversation_id=%s)
             AND ((l.status='running' AND least(l.lease_expires_at,l.execution_deadline_at)+%s<=now())
             OR (l.run_id IS NULL AND NOT EXISTS (SELECT 1 FROM chat_entry e WHERE e.conversation_id=u.conversation_id
             AND e.turn_id=u.turn_id AND e.entry_type IN ('assistant_final','turn_failed'))))""",
                (conv, conv, duration("CHAT_LEASE_GRACE_SECONDS", 10)),
            ).fetchall()
        for r in rows:
            self.finalize_chat_run(
                SimpleNamespace(**r),
                ChatEntry("turn_failed", payload={"error": "RUN_RECOVERED"}),
                recovery=True,
            )

    def loop(self):
        while not self.stop.wait(env_int("COPILOT_RECOVERY_SWEEP_INTERVAL_SECONDS", 15)):
            try:
                self.recover()
            except Exception:
                log.exception("Chat recovery failed")
