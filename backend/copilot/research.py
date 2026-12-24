from datetime import datetime

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from backend.market.models import MarketError

from .goals import digest, missing, uid
from .research_budget import PRICING, Budget, balance, limits
from .research_graph import execute_graph
from .research_sources import SH, TOOLS
from .tasks import event, now


def invalid(code="INVALID_PLAN", status=400):
    raise MarketError(status, code, code)


def validate(p):
    if (
        set(p) != {"plan_id", "plan_version", "run_id"}
        or type(p["plan_version"]) != int
        or p["plan_version"] < 1
    ):
        invalid()
    return {
        "plan_id": str(uid(p["plan_id"])),
        "plan_version": p["plan_version"],
        "run_id": str(uid(p["run_id"])),
    }


def texts(values):
    if not isinstance(values, list) or any(
        not isinstance(x, str) or not x.strip() or len(x) > 1000 or "\0" in x for x in values
    ):
        invalid()
    return [x.strip() for x in values]


def specification(data, old=None):
    old = old or {}
    depth = old.get("depth", data.get("depth", "quick"))
    if depth not in ("quick", "deep", "custom"):
        invalid()
    focus = texts(data.get("focus_areas", old.get("focus_areas", [])))
    objective = texts([data.get("objective", old.get("objective", "全面研究"))])[0]
    default = ["行情", "财务表现", "重大披露"] if objective == "全面研究" else [objective]
    questions = texts(
        data.get("questions", default if "objective" in data else old.get("questions", default))
    )
    scope = texts(data.get("scope", old.get("scope", list(TOOLS))))
    if not questions or not scope or set(scope) - set(TOOLS):
        invalid()
    b = limits(depth, data.get("budget", {}), old.get("budget"))
    return {
        "objective": objective,
        "questions": questions,
        "focus_areas": focus,
        "scope": scope,
        "depth": depth,
        "budget": b,
        "pricing_version": PRICING,
        "pricing": "本地规划与核验免费，向量化/重排按输入字节上界每百万 1 USD 估算",
    }


def owned(c, table, owner, id, *, for_update: bool = False):
    lock = " FOR UPDATE" if for_update else ""
    return (
        c.execute(f"select * from {table} where owner_id=%s and id=%s{lock}", (owner, uid(id))).fetchone()
        or missing()
    )


def view(p):
    return {
        **{k: v for k, v in p.items() if k != "spec"},
        **p["spec"],
        "effective_budget": p["spec"]["budget"],
    }


