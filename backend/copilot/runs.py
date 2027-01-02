import logging
import threading
from dataclasses import dataclass
from datetime import timedelta
from math import ceil
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

from backend.copilot.models import MarketError

from .chat_store import ChatEntry, env_int
from .deadline import remaining, timeout_for
from .tasks import missing, uid

log = logging.getLogger(__name__)


def conversation_for(owner, name):
    """Single-user local runtime: preserve original conversation_id without owner prefix rewriting."""
    return name


def duration(key, default):
    return timedelta(seconds=env_int("COPILOT_" + key, default, minimum=0))


@dataclass
class _ActiveRun:
    run_id: str
    owner_id: str
    conversation_id: str
    control: "Control"
    status: str = "running"
    cancel_requested: bool = False


_REGISTRY_LOCK = threading.Lock()
_RUNS_BY_TURN: dict[str, _ActiveRun] = {}


def check_context(c, context):
    check_turn(c, context.conversation_id, context.turn_id, context.owner_id)


def check_turn(c, conv, turn, owner=None):
    with _REGISTRY_LOCK:
        active = _RUNS_BY_TURN.get(str(turn))
    if active is not None:
        if (
            active.conversation_id != conv
            or active.status != "running"
            or active.cancel_requested
            or active.control.cancelled.is_set()
            or monotonic() >= active.control.deadline
            or (owner and active.owner_id != owner)
        ):
            raise MarketError(409, "RUN_CANCELLED", "Execution no longer active")
        return
    closed = c.execute(
        """SELECT 1 FROM chat_entry
        WHERE conversation_id=%s AND turn_id=%s
          AND entry_type IN ('assistant_final','turn_failed')
        LIMIT 1""",
        (conv, turn),
    ).fetchone()
    if closed:
        raise MarketError(409, "RUN_CANCELLED", "Execution no longer active")


class Control:
    def __init__(self, deadline=float("inf")):
        self.deadline = deadline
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
        if monotonic() >= self.deadline:
            raise TimeoutError("chat deadline")


