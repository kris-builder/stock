import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from croniter import croniter
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from backend.copilot.models import MarketError

from .chat_store import env_int, estimate_tokens


def missing():
    raise MarketError(404, "NOT_FOUND", "Resource not found")


def uid(value):
    try:
        return UUID(str(value))
    except ValueError:
        missing()


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def lock(c, owner):
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('copilot:goal:' || %s,0))", (owner,))


def next_time(kind, spec, zone, now, *, previous=False):
    try:
        tz = ZoneInfo(zone)
        if kind == "none":
            return None
        if kind == "once":
            dt = datetime.fromisoformat(spec["run_at"])
            return (dt if dt.tzinfo else dt.replace(tzinfo=tz)).astimezone(UTC)
        if kind == "interval":
            seconds = spec["interval_seconds"]
            if type(seconds) != int or seconds < 1:
                raise ValueError
            return now + timedelta(seconds=seconds)
        expr = spec["cron"]
        fields = expr.split()
        if len(fields) != 5:
            raise ValueError
        it = croniter(expr, now.astimezone(tz))
        while True:
            d = (it.get_prev if previous else it.get_next)(datetime)
            if not (d.fold and all(f.isdigit() for f in fields[:2])):
                return d.astimezone(UTC)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as e:
        raise MarketError(400, "INVALID_REQUEST", "Invalid schedule") from e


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


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    authorized: StrictBool = False
    level: int = Field(default=0, ge=0, le=4, strict=True)
    allowed_task_types: list[Literal["eod_brief", "stock_research"]] = []
    min_interval_seconds: int = Field(default=0, ge=0, strict=True)


class Goal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1)
    objective: str = Field(min_length=1)
    status: Literal["active", "paused", "completed", "cancelled"] = "active"
    task_type: Literal["eod_brief", "stock_research"] | None = None
    task_payload: dict = {}
    schedule_type: Literal["none", "once", "interval", "cron"] = "none"
    schedule_spec: dict = {}
    timezone: str = "Asia/Shanghai"
    auth_scope: Scope = Scope()
    notification_prefs: dict = {}


def public(row):
    return jsonable_encoder(
        {k.removesuffix("_json"): v for k, v in row.items() if k not in ("owner_id", "observed_json")}
    )


def get_goal(c, owner, gid, write=False):
    return (
        c.execute(
            "SELECT * FROM copilot_goal WHERE owner_id=%s AND id=%s" + (" FOR UPDATE" if write else ""),
            (owner, uid(gid)),
        ).fetchone()
        or missing()
    )