class Research(Budget):
    def __init__(self, service):
        super().__init__(service)
        self.service = service
        self.tasks.validators["stock_research"] = validate
        self.tasks.handlers["stock_research"] = self.execute

    def execute(self, t):
        try:
            payload = validate(t["payload_json"])
            with self.db.connect() as c:
                r = self.run(c, t["id"], for_update=True)
                if not r or payload != {
                    "plan_id": str(r["plan_id"]),
                    "plan_version": r["plan_version"],
                    "run_id": str(r["id"]),
                }:
                    invalid()
        except (MarketError, TypeError, ValueError):
            self.tasks.advance(t, error="invalid_plan", retryable=False)
            return
        execute_graph(self, t)

    def attachment(self, owner, report_id, document_id):
        with self.db.connect() as c:
            report=owned(c,"research_report",owner,report_id)
            if not any(ref.get("document_id")==document_id and ref.get("cell")
                       for ref in report["content"]["evidence_refs"]):
                missing()
            doc=c.execute("""select raw_bytes from announcement_document
                where id=%s and parse_status='parsed'""",(uid(document_id),)).fetchone()
            return bytes(doc["raw_bytes"]) if doc else missing()

    def write(self, owner, action, id, data, key):
        # Resolve outside the transaction. Planning is local and never sends a model request.
        fingerprint = digest([action, id, data])

        def replay(c):
            prior = c.execute(
                "select * from research_receipt where owner_id=%s and key=%s", (owner, key)
            ).fetchone()
            if prior and prior["fingerprint"] != fingerprint:
                invalid("IDEMPOTENCY_CONFLICT", 409)
            return prior and prior["response"]

        if key:
            with self.db.connect() as c:
                if result := replay(c):
                    return result
        if action in ("create", "continue"):
            parent = id if action == "continue" else data.get("parent_report_id")
            if parent is not None:
                with self.db.connect() as c:
                    base = owned(c, "research_report", owner, parent, for_update=True)
                if data.get("symbol", base["symbol"]) != base["symbol"]:
                    invalid()
                data = {"as_of": base["as_of"].isoformat(), **data, "symbol": base["symbol"], "parent_report_id": parent}
            q = texts([data.get("symbol")])[0]
            items = self.service.catalog.search(q, 30)["items"]
            if len(items) > 1:
                raise MarketError(409, "AMBIGUOUS_SYMBOL", "Select a security", {"candidates": items})
            if not items or items[0]["asset_type"] != "stock":
                invalid("INVALID_SYMBOL")
            data = {**data, "symbol": items[0]["symbol"]}
        with self.db.connect() as c:
            if key:
                c.execute(
                    "select pg_advisory_xact_lock(hashtextextended(%s,0))", ("research:" + owner + ":" + key,)
                )
                if result := replay(c):
                    return result
            result = self.change(c, owner, action, id, data)
            if key:
                c.execute(
                    "insert into research_receipt(owner_id,key,fingerprint,response) values(%s,%s,%s,%s)",
                    (owner, key, fingerprint, Jsonb(jsonable_encoder(result))),
                )
            return result

    def change(self, c, owner, action, id, data):
        editable = {"questions", "scope", "budget", "objective", "focus_areas"}
        if action in ("create", "continue"):
            if data.keys() - editable - {"symbol", "depth", "parent_report_id", "as_of"}:
                invalid()
            try:
                cut = datetime.fromisoformat(data["as_of"]) if "as_of" in data else now(c)
            except (ValueError, TypeError):
                invalid()
            if not cut.tzinfo or cut > now(c):
                invalid()
            spec = specification(data)
            p = c.execute(
                """insert into research_plan(owner_id,symbol,as_of,parent_report_id,spec)
    values(%s,%s,%s,%s,%s) returning *""",
                (owner, data["symbol"], cut.astimezone(SH), data.get("parent_report_id"), Jsonb(spec)),
            ).fetchone()
            c.execute(
                """insert into research_budget_ledger(owner_id,scope_type,scope_id,attempt_no,lease_epoch,pricing_version,usage_source,status,settled_at)
    values(%s,'plan',%s,1,0,%s,'actual','settled',clock_timestamp())""",
                (owner, p["id"], PRICING),
            )
            return view(p)
        if action in ("edit", "start"):
            p = owned(c, "research_plan", owner, id, for_update=True)
            v = p["version"]
            if type(data.get("expected_version")) != int or data["expected_version"] != v:
                invalid("VERSION_CONFLICT", 409)
            if action == "edit":
                if data.keys() - editable - {"expected_version"}:
                    invalid()
                spec = {**p["spec"], **specification(data, p["spec"])}
                return view(
                    c.execute(
                        "update research_plan set version=version+1,spec=%s where id=%s returning *",
                        (Jsonb(spec), p["id"]),
                    ).fetchone()
                )
            if set(data) != {"expected_version"}:
                invalid()
            prior = c.execute(
                "select task_id from research_run where plan_id=%s and plan_version=%s and is_initial_start",
                (p["id"], v),
            ).fetchone()
            if prior:
                return prior
            limits(p["spec"]["depth"], p["spec"]["budget"])
            c.execute(
                "insert into research_plan_version(plan_id,version,spec) values(%s,%s,%s)",
                (p["id"], v, Jsonb(p["spec"])),
            )
            return self.enqueue(c, p, v)
        t = owned(c, "background_task", owner, id, for_update=True)
        r = self.run(c, t["id"], for_update=True) or missing()
        if r["owner_id"] != owner:
            missing()
        if action == "cancel":
            if data:
                invalid()
            return self.tasks._cancel(c, t)
        if action == "retry":
            if t["status"] != "failed":
                invalid("NOT_FAILED", 409)
            if data:
                invalid()
            if prior := c.execute(
                "select task_id from research_run where retry_of_task_id=%s", (t["id"],)
            ).fetchone():
                return prior
            left = balance(c, r)["remaining"]
            if min(left[k] for k in ("steps", "searches", "duration_seconds")) <= 0:
                invalid("BUDGET_EXHAUSTED", 409)
            return self.enqueue(
                c, owned(c, "research_plan", owner, r["plan_id"], for_update=True), r["plan_version"], r
            )
        if t["status"] not in ("pending", "running") or t["cancel_requested_at"]:
            raise MarketError(409, "TASK_ALREADY_FINISHED", "Use /reports/{id}/continue")
        if set(data) != {"question"}:
            invalid()
        event(c, t, "supplement")
        return c.execute(
            "update research_run set supplements=supplements||%s,supplement_version=supplement_version+1 where id=%s returning supplement_version",
            (Jsonb(texts([data["question"]])), r["id"]),
        ).fetchone()

    def enqueue(self, c, p, v, prior=None):
        run = c.execute("select copilot_uuidv7() id").fetchone()["id"]
        t = self.tasks.enqueue(
            c,
            p["owner_id"],
            "stock_research",
            {"plan_id": p["id"], "plan_version": v, "run_id": run},
            None,
            None,
            "http",
        )
        old = prior or {}
        return c.execute(
            """insert into research_run(id,owner_id,symbol,task_id,plan_id,plan_version,is_initial_start,retry_of_task_id,budget_id,as_of,total_deadline_at,supplement_version,supplements)
  values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning task_id""",
            (
                run,
                p["owner_id"],
                p["symbol"],
                t["id"],
                p["id"],
                v,
                not prior,
                old.get("task_id"),
                old.get("budget_id", t["id"]),
                p["as_of"],
                old.get("total_deadline_at"),
                old.get("supplement_version", 0),
                Jsonb(old.get("supplements", [])),
            ),
        ).fetchone()

    def list(self, owner, kind, limit, page, symbol=None, status=None, from_date=None, to_date=None):
        table = {
            "plans": "research_plan",
            "reports": "research_report",
            "tasks": "research_run r join background_task t on t.id=r.task_id and t.owner_id=r.owner_id",
        }[kind]
        alias = "r" if kind == "tasks" else table
        fields = {
            "tasks": """t.id as id, r.id as run_id, r.task_id, r.owner_id, r.symbol, r.as_of,
                r.plan_id, r.plan_version, r.is_initial_start, r.retry_of_task_id, r.budget_id,
                r.total_deadline_at, r.supplement_version, r.supplements, r.stop_reason,
                r.published_report_id, r.published_report_id as report_id, t.status, t.stage,
                t.progress, t.created_at""",
            "plans": "*",
            "reports": "id,task_id,symbol,as_of,parent_report_id,branch_id,delivery_status,created_at,content->>'summary' as summary",
        }[kind]
        args = [owner]
        sql = f"select {fields} from {table} where {alias}.owner_id=%s"
        for field, value in (
            ("symbol=", symbol),
            ("status=", status),
            ("(created_at at time zone 'Asia/Shanghai')::date>=", from_date),
            ("(created_at at time zone 'Asia/Shanghai')::date<=", to_date),
        ):
            if value is not None:
                sql += " and " + field + "%s"
                args.append(value)
        with self.db.connect() as c:
            rows = c.execute(
                sql + " order by created_at desc," + alias + ".id limit %s offset %s",
                (*args, limit, (page - 1) * limit),
            ).fetchall()
            return {"items": [view(x) for x in rows] if kind == "plans" else rows}

    def read(self, owner, kind, id, section=None, page=1, page_size=20):
        with self.db.connect() as c:
            if kind == "plans":
                return view(owned(c, "research_plan", owner, id, for_update=False))
            if kind == "tasks":
                t = owned(c, "background_task", owner, id, for_update=False)
                r = self.run(c, t["id"], for_update=False) or missing()
                if r["owner_id"] != owner:
                    missing()
                steps = c.execute(
                    "select * from research_run_step where run_id=%s order by id", (r["id"],)
                ).fetchall()
                count = c.execute(
                    "select count(distinct content->>'source_url') n from research_evidence_snapshot where run_id=%s",
                    (r["id"],),
                ).fetchone()["n"]
                questions = r["spec"]["questions"] + r["spec"]["focus_areas"] + r["supplements"]
                remaining = [
                    q
                    for q in questions
                    if not any(x["question"] == q and x["status"] == "succeeded" for x in steps)
                ]
                if r["published_report_id"]:
                    remaining = c.execute(
                        "select content->'open_questions' as questions from research_report where id=%s and owner_id=%s",
                        (r["published_report_id"], owner),
                    ).fetchone()["questions"]
                return {
                    **t,
                    "task_id": r["task_id"],
                    "run_id": r["id"],
                    "symbol": r["symbol"],
                    "as_of": r["as_of"],
                    "plan_id": r["plan_id"],
                    "plan_version": r["plan_version"],
                    **balance(c, r),
                    "report_id": r["published_report_id"],
                    "stop_reason": r["stop_reason"],
                    "steps": steps,
                    "source_count": count,
                    "remaining_questions": remaining,
                    "supplement_version": r["supplement_version"],
                    "effective_budget": r["spec"]["budget"],
                    "total_deadline_at": r["total_deadline_at"],
                }
            report = owned(c, "research_report", owner, id, for_update=False)
            sections = c.execute(
                """select * from research_report_section where report_id=%s and (%s::text is null or section=%s)
    order by id limit %s offset %s""",
                (report["id"], section, section, page_size, (page - 1) * page_size),
            ).fetchall()
            content = report.pop("content")
            if section is not None:
                return {**report, "sections": sections}
            return {**report, **content, "sections": sections}
