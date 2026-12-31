import re
from datetime import datetime, timedelta

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from backend.copilot.models import MarketError

from .goals import digest, missing, uid
from .research_budget import PRICING, Budget, balance, limits, research_owner_lock
from .research_graph import execute_graph
from .research_sources import SH, TOOLS
from .research_tools import CANCEL_REQUEST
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
        not isinstance(x, str) or not x.strip() or len(x) > 1000 or "\0" in x
        for x in values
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
    default = (
        ["行情", "财务表现", "重大披露"] if objective == "全面研究" else [objective]
    )
    questions = texts(
        data.get(
            "questions",
            default if "objective" in data else old.get("questions", default),
        )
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
        c.execute(
            f"select * from {table} where owner_id=%s and id=%s{lock}", (owner, uid(id))
        ).fetchone()
        or missing()
    )


def view(p):
    return {
        **{k: v for k, v in p.items() if k != "spec"},
        **{k: v for k, v in p["spec"].items() if not k.startswith("_")},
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
                r = self.run(c, t["id"])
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
        from .disclosures import read_pdf

        with self.db.connect() as c:
            report = owned(c, "research_report", owner, report_id)
            if not any(
                ref.get("document_id") == document_id and (ref.get("cell") or ref.get("page_number"))
                for ref in report["content"]["evidence_refs"]
            ):
                missing()
            doc = c.execute(
                """select file_path,content_sha256 from announcement_document
                where id=%s and parse_status='parsed'""",
                (uid(document_id),),
            ).fetchone()
        return read_pdf(doc) or missing()

    def write(self, owner, action, id, data, key, *, context=None):
        from .runs import check_context

        if key and key.startswith("~") and not context:
            invalid("INVALID_REQUEST")
        if context and (context.owner_id != owner or not context.tool_call_id):
            missing()
        # Resolve outside the transaction. Planning is local and never sends a model request.
        fingerprint = digest([action, id, data])

        def replay(c):
            prior = c.execute(
                "select * from research_receipt where owner_id=%s and key=%s",
                (owner, key),
            ).fetchone()
            if prior and prior["fingerprint"] != fingerprint:
                invalid("IDEMPOTENCY_CONFLICT", 409)
            return prior and prior["response"]

        if key:
            with self.db.connect() as c:
                if result := replay(c):
                    if context:
                        check_context(c, context)
                    return result
        if action in ("create", "continue"):
            parent = id if action == "continue" else data.get("parent_report_id")
            if parent is not None:
                with self.db.connect() as c:
                    base = owned(c, "research_report", owner, parent)
                    if digest(base["content"]) != base["content_sha256"]:
                        missing()
                if data.get("symbol", base["symbol"]) != base["symbol"]:
                    invalid()
                data = {
                    "as_of": base["as_of"].isoformat(),
                    **data,
                    "symbol": base["symbol"],
                    "parent_report_id": parent,
                }
            q = texts([data.get("symbol")])[0]
            items = self.service.catalog.search(q, 30)["items"]
            if len(items) > 1:
                raise MarketError(
                    409, "AMBIGUOUS_SYMBOL", "Select a security", {"candidates": items}
                )
            if not items or items[0]["asset_type"] != "stock":
                invalid("INVALID_SYMBOL")
            data = {**data, "symbol": items[0]["symbol"]}
        with self.db.connect() as c:
            from .goals import lock

            lock(c, owner)
            research_owner_lock(c, owner)
            message = ""
            if context:
                row = (
                    c.execute(
                        """select e.content,e.payload_json->>'symbol' symbol from chat_entry e join chat_run_lease l
                  using(conversation_id,turn_id) where e.conversation_id=%s and e.turn_id=%s and l.owner_id=%s
                  and e.entry_type='user_message'""",
                        (context.conversation_id, context.turn_id, owner),
                    ).fetchone()
                    or missing()
                )
                check_context(c, context)
                message = row["content"] + " " + (row["symbol"] or "")
            if key and (result := replay(c)):
                return result
            result = self.change(c, owner, action, id, data, context, message)
            if context:
                check_context(c, context)
            if key:
                c.execute(
                    "insert into research_receipt(owner_id,key,fingerprint,response) values(%s,%s,%s,%s)",
                    (owner, key, fingerprint, Jsonb(jsonable_encoder(result))),
                )
            return result

    def change(self, c, owner, action, id, data, context=None, message=""):
        editable = {"questions", "scope", "budget", "objective", "focus_areas"}
        if action in ("create", "continue"):
            refresh = context and data.pop("force_refresh", False)
            if (
                data.keys()
                - editable
                - {"symbol", "depth", "parent_report_id", "as_of"}
            ):
                invalid()
            try:
                cut = (
                    datetime.fromisoformat(data["as_of"]) if "as_of" in data else now(c)
                )
            except (ValueError, TypeError):
                invalid()
            if not cut.tzinfo or cut > now(c):
                invalid()
            spec = specification(data)
            spec["as_of_mode"] = "explicit" if "as_of" in data else "default"
            if context:
                spec["_origin_conversation_id"] = context.conversation_id
                spec["_refresh"] = bool(refresh)
                if action == "create":
                    listing = c.execute(
                        "select name from symbol_catalog where symbol=%s",
                        (data["symbol"],),
                    ).fetchone()
                    if data["symbol"][:6] not in message and not (
                        listing and listing["name"] in message
                    ):
                        return {"status": "clarify"}
                if (
                    action == "continue"
                    and re.search("新公告|最新披露|重查一版", message)
                    and not re.search(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}", message)
                ):
                    cut = now(c)
                    spec["as_of_mode"] = "explicit"
                    spec["_refresh"] = True
                if not re.search(
                    "研究|调研|核验|跨期|竞争|持续|对比|多期|冲突|分析|追加|重查|更新|再查|调查|方案|续研|追查|重做|查一版",
                    message,
                ):
                    return {"status": "ordinary"}
                # Reuse before creating a new chat draft, including when daily limits are exhausted.
                request = {
                    "owner_id": owner,
                    "symbol": data["symbol"],
                    "spec": spec,
                    "as_of": cut,
                    "parent_report_id": uid(id) if action == "continue" else None,
                    "source_channel": "agent",
                }
                if matched := self.candidate(c, request):
                    return matched
            p = c.execute(
                """insert into research_plan(owner_id,symbol,as_of,parent_report_id,spec,source_channel)
    values(%s,%s,%s,%s,%s,%s) returning *""",
                (
                    owner,
                    data["symbol"],
                    cut.astimezone(SH),
                    data.get("parent_report_id"),
                    Jsonb(spec),
                    "agent" if context else "http",
                ),
            ).fetchone()
            c.execute(
                """insert into research_budget_ledger(owner_id,scope_type,scope_id,attempt_no,lease_epoch,pricing_version,usage_source,status,settled_at)
    values(%s,'plan',%s,1,0,%s,'actual','settled',clock_timestamp())""",
                (owner, p["id"], PRICING),
            )
            if context:
                return self.start(c, p, context, message)
            return view(p)
        if action in ("edit", "start"):
            p = owned(c, "research_plan", owner, id, for_update=action == "edit")
            v = p["version"]
            if (
                type(data.get("expected_version")) != int
                or data["expected_version"] != v
            ):
                invalid("VERSION_CONFLICT", 409)
            if p["spec"].get("_watch"):
                invalid("WATCH_SCOPE_LOCKED", 409)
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
            return self.start(c, p)
        candidate = owned(c, "background_task", owner, id)
        if candidate["goal_id"]:
            from .proactive import guard

            if not guard(c, candidate, retry=action == "retry"):
                invalid("WATCH_SCOPE_LOCKED", 409)
            if (
                action == "supplement"
                and data.get("question") not in self.run(c, candidate["id"])["spec"]["questions"]
            ):
                invalid("WATCH_SCOPE_LOCKED", 409)
        t = owned(c, "background_task", owner, id, for_update=True)
        r = self.run(c, t["id"], for_update=True) or missing()
        if r["owner_id"] != owner:
            missing()
        if action == "cancel":
            if data:
                invalid()
            if context:
                if not CANCEL_REQUEST.search(message) or re.search(
                    "不要停|别停|不要取消|别取消|不用停|暂不|先别|不想停", message
                ):
                    return {"status": "clarify"}
                if str(id) not in message:
                    targets = c.execute(
                        """with named as (select symbol from symbol_catalog
                             where strpos(%s,name)>0 or strpos(%s,code)>0)
                        select r.task_id from research_run r join background_task t on t.id=r.task_id
                        where r.owner_id=%s and t.status in ('pending','running')
                          and (r.symbol in (select symbol from named)
                               or (not exists(select from named) and t.conversation_id=%s))""",
                        (message, message, owner, context.conversation_id),
                    ).fetchall()
                    if t["status"] in ("pending", "running") and [
                        x["task_id"] for x in targets
                    ] != [t["id"]]:
                        return {"status": "clarify"}
                self.tasks._cancel(c, t)
                return {"task_id": t["id"]}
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
            watch = None
            if t["goal_id"]:
                watch = c.execute(
                    "select * from proactive_event_log where id=%s", (t["event_log_id"],)
                ).fetchone()
            result = self.enqueue(
                c,
                owned(c, "research_plan", owner, r["plan_id"], for_update=True),
                r["plan_version"],
                r,
                watch=watch,
            )
            if watch:
                c.execute(
                    "update proactive_event_log set task_id=%s,status='dispatched',attempts=attempts+1 where id=%s",
                    (result["task_id"], watch["id"]),
                )
            return result
        if t["status"] not in ("pending", "running") or t["cancel_requested_at"]:
            raise MarketError(
                409, "TASK_ALREADY_FINISHED", "Use /reports/{id}/continue"
            )
        if set(data) != {"question"}:
            invalid()
        event(c, t, "supplement")
        return c.execute(
            "update research_run set supplements=supplements||%s,supplement_version=supplement_version+1 where id=%s returning supplement_version",
            (Jsonb(texts([data["question"]])), r["id"]),
        ).fetchone()

    def candidate(self, c, p):
        spec = p["spec"]
        if spec.get("_refresh"):
            return
        # Only compare immutable versions. Lock the task before reading its run again.
        rows = c.execute(
            """select r.task_id from research_run r join background_task t on t.id=r.task_id
             where t.goal_id is null and r.owner_id=%s and r.symbol=%s and (t.status in ('pending','running') or
             (t.status='succeeded' and t.finished_at >= %s))
             order by (t.status in ('pending','running')) desc,t.created_at desc""",
            (
                p["owner_id"],
                p["symbol"],
                now(c) - timedelta(seconds=self.policy(p["owner_id"]).freshness_seconds),
            ),
        ).fetchall()
        for row in rows:
            t = owned(
                c, "background_task", p["owner_id"], row["task_id"], for_update=True
            )
            r = self.run(c, t["id"], for_update=True)
            if (
                t["cancel_requested_at"]
                or r["supplements"]
                or r["parent_report_id"] != p["parent_report_id"]
            ):
                continue
            if any(
                spec.get(k) != r["spec"].get(k)
                for k in (
                    "objective",
                    "questions",
                    "focus_areas",
                    "depth",
                    "budget",
                    "as_of_mode",
                )
            ) or sorted(spec["scope"]) != sorted(r["spec"]["scope"]):
                continue
            if spec.get("as_of_mode") == "explicit":
                if p["as_of"] != r["as_of"]:
                    continue
            else:
                # A cached intraday bar is not a new closing observation until 15:00.
                # Unexpected future trading dates still invalidate reuse conservatively.
                cut = min(r["as_of"], p["as_of"])
                if c.execute(
                    """select 1 where exists(select from announcement_directory where symbol=%s and published_at>%s)
                  or exists(select from announcement_parent where symbol=%s and published_at>%s)
                  or exists(select from financial_metric_snapshot where symbol=%s and (updated_at>%s or published_at>%s))
                  or exists(select from market_bar_cache where symbol=%s and (trade_date+time '15:00') at time zone 'Asia/Shanghai'>%s
                  and (trade_date<>(now() at time zone 'Asia/Shanghai')::date or (now() at time zone 'Asia/Shanghai')::time>=time '15:00'))""",
                    (
                        p["symbol"],
                        cut,
                        p["symbol"],
                        cut,
                        p["symbol"],
                        cut,
                        cut,
                        p["symbol"],
                        cut,
                    ),
                ).fetchone():
                    continue
            if t["status"] in ("pending", "running"):
                if spec.get("_origin_conversation_id") and not t["conversation_id"]:
                    c.execute(
                        "update background_task set conversation_id=%s where id=%s",
                        (spec["_origin_conversation_id"], t["id"]),
                    )
            elif t["status"] == "succeeded" and r["published_report_id"]:
                # Confirming a distinct continuation explicitly requests its own branch.
                if p["parent_report_id"] and p["source_channel"] == "http":
                    continue
                report = owned(
                    c, "research_report", p["owner_id"], r["published_report_id"]
                )
                body = report["content"]
                if digest(body) != report["content_sha256"]:
                    continue
                covered = {
                    q["question"]
                    for q in body["questions"]
                    if q["status"] == "answered" and q["evidence_ids"]
                }
                requested = set(spec["questions"] + spec["focus_areas"])
                if not requested <= covered and not (
                    p["source_channel"] == "agent" and requested & covered
                ):
                    continue
            else:
                continue
            return {"task_id": t["id"]}

    def start(self, c, p, context=None, message=""):
        owner, v, spec = p["owner_id"], p["version"], p["spec"]
        key = f"~plan_start~:{p['id']}:{v}"
        prior = c.execute(
            "select response from research_receipt where owner_id=%s and key=%s",
            (owner, key),
        ).fetchone()
        if prior:
            return prior["response"]
        result = None
        if not context:
            result = c.execute(
                "select task_id from research_run where plan_id=%s and plan_version=%s and is_initial_start",
                (p["id"], v),
            ).fetchone() or self.candidate(c, p)
        if not result:
            policy = self.policy(owner)
            if context and (
                not policy.enabled
                or spec["depth"]
                not in {
                    "quick": {"quick"},
                    "deep": {"quick", "deep"},
                    "custom": {"quick", "deep", "custom"},
                }.get(policy.max_depth, set())
                or "public_web_search" in spec["scope"]
                or re.search(
                    "先别|不要|别跑|只给|只要方案|暂不|不启动|不执行|不委派|不调研|不研究|别启动|仅.*方案",
                    message,
                )
                or (
                    spec.get("_refresh")
                    and not re.search("重查|重新|刷新|更新|新公告|最新披露", message)
                )
            ):
                return {
                    "status": "needs_confirmation",
                    "plan_id": p["id"],
                    "version": v,
                    "symbol": p["symbol"],
                    "as_of": p["as_of"],
                    "effective_budget": spec["budget"],
                    "questions": spec["questions"],
                    "scope": spec["scope"],
                }
            limits(spec["depth"], spec["budget"])
            owned(c, "research_plan", owner, p["id"], for_update=True)
            c.execute(
                "insert into research_plan_version(plan_id,version,spec) values(%s,%s,%s)",
                (p["id"], v, Jsonb(spec)),
            )
            result = self.enqueue(c, p, v, context=context)
        c.execute(
            "insert into research_receipt(owner_id,key,fingerprint,response) values(%s,%s,%s,%s)",
            (owner, key, digest(key), Jsonb(jsonable_encoder(result))),
        )
        return result

    def incremental(self, c, g, e):
        p = g["task_payload_json"]
        detail = e["detail_json"]
        question = "本次公告披露" if detail["kind"] == "announcement" else "本次收盘行情"
        spec = specification({**p, "questions": list(dict.fromkeys([question, *p["questions"]]))})
        from .notifications import identity

        parent = owned(c, "research_report", g["owner_id"], g["latest_report_id"])
        prior = [identity(ref) for ref in parent["content"]["evidence_refs"]]
        spec.update(
            as_of_mode="explicit",
            _watch={
                "prior": prior,
                "event_id": str(e["id"]),
                "question": question,
                "detail": detail,
                "hypotheses": p["hypotheses"],
                "counter_conditions": p["counter_conditions"],
                "watch_items": p["watch_items"],
                "origin_report_id": p["origin_report_id"],
            },
        )
        channel = "scheduler" if e["event_type"] == "schedule" else "event"
        plan = c.execute(
            """insert into research_plan(owner_id,symbol,as_of,parent_report_id,spec,source_channel)
            values(%s,%s,%s,%s,%s,%s) returning *""",
            (g["owner_id"], p["symbol"], now(c), g["latest_report_id"], Jsonb(spec), channel),
        ).fetchone()
        c.execute(
            "insert into research_plan_version(plan_id,version,spec) values(%s,1,%s)",
            (plan["id"], Jsonb(spec)),
        )
        result = self.enqueue(c, plan, 1, watch=e)
        c.execute(
            """update proactive_event_log set task_id=%s,status='dispatched',attempts=attempts+1,updated_at=now()
            where id=%s""",
            (result["task_id"], e["id"]),
        )

    def enqueue(self, c, p, v, prior=None, context=None, watch=None):
        left = (
            balance(c, prior)["remaining"]
            if prior
            else {k.removeprefix("max_"): v for k, v in p["spec"]["budget"].items()}
        )
        instant = self.check_daily(c, p["owner_id"], left)
        run = c.execute("select copilot_uuidv7() id").fetchone()["id"]
        payload = validate({"plan_id": p["id"], "plan_version": v, "run_id": run})
        channel = p["source_channel"] if watch else "agent" if context else "http"
        t = self.tasks._insert(
            c,
            p["owner_id"],
            "stock_research",
            payload,
            watch["goal_id"] if watch else None,
            None,
            channel,
            digest([None, "stock_research", payload, channel]),
            context,
            p["spec"].get("_origin_conversation_id"),
            instant,
        )
        if watch:
            c.execute(
                "update background_task set goal_version=%s,event_log_id=%s where id=%s",
                (watch["goal_version"], watch["id"], t["id"]),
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

    def list(
        self,
        owner,
        kind,
        limit,
        page,
        symbol=None,
        status=None,
        from_date=None,
        to_date=None,
    ):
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
                t.progress, t.cancel_requested_at, t.created_at,t.source_channel""",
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
                    "select * from research_run_step where run_id=%s order by id",
                    (r["id"],),
                ).fetchall()
                count = c.execute(
                    "select count(distinct content->>'source_url') n from research_evidence_snapshot where run_id=%s",
                    (r["id"],),
                ).fetchone()["n"]
                questions = (
                    r["spec"]["questions"] + r["spec"]["focus_areas"] + r["supplements"]
                )
                remaining = [
                    q
                    for q in questions
                    if not any(
                        x["question"] == q and x["status"] == "succeeded" for x in steps
                    )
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

    def callback(self, c, t):
        from .chat_store import ChatEntry

        store = self.service.chat_store
        conv = t["conversation_id"]
        store._lock(c, conv)
        r = self.run(c, t["id"])
        card = self.task_card(
            {
                **t,
                "task_id": t["id"],
                "symbol": r["symbol"],
                "as_of": r["as_of"],
                "report_id": r["published_report_id"],
                "stop_reason": r["stop_reason"],
            }
        )
        card["summary"] = (t["result_summary_json"] or {}).get("summary", "")[
            : self.policy(t["owner_id"]).callback_max_chars
        ]
        entry = ChatEntry(
            "assistant_final",
            "研究任务已结束",
            {"kind": "research_callback", "card": {"research": jsonable_encoder(card)}},
        )
        store._insert(
            c,
            conv,
            "research_callback:" + str(t["id"]),
            store._latest_seq(c, conv) + 1,
            entry,
            now(c),
        )

    @staticmethod
    def task_card(row):
        return {
            k: row[k]
            for k in (
                "task_id",
                "symbol",
                "as_of",
                "report_id",
                "status",
                "stage",
                "stop_reason",
                "source_count",
                "cancel_requested_at",
            )
            if k in row
        }

    def tool(self, ctx, name, args):
        owner = ctx.owner_id
        if name == "read_research_report":
            data = self.report_page(owner, **args)
            with self.db.connect() as c:
                source = c.execute(
                    """select content from chat_entry where conversation_id=%s and turn_id=%s
                    and entry_type='user_message'""",
                    (ctx.conversation_id, ctx.turn_id),
                ).fetchone()
                if (
                    source
                    and re.search("它的|刚才|那份|这份", source["content"])
                    and args["report_id"] not in source["content"]
                ):
                    recent = self.service.chat_store.recent_research(
                        c, owner, ctx.conversation_id
                    )
                    choices = [x for x in recent if x["report_id"]]
                    if len(choices) > 1:
                        named = c.execute(
                            """select symbol from symbol_catalog where symbol=any(%s)
                            and (strpos(%s,name)>0 or strpos(%s,code)>0)""",
                            (
                                [x["symbol"] for x in choices],
                                source["content"],
                                source["content"],
                            ),
                        ).fetchall()
                        matches = [
                            x["report_id"]
                            for x in choices
                            if {"symbol": x["symbol"]} in named
                        ]
                        if matches != [uid(args["report_id"])]:
                            return {"status": "clarify"}
            return data
        if name == "get_research_status" and "task_id" in args:
            return self.task_card(self.read(owner, "tasks", args["task_id"]))
        if name in ("get_research_status", "list_research_reports"):
            tasks = name == "get_research_status"
            rows = self.list(owner, "tasks" if tasks else "reports", **args)["items"]
            return {
                "items": [
                    self.task_card(x)
                    if tasks
                    else {**x, "report_id": x["id"], "summary": x["summary"][:200]}
                    for x in rows
                ],
                "page": args["page"],
                "limit": args["limit"],
            }
        action = {
            "start_stock_research": "create",
            "continue_research": "continue",
            "cancel_research": "cancel",
        }[name]
        key = "~call~:" + digest([ctx.conversation_id, ctx.turn_id, ctx.tool_call_id])
        target = args.pop("parent_report_id", None) or args.pop("task_id", None)
        if action == "continue" and not args.get("questions"):
            invalid()
        if action != "cancel":
            args.setdefault("scope", list(TOOLS[:-1]))
        result = self.write(owner, action, target, args, key, context=ctx)
        if "task_id" in result:
            card = self.task_card(self.read(owner, "tasks", result["task_id"]))
            if card.get("report_id"):
                card["freshness"] = "local_only"
                report = self.report_page(owner, card["report_id"])
                card.update(
                    delivery_status=report["delivery_status"], summary=report["summary"]
                )
            return card
        return result

    def report_page(self, owner, report_id, section=None, page=1, page_size=5):
        import json

        with self.db.connect() as c:
            report = owned(c, "research_report", owner, report_id)
        body = report["content"]
        if digest(body) != report["content_sha256"]:
            missing()
        data = {k: report[k] for k in ("symbol", "task_id", "as_of", "delivery_status")}
        data.update(report_id=report_id, stop_reason=body["stop_reason"])
        if not section:
            return dict(
                data,
                summary=body["summary"][:400],
                sections=[
                    "summary",
                    "key_findings",
                    "questions",
                    "gaps",
                    "evidence_refs",
                    "hypothesis_updates",
                ],
            )
        values = [body["summary"]] if section == "summary" else body.get(section, [])
        start = (page - 1) * page_size
        items = values[start : start + page_size]
        refs = {x["evidence_id"]: x for x in body["evidence_refs"]}
        selected = {}
        findings = []
        bounded = []
        for item in items:
            if section == "key_findings":
                item = {k: item[k] for k in ("fact_id", "fact", "evidence_id")}
            ids = []
            if section in ("key_findings", "evidence_refs"):
                ids = [item["evidence_id"]]
            elif section in ("questions", "hypothesis_updates"):
                ids = item["evidence_ids"][:5]
                item = {**item, "evidence_ids": ids}
            elif section == "summary":
                ids = [x["evidence_id"] for x in body["key_findings"][:3]]
                item = item[:400]
            bounded.append(item)
            selected.update({k: refs[k] for k in ids if k in refs})
        for fact in bounded if section == "key_findings" else body["key_findings"]:
            if fact["evidence_id"] in selected and fact["fact_id"] == digest(
                [fact["evidence_id"], fact["fact"]]
            ):
                findings.append({k: fact[k] for k in ("fact", "evidence_id")})
        more = start + page_size < len(values)
        data.update(
            section=section,
            total_items=len(values),
            page=page,
            page_size=page_size,
            has_more=more,
            next_page=page + 1 if more else None,
            items=bounded,
            evidence_refs=list(selected.values()),
            verified_findings=findings,
        )
        if len(json.dumps(data, default=str, ensure_ascii=False).encode()) > 16000:
            if page_size == 1:
                return dict(
                    data,
                    items=[],
                    evidence_refs=[],
                    verified_findings=[],
                    truncated=True,
                )
            return self.report_page(owner, report_id, section, start + 1, 1)
        return data
