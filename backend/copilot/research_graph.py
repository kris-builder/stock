"""Isolated, resumable research. The queue is the frozen input + append-only deltas minus steps."""

from datetime import time
from decimal import Decimal
from typing import TypedDict

from fastapi.encoders import jsonable_encoder
from httpx import HTTPError
from langgraph.graph import END, START, StateGraph
from psycopg.types.json import Jsonb
from redis.exceptions import RedisError

from backend.copilot.models import MarketError

from .evidence import UNSAFE, session_window
from .goals import digest
from .research_budget import Exhausted, Lost
from .research_sources import (
    ANN,
    FINANCE,
    FOLLOW,
    MARKET,
    NEWS,
    SH,
    collect,
    needs_original,
    stamp,
    topic,
    visible,
)
from .sources import SourceFailure


class State(TypedDict, total=False):
    run: dict
    questions: list
    duplicate: bool
    exhausted: bool
    report: dict
    repeat: bool
    attempted: bool


def save(engine, t, r, key, phase, q, source, version, items, detail):
    with engine.db.connect() as c:
        engine.lock_run(c, t)
        step = c.execute(
            """insert into research_run_step(run_id,step_key,phase,question,source_scope,input_version,attempt_no,lease_epoch,status,detail)
   values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing returning id""",
            (
                r["id"],
                key,
                phase,
                q,
                source,
                version,
                t["retry_count"] + 1,
                t["lease_epoch"],
                "failed" if "error" in detail else "succeeded",
                Jsonb(detail),
            ),
        ).fetchone()
        if not step:
            return
        for item in items:
            ts = stamp(item["published_at"])
            precision = item.get("published_precision") or (
                "date_only" if ts.astimezone(SH).time() == time.min else "timestamp"
            )
            if not visible(ts, r["as_of"], precision):
                continue
            if item.get("symbol", r["symbol"]) != r["symbol"] or UNSAFE.search(
                item["title"] + item.get("excerpt", "")
            ):
                continue

            content = jsonable_encoder(
                dict(item, session_window=session_window(ts, r["as_of"]), symbol=r["symbol"])
            )
            c.execute(
                """insert into research_evidence_snapshot(owner_id,run_id,step_id,symbol,published_at,published_precision,report_period,content,content_sha256)
    values(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    r["owner_id"],
                    r["id"],
                    step["id"],
                    r["symbol"],
                    ts,
                    precision,
                    item.get("report_period"),
                    Jsonb(content),
                    digest(content),
                ),
            )
        engine.lock_run(c, t)


def expand(engine, t, state, phase):
    r = state["run"]
    if state["exhausted"]:
        return {}
    for q, version in state["questions"]:
        primary = topic(q)
        if phase == "counter_evidence" and (
            primary != ANN or needs_original(q) or "披露" in q or "公告" in q
        ):
            continue
        sources = [ANN, NEWS] if primary == ANN and not needs_original(q) and "披露" not in q else [primary]
        if primary == ANN and "公告" in q:
            sources = [ANN]
        if primary == ANN and "现金流" in q and needs_original(q):
            sources.append(FINANCE)
        charged = False
        for source in sources:
            if source not in r["spec"]["scope"]:
                continue
            key = digest(["retrieve", phase, digest(q), source, version])
            with engine.db.connect() as c:
                engine.lock_run(c, t)
                if c.execute(
                    "select 1 from research_run_step where run_id=%s and step_key=%s and status='succeeded'",
                    (r["id"], key),
                ).fetchone():
                    charged = True
                    continue
                c.execute(
                    "delete from research_run_step where run_id=%s and step_key=%s and status='failed'",
                    (r["id"], key),
                )
            try:
                # External fetches reserve their round and search together. Local reads
                # charge here because they need no provider call to get started.
                steps = int(not charged)
                local = source in (ANN, FINANCE)
                if local:
                    searches = int(source == ANN)
                    if steps or searches:
                        rid = engine.reserve(t, steps=steps, searches=searches)
                        engine.settle(rid, "settled")
                    steps = 0
                charged = True
                items = collect(engine, t, r, source, q, phase, steps=steps)
                detail = {"count": len(items)}
            except Exhausted:
                return {"exhausted": True}
            except (Lost, PermissionError):
                raise
            except (
                HTTPError,
                RedisError,
                MarketError,
                SourceFailure,
                TimeoutError,
                ValueError,
                ConnectionError,
            ) as exc:
                items, detail = (
                    [],
                    {
                        "error": str(exc)
                        if str(exc)
                        in ("public_web_search_unconfigured", "dynamic_shell", "snippet_only", "fetch_failed")
                        else type(exc).__name__
                    },
                )
            save(engine, t, r, key, phase, q, source, version, items, detail)
    return {}


def evidence(c, r):
    return c.execute(
        """select e.*,s.question,s.phase,s.source_scope from research_evidence_snapshot e
 join research_run_step s on s.id=e.step_id where e.run_id=%s order by e.id""",
        (r["id"],),
    ).fetchall()


def assemble(state, rows, errors):
    r = state["run"]
    gaps = []
    verdicts = []
    findings = []
    refs = {}
    core = r["spec"]["questions"]
    supported = False
    for q, _ in state["questions"]:
        matches = [
            x for x in rows if x["question"] == q and not (needs_original(q) and x["source_scope"] == FINANCE)
        ]
        crosscheck = "unavailable"
        for x in matches:
            cell = x["content"].get("cell")
            if not cell:
                continue
            for other in rows:
                m = other["content"].get("metric", {})
                if (
                    other["question"] != q
                    or m.get("report_period") != str(cell["period"]) + "-12-31"
                    or not m.get("operating_cashflow")
                ):
                    continue
                scale = {"元": 1, "千元": 1000, "万元": 10000, "亿元": 100000000}[cell["unit"]]
                from .evidence import decimal_match

                crosscheck = (
                    "consistent"
                    if decimal_match(
                        Decimal(m["operating_cashflow"]) / scale,
                        cell["current"].replace(",", ""),
                        cell["unit"],
                        cell["unit"],
                    )
                    else "conflicted"
                )
                if crosscheck == "conflicted":
                    matches = matches + [other]
        ids = [str(x["id"]) for x in matches]
        if crosscheck == "conflicted":
            status = "conflicted"
        elif not ids:
            status = "unanswered"
        elif any(x["content"].get("gap") for x in matches):
            status = "partially_answered"
            gaps.extend(x["content"]["gap"] for x in matches if x["content"].get("gap"))
        elif (
            any(x["content"].get("cell") for x in matches)
            or topic(q) in (FINANCE, MARKET)
            or all(x["content"].get("directory") for x in matches)
        ):
            status = "answered"
        else:
            snippets = [x["content"].get("excerpt", "") for x in matches]
            status = (
                "conflicted"
                if any("增长" in s or "上升" in s for s in snippets)
                and any("下降" in s or "下滑" in s for s in snippets)
                else "partially_answered"
            )
        verdicts.append(
            {
                "crosscheck": crosscheck,
                "required": topic(q),
                "authorized": topic(q) in r["spec"]["scope"],
                "obtained": bool(ids),
                "question": q,
                "status": status,
                "evidence_ids": ids,
            }
        )
        if status != "answered":
            gaps.append(q)
        if q in core and ids:
            supported = True
        for x in matches:
            item = x["content"]
            eid = str(x["id"])
            refs[eid] = {
                **{
                    k: item[k]
                    for k in (
                        "document_id",
                        "content_version",
                        "metric_basis",
                        "content_sha256",
                        "page_number",
                        "paragraph_index",
                        "cell",
                        "retrieved_at",
                        "source_category",
                        "session_window",
                    )
                    if k in item
                },
                "evidence_id": eid,
                "title": item["title"],
                "source_url": item["source_url"],
                "published_at": x["published_at"].isoformat(),
                "published_precision": x["published_precision"],
                "report_period": item.get("report_period") or item.get("metric", {}).get("report_period"),
            }
            if "metric" in item:
                m = item["metric"]
                from .evidence import render_metrics

                fact = render_metrics(r["symbol"], m, refs[eid], r["as_of"])
                if not fact:
                    raise PermissionError("invalid metric")
                if m["divergent"]:
                    fact += "，同期归母净利润增加、经营现金流减少"
            elif "cell" in item:
                cell = item["cell"]
                fact = f"{cell['table']} 第{cell['page_number']}页 {cell['row']} {cell['columns'][0]} {cell['current']}{cell['unit']}，{cell['columns'][1]} {cell['prior']}{cell['unit']}"
            elif "bars" in item:
                fact = f"{item['bars'][-1]['trade_date']} 收盘 {item['bars'][-1]['close']}，区间 {item['low']} 至 {item['high']}"
            else:
                fact = ("已披露 " if item.get("directory") else "材料摘录 ") + item["title"]
            if not any(v["fact"] == fact for v in findings):
                findings.append(
                    {
                        "fact_id": digest([eid, fact]),
                        "fact": fact,
                        "evidence_id": eid,
                        "inputs": item.get("metric", {}).get("inputs", []),
                        "excerpt": item.get("excerpt", "")[:400],
                    }
                )
    if not supported:
        return {}
    unavailable = list(
        dict.fromkeys(
            [topic(q) for q, _ in state["questions"] if topic(q) not in r["spec"]["scope"]] + errors
        )
    )
    conflict = any(x["status"] == "conflicted" for x in verdicts)
    reason = (
        "budget_exhausted"
        if state["exhausted"]
        else "conflicted"
        if conflict
        else "duplicate_question"
        if state["duplicate"]
        else "source_gap"
        if gaps or errors
        else "sufficient_evidence"
    )
    from .notifications import changes

    updates, fresh = changes(r["spec"].get("_watch"), rows, list(refs.values()), conflict)
    return {
        "hypothesis_updates": updates,
        "new_evidence": fresh,
        "summary": "；".join(x["fact"] for x in findings[:3]),
        "facts": findings,
        "interpretations": [],
        "hypotheses": [],
        "key_findings": findings,
        "questions": verdicts,
        "unavailable_sources": unavailable,
        "gaps": gaps + errors + (["budget_exhausted"] if state["exhausted"] else []),
        "open_questions": gaps,
        "evidence_refs": list(refs.values()),
        "stop_reason": reason,
        "delivery_status": "partial" if gaps or errors or state["exhausted"] else "complete",
    }


def publish(c, r, body):
    valid = {
        str(x["id"]): x
        for x in evidence(c, r)
        if x["owner_id"] == r["owner_id"]
        and x["symbol"] == r["symbol"]
        and visible(x["published_at"], r["as_of"], x["published_precision"])
    }
    citations = {x["evidence_id"] for x in body["evidence_refs"]}
    linked = {x["evidence_id"] for x in body["key_findings"]} | {
        eid for x in body["questions"] for eid in x["evidence_ids"]
    }
    linked.update(eid for update in body.get("hypothesis_updates", []) for eid in update["evidence_ids"])
    if not citations or not linked <= citations <= valid.keys():
        raise PermissionError("invalid citation")
    for ref in body["evidence_refs"]:
        snapshot = valid[ref["evidence_id"]]
        if (
            any(ref[k] != snapshot["content"][k] for k in ("title", "source_url"))
            or stamp(ref["published_at"]) != snapshot["published_at"]
        ):
            raise PermissionError("citation mismatch")
    # Rebuild all visible claims from immutable rows under the publication lock.
    questions = list(dict.fromkeys(r["spec"]["questions"] + r["spec"]["focus_areas"] + r["supplements"]))
    if any(x["question"] == FOLLOW for x in body["questions"]) and FOLLOW not in questions:
        questions.append(FOLLOW)
    canonical = assemble(
        {"run": r, "questions": [(q, 0) for q in questions], "duplicate": False, "exhausted": False},
        list(valid.values()),
        [],
    )
    if r["spec"].get("_watch") and not canonical.get("new_evidence"):
        raise PermissionError("missing event evidence")
    if not canonical or any(
        body.get(k) != canonical[k]
        for k in (
            "facts",
            "key_findings",
            "summary",
            "questions",
            "evidence_refs",
            "interpretations",
            "hypotheses",
            "hypothesis_updates",
            "new_evidence",
        )
    ):
        raise PermissionError("claim mismatch")
    rid = c.execute(
        """insert into research_report(owner_id,task_id,run_id,symbol,as_of,parent_report_id,delivery_status,content,content_sha256)
 values(%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
        (
            r["owner_id"],
            r["task_id"],
            r["id"],
            r["symbol"],
            r["as_of"],
            r["parent_report_id"],
            body["delivery_status"],
            Jsonb(body),
            digest(body),
        ),
    ).fetchone()["id"]
    for section in (
        "summary",
        "key_findings",
        "questions",
        "gaps",
        "evidence_refs",
        *(["hypothesis_updates"] if body["hypothesis_updates"] else []),
    ):
        value = body[section]
        c.execute(
            "insert into research_report_section(report_id,section,content,content_sha256) values(%s,%s,%s,%s)",
            (rid, section, Jsonb(value), digest(value)),
        )
    c.execute(
        "update research_run set published_report_id=%s,stop_reason=%s where id=%s",
        (rid, body["stop_reason"], r["id"]),
    )
    if r["spec"].get("_watch"):
        from .notifications import complete

        complete(c, r, rid, body)
    return {"report_id": str(rid)}, {
        "task_id": str(r["task_id"]),
        "report_id": str(rid),
        "as_of": r["as_of"].isoformat(),
        "summary": body["summary"],
        "key_findings": body["key_findings"][:3],
        "uncertainties": body["gaps"],
        "evidence_refs": [
            x
            for x in body["evidence_refs"]
            if x["evidence_id"] in {v["evidence_id"] for v in body["key_findings"][:3]}
        ],
    }


def execute_graph(engine, t):
    def plan(state):
        with engine.db.connect() as c:
            r = engine.lock_run(c, t)
        if r["owner_id"] != t["owner_id"]:
            raise PermissionError()
        spec = r["spec"]
        raw = [(q, 0) for q in spec["questions"] + spec["focus_areas"]] + [
            (q, i + 1) for i, q in enumerate(r["supplements"])
        ]
        unique = {}
        for q, v in raw:
            unique.setdefault(q, v)
        return {
            "run": r,
            "questions": list(unique.items()),
            "duplicate": len(raw) != len(unique),
            "exhausted": False,
        }

    def gather(state):
        # Catch in-flight questions at a safe boundary before spending counter-evidence rounds.
        result = expand(engine, t, state, "gather")
        latest = plan(state)
        if latest["run"]["supplement_version"] == state["run"]["supplement_version"]:
            return result
        latest.update(result)
        latest.update(expand(engine, t, latest, "gather"))
        return latest

    def follow(state):
        with engine.db.connect() as c:
            rows = evidence(c, state["run"])
        if any(x["content"].get("metric", {}).get("divergent") for x in rows) and FOLLOW not in dict(
            state["questions"]
        ):
            extra = [(FOLLOW, 0)]
            return dict(
                questions=state["questions"] + extra,
                **expand(engine, t, {**state, "questions": extra}, "gather"),
            )
        return {}

    def verify(state):
        with engine.db.connect() as c:
            r = state["run"]
            rows = evidence(c, r)
            errors = [
                x["detail"].get("error", x["source_scope"])
                for x in c.execute(
                    "select source_scope,detail from research_run_step where run_id=%s and status='failed'",
                    (r["id"],),
                )
            ]
            attempted = bool(
                c.execute("select 1 from research_run_step where run_id=%s limit 1", (r["id"],)).fetchone()
            )
        return {"report": assemble(state, rows, errors), "attempted": attempted}

    def finish(state):
        token = dict(t, handled_supplement_version=state["run"]["supplement_version"])

        def write(c, r):
            return publish(c, r, state["report"])

        if state["report"]:
            result = engine.tasks.advance_with_publish(token, write)
        else:
            result = engine.tasks.advance(
                token,
                error="budget_exhausted"
                if state["exhausted"] and not state["attempted"]
                else "zero_evidence",
                retryable=False,
                publish_fn=write,
            )
        return {"repeat": result == "supplement"}

    graph = StateGraph(State)
    last = START
    for i, (name, fn) in enumerate(
        [
            ("plan", plan),
            ("gather", gather),
            ("follow", follow),
            ("counter_evidence", lambda state: expand(engine, t, state, "counter_evidence")),
            ("verify", verify),
            ("archive", finish),
        ]
    ):

        def node(state, fn=fn, name=name, i=i):
            if not engine.tasks.advance(t, name, 10 + i * 15):
                raise Lost()
            return fn(state)

        graph.add_node(name, node)
        graph.add_edge(last, name)
        last = name
    graph.add_edge(last, END)
    workflow = graph.compile()
    try:
        while workflow.invoke({"repeat": False})["repeat"]:
            pass
    except Lost:
        engine.tasks.advance(t)
    except PermissionError:
        engine.tasks.advance(t, error="unauthorized", retryable=False)
