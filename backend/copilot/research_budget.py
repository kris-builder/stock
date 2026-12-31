"""Cumulative execution allowance. Manual descendants share the initial task account."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from time import monotonic

from backend.copilot.models import MarketError

from .chat_store import env_int
from .deadline import deadline_monotonic, remaining
from .market import SHANGHAI
from .tasks import cfg, now

PRICING = "research-v1-byte-bound"
FIELDS = ("steps", "searches", "model_calls", "tokens", "cost_usd")


class Exhausted(Exception):
    pass


class Lost(Exception):
    pass


class NotSent(Exception):
    pass


def limits(depth, changes, previous=None):
    deep = depth in ("deep", "custom")
    ceiling = previous or {
        "max_steps": 8 if deep else 4,
        "max_searches": 32 if deep else 16,
        "max_model_calls": 16 if deep else 8,
        "max_tokens": 100000,
        "max_duration_seconds": min(
            420 if deep else 180, env_int("COPILOT_RESEARCH_TIMEOUT_SECONDS", 420)
        ),
        "max_cost_usd": 1,
    }
    if not isinstance(changes, dict) or changes.keys() - ceiling.keys():
        raise MarketError(400, "INVALID_BUDGET", "Unknown limit")
    result = ceiling.copy()
    for k, v in changes.items():
        if (
            type(v) not in ((int, float) if k == "max_cost_usd" else (int,))
            or not (0 <= v <= ceiling[k])
            or (k in ("max_steps", "max_duration_seconds") and not v)
        ):
            raise MarketError(400, "INVALID_BUDGET", "Invalid or increased limit")
        result[k] = v
    return result


def balance(c, r):
    used = c.execute(
        """select coalesce(sum(steps),0) steps,coalesce(sum(searches),0) searches,
 coalesce(sum(model_calls),0) model_calls,coalesce(sum(tokens),0) tokens,coalesce(sum(cost_usd),0) cost_usd
 from research_budget_ledger where scope_type='task' and scope_id=%s and status!='released'""",
        (r["budget_id"],),
    ).fetchone()
    b = r["spec"]["budget"]
    left = {k: Decimal(str(b["max_" + k])) - used[k] for k in FIELDS}
    left["duration_seconds"] = (
        max(0, (r["total_deadline_at"] - now(c)).total_seconds())
        if r["total_deadline_at"]
        else b["max_duration_seconds"]
    )
    return {"used": used, "remaining": left}


def research_owner_lock(c, owner):
    c.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s,0))",
        ("research-owner:" + owner,),
    )


@dataclass(frozen=True)
class ResearchAutonomyPolicy:
    enabled: bool = False
    max_depth: str = "quick"
    tasks: int = 10
    steps: int = 32
    searches: int = 128
    cost_usd: Decimal = Decimal(5)
    freshness_seconds: int = 21600
    callback_max_chars: int = 400

    @classmethod
    def environment(cls):
        def value(name, default):
            return os.getenv("COPILOT_RESEARCH_" + name, str(default))

        return cls(
            value("AUTO_ENABLED", "false").lower() == "true",
            value("AUTO_MAX_DEPTH", "quick"),
            *(
                int(value("DAILY_MAX_" + name, n))
                for name, n in (("TASKS", 10), ("STEPS", 32), ("SEARCHES", 128))
            ),
            Decimal(value("DAILY_MAX_COST_USD", 5)),
            int(value("FRESHNESS_SECONDS", 21600)),
            max(1, int(value("CALLBACK_MAX_CHARS", 400))),
        )


class Budget:
    def policy(self, owner):
        return (
            self.owner_policies.get(owner)
            or self.default_policy
            or ResearchAutonomyPolicy.environment()
        )

    def check_daily(self, c, owner, additional=None):
        policy = self.policy(owner)
        instant = now(c)
        start = instant.astimezone(SHANGHAI).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        end = start + timedelta(days=1)
        used = c.execute(
            """select coalesce(sum(steps),0) steps,coalesce(sum(searches),0) searches,
          coalesce(sum(cost_usd),0) cost_usd from research_budget_ledger where owner_id=%s
          and created_at >= %s and created_at < %s and status in ('reserved','settled','unknown_held')""",
            (owner, start, end),
        ).fetchone()
        count = c.execute(
            """select count(*) n from background_task where owner_id=%s and task_type='stock_research'
          and created_at >= %s and created_at < %s""",
            (owner, start, end),
        ).fetchone()["n"]
        # Active accounts already include the next debit. Moving it to the ledger is neutral.
        active = c.execute(
            """select distinct on (r.budget_id) r.*,v.spec from research_run r
          join background_task t on t.id=r.task_id join research_plan_version v on v.plan_id=r.plan_id
          and v.version=r.plan_version where r.owner_id=%s and t.status in ('pending','running')""",
            (owner,),
        ).fetchall()
        for row in active:
            left = balance(c, row)["remaining"]
            for k in used:
                used[k] += left[k]
        if count + int(additional is not None) > policy.tasks or any(
            used[k] + Decimal(str((additional or {}).get(k, 0))) > getattr(policy, k)
            for k in used
        ):
            if additional is None:
                raise Exhausted()
            raise MarketError(409, "DAILY_BUDGET_EXHAUSTED", "上海自然日研究额度不足")

        return instant

    def __init__(self, service):
        self.owner_policies = {}
        self.default_policy = None
        self.db = service.database
        self.tasks = service.tasks
        self.pool = ThreadPoolExecutor(
            min(cfg("MAX_WORKERS", 4), env_int("COPILOT_RESEARCH_PARALLEL_WORKERS", 4)),
            thread_name_prefix="research-source",
        )

    def run(self, c, tid, *, for_update: bool = False):
        return c.execute(
            """select r.*,v.spec,p.parent_report_id from research_run r join research_plan_version v
  on v.plan_id=r.plan_id and v.version=r.plan_version join research_plan p on p.id=r.plan_id
  where r.task_id=%s"""
            + (" FOR UPDATE OF r" if for_update else ""),
            (tid,),
        ).fetchone()

    def deadline(self, c, tid):
        r = self.run(c, tid, for_update=True)
        if not r:
            return None
        duration = timedelta(seconds=r["spec"]["budget"]["max_duration_seconds"])
        total = r["total_deadline_at"] or now(c) + duration
        c.execute(
            "update research_run set total_deadline_at=%s where task_id=%s",
            (total, tid),
        )
        c.execute(
            "update research_budget_ledger set status='unknown_held' where scope_type='task' and scope_id=%s and status='reserved'",
            (r["budget_id"],),
        )
        return min(
            now(c)
            + timedelta(seconds=env_int("COPILOT_RESEARCH_ATTEMPT_SECONDS", 420)),
            total,
        )

    def check(self, c, t, r, token):
        if (
            not r
            or t["status"] != "running"
            or t["worker_id"] != self.tasks.worker
            or t["lease_epoch"] != token["lease_epoch"]
            or t["cancel_requested_at"]
            or min(
                t["execution_deadline_at"],
                t["lease_expires_at"],
                r["total_deadline_at"],
            )
            <= now(c)
        ):
            raise Lost()

    def lock_run(self, c, token, *, guarded=False):
        if not guarded and token.get("goal_id"):
            from .proactive import guard

            if not guard(c, token):
                raise Lost()
        t = c.execute(
            "select * from background_task where id=%s for update", (token["id"],)
        ).fetchone()
        r = self.run(c, t["id"], for_update=True)
        self.check(c, t, r, token)
        return r

    def reserve(self, t, **usage):
        with self.db.connect() as c:
            if not t.get("goal_id"):
                research_owner_lock(c, t["owner_id"])
            r = self.lock_run(c, t)
            instant = self.check_daily(c, t["owner_id"])
            left = balance(c, r)["remaining"]
            if left["duration_seconds"] <= 1 or any(
                Decimal(str(v)) > left[k] for k, v in usage.items()
            ):
                raise Exhausted()
            return c.execute(
                """insert into research_budget_ledger(owner_id,scope_type,scope_id,attempt_no,lease_epoch,pricing_version,usage_source,status,steps,searches,model_calls,tokens,cost_usd,created_at)
   values(%s,'task',%s,%s,%s,%s,'estimated','reserved',%s,%s,%s,%s,%s,%s) returning reservation_id""",
                (
                    r["owner_id"],
                    r["budget_id"],
                    t["retry_count"] + 1,
                    t["lease_epoch"],
                    PRICING,
                    *(usage.get(k, 0) for k in FIELDS),
                    instant,
                ),
            ).fetchone()["reservation_id"]

    def settle(self, rid, status, ms=0):
        if status not in ("settled", "released", "unknown_held"):
            raise ValueError(status)
        with self.db.connect() as c:
            return c.execute(
                """update research_budget_ledger set status=%s,settled_at=clock_timestamp(),duration_ms=%s
    where reservation_id=%s and status='reserved'""",
                (status, ms, rid),
            ).rowcount

    def call(self, t, fn, **usage):
        rid = self.reserve(t, **usage)
        start = monotonic()

        def invoke():
            try:
                with self.db.connect() as c:
                    self.lock_run(c, t)
                    remaining(60)
            except (Lost, TimeoutError) as e:
                raise NotSent from e
            return fn()

        future = None
        try:
            with self.db.connect() as c:
                r = self.lock_run(c, t)
                timeout = (
                    min(t["execution_deadline_at"], r["total_deadline_at"]) - now(c)
                ).total_seconds()
            ctx = copy_context()
            ctx.run(deadline_monotonic.set, monotonic() + timeout)
            future = self.pool.submit(ctx.run, invoke)
            result = future.result(timeout=timeout)
            with self.db.connect() as c:
                self.lock_run(c, t)
        except NotSent:
            self.settle(rid, "released")
            raise Lost()
        except Exception:
            self.settle(
                rid, "released" if future is None or future.cancel() else "unknown_held"
            )
            raise
        self.settle(rid, "settled", int((monotonic() - start) * 1000))
        return result