class Goals:
    def __init__(self, service):
        self.service = service
        self.db = service.database

    def read(self, owner, gid=None):
        with self.db.connect() as c:
            if gid is not None:
                return public(get_goal(c, owner, gid))
            return {
                "items": [
                    public(r)
                    for r in c.execute(
                        "SELECT * FROM copilot_goal WHERE owner_id=%s ORDER BY updated_at DESC,id", (owner,)
                    )
                ]
            }

    def write(self, owner, data, gid=None, key=None, context=None, *, report=None):
        actor = "agent" if context else "user"
        if context:
            owner = context.owner_id
            key = json.dumps([context.conversation_id, context.turn_id, context.tool_call_id])
            if "auth_scope" in data:
                raise MarketError(403, "UNAUTHORIZED", "User approval required")
        scope = f"goal:{actor}:{owner}"
        fingerprint = digest([gid, data])
        with self.db.connect() as c:
            lock(c, owner)
            if key:
                receipt = c.execute(
                    "SELECT * FROM operation_receipt WHERE actor_scope=%s AND idempotency_key=%s",
                    (scope, key),
                ).fetchone()
                if receipt:
                    if receipt["request_hash"] != fingerprint:
                        raise MarketError(409, "IDEMPOTENCY_CONFLICT", "Request changed")
                    return receipt["response_body"]
            from .research_budget import research_owner_lock

            research_owner_lock(c, owner)
            old = get_goal(c, owner, gid, True) if gid is not None else None

            base = {}
            if old:
                if type(data.get("expected_version")) != int:
                    raise MarketError(400, "INVALID_REQUEST", "expected_version required")
                if old["version"] != data["expected_version"]:
                    raise MarketError(409, "VERSION_CONFLICT", "Stale version")
                if old["status"] in ("completed", "cancelled"):
                    raise MarketError(409, "INVALID_GOAL_STATE", "Goal closed")
                base = {k: v for k, v in public(old).items() if k in Goal.model_fields}
                data = {k: v for k, v in data.items() if k != "expected_version"}
            if old and all(k in base and base[k] == v for k, v in data.items()):
                result = public(old)
                if key:
                    c.execute(
                        "INSERT INTO operation_receipt(actor_scope,idempotency_key,request_hash,response_body) VALUES(%s,%s,%s,%s)",
                        (scope, key, fingerprint, Jsonb(result)),
                    )
                return result
            if context or ("auth_scope" not in data and set(data) - {"status", "notification_prefs"}):
                base["auth_scope"] = {}
            try:
                g = Goal.model_validate({**base, **data})
            except ValidationError as e:
                raise MarketError(400, "INVALID_REQUEST", "Invalid goal") from e
            if not old and g.status in ("completed", "cancelled"):
                raise MarketError(409, "INVALID_GOAL_STATE", "Invalid initial state")
            tracking = g.task_type == "stock_research"
            invalidate = bool(old and set(data) - {"notification_prefs"})
            if tracking or (old and old["task_type"] == "stock_research"):
                from .proactive import validate_watch

                if (
                    context
                    or not tracking
                    or (not old and not report)
                    or (old and not old["origin_report_id"])
                ):
                    raise MarketError(403, "FORBIDDEN", "Confirm report tracking")
                p = validate_watch(g, old or report)
            else:
                p = payload(g.task_payload)
            due = next_time(g.schedule_type, g.schedule_spec, g.timezone, datetime.now(UTC))
            if old and not set(data) & {"schedule_type", "schedule_spec", "timezone"}:
                due = old["next_run_at"]
            args = (
                g.title,
                g.objective,
                g.status,
                g.task_type,
                Jsonb(p),
                g.schedule_type,
                Jsonb(g.schedule_spec),
                g.timezone,
                due,
                Jsonb(g.auth_scope.model_dump()),
                Jsonb(g.notification_prefs),
            )
            if old:
                row = c.execute(
                    """UPDATE copilot_goal SET title=%s,objective=%s,status=%s,task_type=%s,task_payload_json=%s,
                 schedule_type=%s,schedule_spec_json=%s,timezone=%s,next_run_at=%s,auth_scope_json=%s,notification_prefs_json=%s,
                 version=version+1,updated_at=clock_timestamp() WHERE id=%s RETURNING *""",
                    (*args, old["id"]),
                ).fetchone()
                if tracking and invalidate:
                    row = c.execute(
                        "update copilot_goal set watch_version=version where id=%s returning *", (old["id"],)
                    ).fetchone()
                    c.execute(
                        "update proactive_event_log set status='suppressed',decision='revoked' where goal_id=%s and status in ('pending','waiting_data','waiting_budget','dispatched')",
                        (old["id"],),
                    )
                    self.service.tasks.cancel_goal(c, old["id"])
                    c.execute(
                        "update proactive_notification set status='suppressed' where goal_id=%s and status in ('pending','deferred')",
                        (old["id"],),
                    )
                elif g.status == "cancelled":
                    self.service.tasks.cancel_goal(c, old["id"])
            else:
                conv = context.conversation_id if context else None
                row = c.execute(
                    """INSERT INTO copilot_goal(title,objective,status,task_type,task_payload_json,schedule_type,
                 schedule_spec_json,timezone,next_run_at,auth_scope_json,notification_prefs_json,owner_id,source_type,source_conversation_id,source_entry_id)
                 VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,(SELECT id FROM chat_entry WHERE conversation_id=%s AND turn_id=%s AND entry_type='user_message' LIMIT 1)) RETURNING *""",
                    (*args, owner, actor, conv, conv, context.turn_id if context else None),
                ).fetchone()
                if report:
                    row = self.service.proactive.baseline(c, row, report)
            seq = c.execute(
                """INSERT INTO owner_goal_seq(owner_id,last_revision_seq) VALUES(%s,1)
             ON CONFLICT(owner_id) DO UPDATE SET last_revision_seq=owner_goal_seq.last_revision_seq+1 RETURNING last_revision_seq""",
                (owner,),
            ).fetchone()
            result = public(row)
            c.execute(
                """INSERT INTO goal_revision(goal_id,owner_id,revision_seq,version,action,actor,prev_status,new_status,snapshot_json)
             VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    row["id"],
                    owner,
                    seq["last_revision_seq"],
                    row["version"],
                    "update" if old else "create",
                    actor,
                    old and old["status"],
                    g.status,
                    Jsonb(result),
                ),
            )
            if key:
                c.execute(
                    "INSERT INTO operation_receipt(actor_scope,idempotency_key,request_hash,response_body) VALUES(%s,%s,%s,%s)",
                    (scope, key, fingerprint, Jsonb(result)),
                )
            if context:
                from .runs import check_context

                check_context(c, context)
            return result


def cursor(c, owner, conv, freeze=False):
    prior = c.execute(
        "SELECT last_notified_revision_seq AS n FROM conversation_goal_cursor WHERE owner_id=%s AND conversation_id=%s",
        (owner, conv),
    ).fetchone()
    changes = (
        []
        if freeze
        else [
            dict(r)
            for r in c.execute(
                """SELECT goal_id::text,version,new_status,snapshot_json->>'title' AS title,
     snapshot_json->>'objective' AS objective FROM goal_revision WHERE owner_id=%s AND revision_seq>%s ORDER BY revision_seq""",
                (owner, prior["n"] if prior else 0),
            )
        ]
    )
    c.execute(
        """INSERT INTO conversation_goal_cursor(owner_id,conversation_id,last_notified_revision_seq)
     VALUES(%s,%s,coalesce((SELECT last_revision_seq FROM owner_goal_seq WHERE owner_id=%s),0))
     ON CONFLICT(owner_id,conversation_id) DO UPDATE SET last_notified_revision_seq=excluded.last_notified_revision_seq,updated_at=now()""",
        (owner, conv, owner),
    )
    return "\n[目标实时变更通知] " + json.dumps(changes, ensure_ascii=False) if changes else ""


def freeze(c, owner, conv):
    cursor(c, owner, conv, True)
    items = []
    rows = c.execute(
        "SELECT id::text,title,objective,version FROM copilot_goal WHERE owner_id=%s AND status='active' ORDER BY updated_at DESC,id",
        (owner,),
    ).fetchall()
    for row in rows:
        if len(items) >= env_int("COPILOT_GOAL_SNAPSHOT_MAX_ITEMS", 20):
            break
        if estimate_tokens([*items, row]) <= env_int("COPILOT_GOAL_SNAPSHOT_MAX_TOKENS", 600):
            items.append(row)
    return {"active_goals": items, "omitted_goal_count": len(rows) - len(items)}
