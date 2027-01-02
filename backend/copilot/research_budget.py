"""Shanghai daily admission and per-run step/time limits."""

import os
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import InitVar, dataclass
from datetime import UTC, datetime, timedelta

from backend.copilot.models import MarketError

from .chat_store import env_int
from .deadline import deadline_scope, remaining
from .market import SHANGHAI
from .tasks import cfg, now


class Exhausted(Exception):
    pass


class Lost(Exception):
    pass


def hydrate_task(row: dict | None) -> dict | None:
    if row is None:
        return None
    spec = row.get("spec_json") or row.get("spec") or {}
    supplements = row.get("supplements_json") if "supplements_json" in row else row.get("supplements", [])
    return {
        **row,
        "task_id": row["id"],
        "spec": spec,
        "supplements": list(supplements or []),
    }


def limits(depth, changes, previous=None):
    deep = depth in ("deep", "custom")
    result = {
        "max_steps": 6 if deep else 3,
        "max_duration_seconds": min(
            420 if deep else 180, env_int("COPILOT_RESEARCH_TIMEOUT_SECONDS", 420)
        ),
    }
    if not isinstance(changes, dict):
        raise MarketError(400, "INVALID_BUDGET", "Expected budget object")
    for key, ceiling in result.items():
        ceiling = min(ceiling, (previous or {}).get(key, ceiling))
        value = changes.get(key, ceiling)
        if type(value) is not int or not 1 <= value <= ceiling:
            raise MarketError(400, "INVALID_BUDGET", "Invalid or increased limit")
        result[key] = value
    return result


def balance(c, t):
    # Manual retries inherit the original deadline and all already executed steps across the budget_id chain.
    budget_id = t.get("budget_id") or t.get("id")
    if budget_id is not None:
        row = c.execute(
            """SELECT COALESCE(SUM(jsonb_array_length(steps_json)), 0) AS steps
            FROM background_task
            WHERE budget_id = %s OR id = %s""",
            (budget_id, budget_id),
        ).fetchone()
        used = int(row["steps"]) if row else 0
    else:
        used = len(t.get("steps_json") or [])
    spec = t.get("spec_json") or t.get("spec") or {}
    budget = spec["budget"]
    seconds = budget["max_duration_seconds"]
    if t.get("total_deadline_at"):
        seconds = max(0, (t["total_deadline_at"] - now(c)).total_seconds())
    return {
        "used": {"steps": used},
        "remaining": {"steps": max(0, budget["max_steps"] - used), "duration_seconds": seconds},
    }


def research_owner_lock(c, owner):
    c.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s,0))",
        ("research-owner:" + owner,),
    )


@dataclass(frozen=True)
class ResearchAutonomyPolicy:
    enabled: bool = True
    max_depth: str = "deep"
    daily_max_tasks: int = 20
    callback_max_chars: int = 400
    tasks: InitVar[int | None] = None  # Legacy policy override.

    def __post_init__(self, tasks):
        if tasks is not None:
            object.__setattr__(self, "daily_max_tasks", tasks)

    @classmethod
    def environment(cls):
        return cls(
            enabled=os.getenv("COPILOT_RESEARCH_AUTO_ENABLED", "true").strip().lower() != "false",
            max_depth=os.getenv("COPILOT_RESEARCH_AUTO_MAX_DEPTH", "deep"),
            daily_max_tasks=env_int("COPILOT_RESEARCH_DAILY_MAX_TASKS", 20, minimum=0),
            callback_max_chars=env_int("COPILOT_RESEARCH_CALLBACK_MAX_CHARS", 400),
        )


class Budget:
    def policy(self, owner):
        return (
            self.owner_policies.get(owner)
            or self.default_policy
            or ResearchAutonomyPolicy.environment()
        )

    def check_daily(self, c, owner):
        policy = self.policy(owner)
        instant = now(c)
        start = instant.astimezone(SHANGHAI).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        end = start + timedelta(days=1)
        count = c.execute(
            """select count(*) n from background_task where owner_id=%s and task_type='stock_research'
          and created_at >= %s and created_at < %s""",
            (owner, start, end),
        ).fetchone()["n"]
        if count >= policy.daily_max_tasks:
            raise MarketError(409, "DAILY_BUDGET_EXHAUSTED", "上海自然日研究额度不足")
        return instant

    def __init__(self, service):
        self.owner_policies = {}
        self.default_policy = None
        self.db = service.database
        self.tasks = service.tasks
        self.pool = ThreadPoolExecutor(
            min(cfg("MAX_WORKERS", 2), env_int("COPILOT_RESEARCH_PARALLEL_WORKERS", 4)),
            thread_name_prefix="research-source",
        )

    def run(self, c, tid, *, for_update: bool = False):
        row = c.execute(
            "SELECT * FROM background_task WHERE id=%s AND task_type='stock_research'"
            + (" FOR UPDATE" if for_update else ""),
            (tid,),
        ).fetchone()
        return hydrate_task(row)

    def deadline(self, c, tid):
        r = self.run(c, tid, for_update=True)
        if not r or not (r.get("spec") or {}).get("budget"):
            return None
        duration = timedelta(seconds=r["spec"]["budget"]["max_duration_seconds"])
        total = r["total_deadline_at"] or now(c) + duration
        c.execute(
            "UPDATE background_task SET total_deadline_at=%s WHERE id=%s",
            (total, tid),
        )
        return min(
            now(c)
            + timedelta(seconds=env_int("COPILOT_RESEARCH_ATTEMPT_SECONDS", 420)),
            total,
        )

    def check(self, c, t, r, token):
        if (
            not r
            or self.tasks.cancelled(token)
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
        t = c.execute(
            "SELECT * FROM background_task WHERE id=%s AND task_type='stock_research' FOR UPDATE",
            (token["id"],),
        ).fetchone()
        r = hydrate_task(t)
        self.check(c, t, r, token)
        return r

    def call(self, t, fn, **_legacy):
        """Bound synchronous adapters even when their transport ignores its timeout."""

        def check():
            if self.tasks.cancelled(t):
                raise Lost()
            return remaining(float("inf"))

        def invoke():
            check()
            return fn()

        seconds = (t["execution_deadline_at"] - datetime.now(UTC)).total_seconds()
        with deadline_scope(seconds):
            check()
            future = self.pool.submit(copy_context().run, invoke)
            try:
                while not future.done():
                    wait([future], timeout=min(0.2, check()))
                check()
                return future.result()
            finally:
                future.cancel()