class RunRegistry:
    def __init__(self, service):
        self.service = service
        self.store = service.chat_store
        self.db = service.database
        self.locks = service.locks
        registry = getattr(service, "runs", None)
        self.worker = registry.worker if registry else str(uuid4())
        self.local = registry.local if registry else {}
        self._lock = registry._lock if registry else threading.Lock()
        self._active_by_conv: dict[str, _ActiveRun] = (
            registry._active_by_conv if registry else {}
        )
        self._runs_by_id: dict[str, _ActiveRun] = (
            registry._runs_by_id if registry else {}
        )
        self.stop = threading.Event()

    def begin_turn_with_lease(self, owner, conv, message, symbol, request):
        run = str(self.store.allocate_entry_id())
        if request:
            with self.db.connect() as c:
                self.duplicate(c, conv, request)
        self.recover(conv)
        turn_limit = timeout_for("turn")
        seconds = remaining(
            min(
                turn_limit,
                env_int("COPILOT_CHAT_EXECUTION_TIMEOUT_SECONDS", ceil(turn_limit)),
            )
        )
        control = Control(monotonic() + seconds)
        active = _ActiveRun(
            run_id=run,
            owner_id=owner,
            conversation_id=conv,
            control=control,
        )
        with self._lock:
            existing = self._active_by_conv.get(conv)
            if existing is not None and existing.status == "running":
                raise MarketError(409, "SESSION_BUSY", "Conversation busy")
            self._active_by_conv[conv] = active
            self._runs_by_id[run] = active
            self.local[run] = control
            with _REGISTRY_LOCK:
                _RUNS_BY_TURN[run] = active
        try:
            with self.db.connect() as c:
                self.service.memory_store.lock(c, owner)
                self.store._lock(c, conv)
                self.duplicate(c, conv, request)
                turn = self.store.begin_turn(
                    conv, run, message, symbol, request, owner_id=owner, connection=c
                )
        except BaseException:
            with self._lock:
                if self._active_by_conv.get(conv) is active:
                    self._active_by_conv.pop(conv, None)
                self._runs_by_id.pop(run, None)
                self.local.pop(run, None)
                with _REGISTRY_LOCK:
                    _RUNS_BY_TURN.pop(run, None)
            raise
        return turn

    @staticmethod
    def duplicate(c, conv, request):
        if request:
            row = c.execute(
                "SELECT turn_id FROM chat_entry WHERE conversation_id=%s AND request_id=%s",
                (conv, request),
            ).fetchone()
            if row:
                raise MarketError(409, "DUPLICATE_REQUEST", "Request already accepted", [row])

    def cancel(self, owner, run):
        run_id = str(uid(run))
        with self._lock:
            active = self._runs_by_id.get(run_id)
            if active is not None:
                if active.owner_id != owner:
                    missing()
                status = active.status
                if status == "running":
                    active.cancel_requested = True
                    control = active.control
                else:
                    control = None
            else:
                control = None
                status = None
        if control is not None:
            control.cancel()
        if status is not None:
            return {"run_id": run_id, "status": status}
        with self.db.connect() as c:
            row = c.execute(
                """SELECT entry_type, payload_json FROM chat_entry
                WHERE turn_id=%s AND entry_type IN ('assistant_final','turn_failed')
                ORDER BY seq DESC LIMIT 1""",
                (run_id,),
            ).fetchone()
        if row is None:
            missing()
        if row["entry_type"] == "assistant_final":
            final_status = "completed"
        elif (row["payload_json"] or {}).get("error") in ("RUN_CANCELLED", "stream_closed"):
            final_status = "cancelled"
        elif (row["payload_json"] or {}).get("error") == "RUN_RECOVERED":
            final_status = "recovered"
        else:
            final_status = "failed"
        return {"run_id": run_id, "status": final_status}

    def finalize_chat_run(self, turn, entry, *, recovery=False):
        conv, run = turn.conversation_id, turn.turn_id
        with self._lock:
            active = self._runs_by_id.get(run)
            control = active.control if active else self.local.get(run)
            if active is not None:
                if active.status != "running":
                    return False
                if recovery:
                    if monotonic() < active.control.deadline and not active.control.cancelled.is_set():
                        return False
                else:
                    if monotonic() >= active.control.deadline:
                        entry = ChatEntry(
                            "turn_failed",
                            payload={"error": "TURN_FAILED", "reason": "TimeoutError"},
                            usage=entry.usage,
                        )
                    if active.cancel_requested or active.control.cancelled.is_set():
                        entry = ChatEntry(
                            "turn_failed",
                            payload={"error": "RUN_CANCELLED"},
                            usage=entry.usage,
                        )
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
                active.status = status
                if self._active_by_conv.get(conv) is active:
                    self._active_by_conv.pop(conv, None)
            elif not recovery:
                return False

        try:
            with self.db.connect() as c:
                self.store._lock(c, conv)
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
        except Exception:
            if active is not None:
                with self._lock:
                    active.status = "running"
                    active.control.cancel()
            raise
        if control is not None:
            control.done.set()
            if recovery:
                control.cancel()
        with self._lock:
            self.local.pop(run, None)
            with _REGISTRY_LOCK:
                if _RUNS_BY_TURN.get(run) is active:
                    _RUNS_BY_TURN.pop(run, None)
        return entry.entry_type == "assistant_final"

    def recover(self, conv=None):
        with self.db.connect() as c:
            rows = c.execute(
                """SELECT u.conversation_id, u.turn_id
                FROM chat_entry u
                WHERE u.entry_type = 'user_message'
                  AND (%s::text IS NULL OR u.conversation_id = %s)
                  AND NOT EXISTS (
                      SELECT 1 FROM chat_entry e
                      WHERE e.conversation_id = u.conversation_id
                        AND e.turn_id = u.turn_id
                        AND e.entry_type IN ('assistant_final', 'turn_failed')
                  )
                ORDER BY u.seq""",
                (conv, conv),
            ).fetchall()
        for r in rows:
            with self._lock:
                active = self._runs_by_id.get(r["turn_id"])
                if (
                    active is not None
                    and active.status == "running"
                    and monotonic() < active.control.deadline
                    and not active.control.cancelled.is_set()
                ):
                    continue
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
