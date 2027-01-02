import json
import logging
from datetime import datetime

import httpx
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from backend.copilot.models import MarketError

from .deadline import remaining, timeout_for
from .llm_provider import OpenAICompatibleProvider
from .research_budget import Budget, balance, hydrate_task, limits, research_owner_lock
from .research_graph import _compile, execute_graph
from .research_sources import SH, TOOLS
from .tasks import STAGE_TEXT, cfg, digest, missing, now, uid

log = logging.getLogger(__name__)

COMPARE_PROMPT = (
    "你是严谨客观的投研对比分析员。严格依据输入的两版研报（previous 与 current）JSON，"
    "输出一份简洁中文版本差异对比 JSON。严禁编造输入中未出现的数字或来源，严禁荐股或目标价。"
    '返回 {"comparison_summary":"2-4句核心差异总结",'
    '"conclusion_changes":["核心判断变化1"],'
    '"metric_changes":["关键数字/证据变化1"]}。'
)


class _CompareResult(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    comparison_summary: str = Field(min_length=1)
    conclusion_changes: list[str] = []
    metric_changes: list[str] = []


def invalid(code="INVALID_PLAN", status=400):
    raise MarketError(status, code, code)


def validate(p):
    if not isinstance(p, dict) or not p.get("symbol") or p.get("depth") not in ("quick", "deep", "custom"):
        invalid()
    return {
        "symbol": str(p["symbol"]),
        "depth": p["depth"],
        "objective": str(p.get("objective") or "全面研究"),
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
    }


def owned(c, table, owner, id, *, for_update: bool = False):
    lock = " FOR UPDATE" if for_update else ""
    return (
        c.execute(
            f"select * from {table} where owner_id=%s and id=%s{lock}", (owner, uid(id))
        ).fetchone()
        or missing()
    )


def _deterministic_compare(previous: dict, current: dict, new_sources: list[dict]) -> dict:
    prev_body = previous.get("report_json") or {}
    curr_body = current.get("report_json") or {}
    prev_summary = (previous.get("summary") or prev_body.get("summary") or "").strip()
    curr_summary = (current.get("summary") or curr_body.get("summary") or "").strip()

    conclusion_changes: list[str] = []
    if prev_summary != curr_summary:
        conclusion_changes.append(f"核心摘要更新：{curr_summary[:180]}")
    else:
        conclusion_changes.append("核心结论与上一版本保持一致。")

    prev_stop = prev_body.get("stop_reason")
    curr_stop = curr_body.get("stop_reason")
    if prev_stop and curr_stop and prev_stop != curr_stop:
        conclusion_changes.append(f"研究完成状态由 {prev_stop} 变为 {curr_stop}。")

    prev_facts = {f.get("fact", "") for f in (prev_body.get("key_findings") or []) if f.get("fact")}
    curr_facts = [f.get("fact", "") for f in (curr_body.get("key_findings") or []) if f.get("fact")]
    added_facts = [fact for fact in curr_facts if fact not in prev_facts]
    metric_changes = [f"新增证据要点：{fact[:160]}" for fact in added_facts[:4]]

    prev_gaps = set(prev_body.get("gaps") or [])
    curr_gaps = set(curr_body.get("gaps") or [])
    resolved_gaps = sorted(prev_gaps - curr_gaps)
    new_gaps = sorted(curr_gaps - prev_gaps)
    if resolved_gaps:
        metric_changes.append("已补齐缺口：" + "、".join(resolved_gaps[:3]))
    if new_gaps:
        metric_changes.append("新增待核实项：" + "、".join(new_gaps[:3]))

    parts = [
        f"对比 {previous['as_of'].astimezone(SH).date().isoformat()} 与 {current['as_of'].astimezone(SH).date().isoformat()} 两版研报：",
    ]
    if added_facts:
        parts.append(f"新增 {len(added_facts)} 条关键证据要点，重点包括：{added_facts[0][:100]}。")
    else:
        parts.append("核心证据要点较上一版本无显著新增。")
    if new_sources:
        parts.append(f"新增 {len(new_sources)} 份参考来源（如《{new_sources[0]['title'][:40]}》）。")
    return {
        "comparison_summary": "".join(parts),
        "conclusion_changes": conclusion_changes,
        "metric_changes": metric_changes,
    }


class Research(Budget):
    def __init__(self, service):
        super().__init__(service)
        self.service = service
        self.graph = _compile(getattr(service, "checkpointer", None))
        self.tasks.validators["stock_research"] = validate
        self.tasks.handlers["stock_research"] = self.execute

    def execute(self, t):
        try:
            with self.db.connect() as c:
                r = self.run(c, t["id"])
                if r and r.get("published_report_id"):
                    return
                if not r or not r.get("symbol") or not (r.get("spec") or {}).get("scope"):
                    invalid()
        except (MarketError, TypeError, ValueError):
            self.tasks.advance(t, error="invalid_plan", retryable=False)
            return
        execute_graph(self, t, graph=self.graph)

    def attachment(self, owner, report_id, document_id):
        from .disclosures import read_pdf

        with self.db.connect() as c:
            report = owned(c, "research_report", owner, report_id)
            refs = report.get("evidence_refs_json") or (report.get("report_json") or {}).get("evidence_refs") or []
            if not any(
                ref.get("document_id") == document_id and (ref.get("cell") or ref.get("page_number"))
                for ref in refs
            ):
                missing()
            doc = c.execute(
                """select file_path,content_sha256 from announcement_document
                where id=%s and parse_status='parsed'""",
                (uid(document_id),),
            ).fetchone()
        return read_pdf(doc) or missing()

    def _resolve_start_input(self, owner, data, *, parent_id=None):
        data = dict(data or {})
        editable = {"questions", "scope", "budget", "objective", "focus_areas"}
        allowed = editable | {"symbol", "depth", "parent_report_id", "as_of", "force_refresh"}
        if data.keys() - allowed:
            invalid()
        refresh = data.get("force_refresh", False)
        if type(refresh) is not bool:
            invalid()

        parent = parent_id if parent_id is not None else data.get("parent_report_id")
        origin_report_id = None
        if parent is not None:
            with self.db.connect() as c:
                base = owned(c, "research_report", owner, parent)
                if digest(base["report_json"]) != base["content_sha256"]:
                    missing()
            if data.get("symbol", base["symbol"]) != base["symbol"]:
                invalid()
            origin_report_id = base["origin_report_id"] or base["id"]
            data = {
                "as_of": base["as_of"].isoformat(),
                **data,
                "symbol": base["symbol"],
                "parent_report_id": str(base["id"]),
            }

        q = texts([data.get("symbol")])[0]
        items = self.service.catalog.search(q, 30)["items"]
        if len(items) > 1:
            raise MarketError(
                409, "AMBIGUOUS_SYMBOL", "Select a security", {"candidates": items}
            )
        if not items or items[0]["asset_type"] != "stock":
            invalid("INVALID_SYMBOL")
        data["symbol"] = items[0]["symbol"]
        if origin_report_id is not None:
            data["_origin_report_id"] = origin_report_id
        return data

    def _idem_replay(self, c, owner, key, fingerprint):
        cache_key = f"idem:research:{owner}:{key}"
        row = c.execute(
            """SELECT value_json FROM kv_cache
            WHERE key=%s AND (expires_at IS NULL OR expires_at > clock_timestamp())""",
            (cache_key,),
        ).fetchone()
        if row is None:
            return None
        saved = row["value_json"] or {}
        if saved.get("fingerprint") != fingerprint:
            invalid("IDEMPOTENCY_CONFLICT", 409)
        return saved.get("response")

    def _idem_store(self, c, owner, key, fingerprint, response):
        cache_key = f"idem:research:{owner}:{key}"
        c.execute(
            """INSERT INTO kv_cache (key, value_json, expires_at, updated_at)
            VALUES (%s, %s, clock_timestamp() + interval '24 hours', clock_timestamp())
            ON CONFLICT (key) DO UPDATE
            SET value_json = EXCLUDED.value_json,
                expires_at = EXCLUDED.expires_at,
                updated_at = EXCLUDED.updated_at""",
            (cache_key, Jsonb({"fingerprint": fingerprint, "response": jsonable_encoder(response)})),
        )

    def start(self, owner, data, *, key=None, context=None, notification_id=None, parent_id=None):
        """One-click research start: validate -> reuse in-flight if eligible -> insert background_task."""
        action = "continue" if parent_id is not None else "start"
        return self.write(
            owner, action, parent_id, data or {}, key, context=context, notification_id=notification_id
        )

    def start_in_tx(
        self,
        c,
        owner,
        resolved_data,
        *,
        context=None,
        notification_id=None,
    ):
        """Insert or reuse a research task inside an existing transaction (caller holds research_owner_lock)."""
        data = dict(resolved_data)
        origin_report_id = data.pop("_origin_report_id", None)
        refresh = data.get("force_refresh", False)
        if type(refresh) is not bool:
            invalid()
        try:
            cut = datetime.fromisoformat(data["as_of"]) if "as_of" in data else now(c)
        except (ValueError, TypeError):
            invalid()
        if not cut.tzinfo or cut > now(c):
            invalid()
        spec = specification(data)
        spec["as_of_mode"] = "explicit" if "as_of" in data else "default"
        if refresh:
            spec["_refresh"] = True
        if context:
            spec["_origin_conversation_id"] = context.conversation_id

        parent_report_id = uid(data["parent_report_id"]) if data.get("parent_report_id") else None
        request = {
            "owner_id": owner,
            "symbol": data["symbol"],
            "spec": spec,
            "parent_report_id": parent_report_id,
        }
        if matched := self.candidate(c, request):
            return matched

        policy = self.policy(owner)
        if context and not policy.enabled:
            return {
                "status": "needs_confirmation",
                "symbol": data["symbol"],
                "as_of": cut.astimezone(SH),
                "depth": spec["depth"],
                "effective_budget": spec["budget"],
                "questions": spec["questions"],
                "scope": spec["scope"],
            }
        if context and spec["depth"] not in {
            "quick": {"quick"},
            "deep": {"quick", "deep"},
            "custom": {"quick", "deep", "custom"},
        }.get(policy.max_depth, set()):
            invalid("DEPTH_NOT_ALLOWED", 409)

        spec = {**spec, "budget": limits(spec["depth"], {}, spec["budget"])}
        return self.enqueue(
            c,
            owner,
            data["symbol"],
            cut.astimezone(SH),
            spec,
            parent_report_id=parent_report_id,
            origin_report_id=origin_report_id,
            context=context,
            notification_id=notification_id,
        )

    def write(self, owner, action, id, data, key=None, *, context=None, notification_id=None):
        from .runs import check_context

        if key and key.startswith("~") and not context:
            invalid("INVALID_REQUEST")
        if context and (context.owner_id != owner or not context.tool_call_id):
            missing()

        data = dict(data or {})
        fingerprint = digest([action, id, data])

        if key:
            with self.db.connect() as c:
                if result := self._idem_replay(c, owner, key, fingerprint):
                    if context:
                        check_context(c, context)
                    return result

        resolved = None
        if action in ("start", "create", "continue"):
            parent = id if action == "continue" else data.get("parent_report_id")
            resolved = self._resolve_start_input(owner, data, parent_id=parent)

        with self.db.connect() as c:
            research_owner_lock(c, owner)
            if context:
                if not c.execute(
                    """SELECT 1 FROM chat_entry
                    WHERE conversation_id=%s AND turn_id=%s AND entry_type='user_message'
                    LIMIT 1""",
                    (context.conversation_id, context.turn_id),
                ).fetchone():
                    missing()
                check_context(c, context)
            if key and (result := self._idem_replay(c, owner, key, fingerprint)):
                return result
            result = self.change(
                c,
                owner,
                action,
                id,
                resolved if resolved is not None else data,
                context,
                notification_id=notification_id,
            )
            if context:
                check_context(c, context)
            if key:
                self._idem_store(c, owner, key, fingerprint, result)
        if isinstance(result, dict) and result.get("task_id") and not result.get("reused"):
            self.tasks.wake()
        return result

    def change(self, c, owner, action, id, data, context=None, *, notification_id=None):
        if action in ("start", "create", "continue"):
            return self.start_in_tx(
                c, owner, data, context=context, notification_id=notification_id
            )
        t = owned(c, "background_task", owner, id, for_update=True)
        if t["task_type"] != "stock_research":
            missing()
        r = hydrate_task(t)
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
                """SELECT id AS task_id, status, symbol, depth, as_of
                FROM background_task WHERE retry_of_task_id=%s""",
                (t["id"],),
            ).fetchone():
                return {**prior, "reused": True}
            left = balance(c, r)["remaining"]
            if min(left.values()) <= 0:
                invalid("BUDGET_EXHAUSTED", 409)
            return self.enqueue(
                c,
                owner,
                r["symbol"],
                r["as_of"],
                r["spec"],
                parent_report_id=r.get("parent_report_id"),
                origin_report_id=r.get("origin_report_id"),
                prior=r,
                notification_id=r.get("notification_id"),
            )
        if action == "supplement":
            if t["status"] not in ("pending", "running") or t["cancel_requested_at"]:
                raise MarketError(
                    409, "TASK_ALREADY_FINISHED", "Use /reports/{id}/continue"
                )
            if set(data) != {"question"}:
                invalid()
            return c.execute(
                """UPDATE background_task
                SET supplements_json = supplements_json || %s,
                    supplement_version = supplement_version + 1,
                    updated_at = clock_timestamp()
                WHERE id = %s
                RETURNING supplement_version""",
                (Jsonb(texts([data["question"]])), t["id"]),
            ).fetchone()
        invalid("INVALID_REQUEST")

    def candidate(self, c, p):
        if p["spec"].get("_refresh") or p.get("parent_report_id"):
            return None
        task = c.execute(
            """SELECT id, status, stage, progress, progress_text, symbol, depth, as_of,
                      published_report_id, conversation_id
            FROM background_task
            WHERE owner_id=%s
              AND symbol=%s
              AND task_type='stock_research'
              AND status IN ('pending','running')
              AND cancel_requested_at IS NULL
              AND (%s <> 'deep' OR depth = 'deep')
            ORDER BY created_at DESC
            LIMIT 1
            FOR UPDATE""",
            (p["owner_id"], p["symbol"], p["spec"].get("depth", "quick")),
        ).fetchone()
        if task:
            conversation = p["spec"].get("_origin_conversation_id")
            if conversation and not task["conversation_id"]:
                c.execute(
                    "UPDATE background_task SET conversation_id=%s WHERE id=%s",
                    (conversation, task["id"]),
                )
            return {
                "task_id": task["id"],
                "status": task["status"],
                "symbol": task["symbol"],
                "depth": task["depth"],
                "as_of": task["as_of"],
                "reused": True,
            }
        return None

    def enqueue(
        self,
        c,
        owner,
        symbol,
        as_of,
        spec,
        *,
        parent_report_id=None,
        origin_report_id=None,
        prior=None,
        context=None,
        notification_id=None,
    ):
        instant = self.check_daily(c, owner)
        tid = c.execute("SELECT copilot_uuidv7() AS id").fetchone()["id"]
        channel = "agent" if context else "http"
        trigger = {"scheduler": "scheduled", "event": "event"}.get(channel, "once")
        payload = validate(
            {"symbol": symbol, "depth": spec["depth"], "objective": spec["objective"]}
        )
        old = prior or {}
        budget_id = old.get("budget_id") or tid
        conversation_id = (
            context.conversation_id
            if context
            else spec.get("_origin_conversation_id") or old.get("conversation_id")
        )
        row = c.execute(
            """INSERT INTO background_task(
                id, owner_id, source_channel, trigger_type, conversation_id, turn_id,
                task_type, idempotency_key, request_hash, payload_json, payload_summary,
                max_retries, symbol, depth, as_of, spec_json,
                steps_json, evidence_json, supplements_json, supplement_version,
                parent_report_id, origin_report_id, retry_of_task_id, budget_id,
                total_deadline_at, progress_text, notification_id, created_at
            )
            VALUES(
                %s,%s,%s,%s,%s,%s,
                'stock_research',NULL,%s,%s,%s,
                %s,%s,%s,%s,%s,
                '[]'::jsonb,'[]'::jsonb,%s,%s,
                %s,%s,%s,%s,
                %s,%s,%s,%s
            )
            RETURNING id AS task_id, status, symbol, depth, as_of""",
            (
                tid,
                owner,
                channel,
                trigger,
                conversation_id,
                context.turn_id if context else None,
                digest([None, "stock_research", payload, channel]),
                Jsonb(payload),
                json.dumps(payload, ensure_ascii=False, default=str),
                cfg("DEFAULT_MAX_RETRIES", 3),
                symbol,
                spec["depth"],
                as_of,
                Jsonb(spec),
                Jsonb(old.get("supplements", [])),
                old.get("supplement_version", 0),
                parent_report_id,
                origin_report_id,
                old.get("id"),
                budget_id,
                old.get("total_deadline_at"),
                STAGE_TEXT["queued"],
                notification_id,
                instant,
            ),
        ).fetchone()
        if notification_id is not None:
            c.execute(
                """UPDATE proactive_notification
                SET payload_json = jsonb_set(COALESCE(payload_json, '{}'::jsonb), '{task_id}', to_jsonb(%s::text), true)
                WHERE id = %s""",
                (str(tid), notification_id),
            )
        return {**row, "reused": False}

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
        if kind == "tasks":
            table = "background_task"
            fields = """id, id AS task_id, owner_id, symbol, depth, as_of,
                parent_report_id, origin_report_id, retry_of_task_id, budget_id,
                total_deadline_at, supplement_version, supplements_json AS supplements,
                stop_reason, published_report_id, published_report_id AS report_id,
                status, stage, progress, progress_text, error_code, error_message,
                cancel_requested_at, created_at, source_channel"""
            extra_where = " AND task_type = 'stock_research'"
        elif kind == "reports":
            table = "research_report"
            fields = """id, task_id, symbol, as_of, parent_report_id, origin_report_id,
                branch_id, status, delivery_status, summary, created_at"""
            extra_where = ""
        else:
            invalid("INVALID_REQUEST")

        args = [owner]
        sql = f"SELECT {fields} FROM {table} WHERE owner_id=%s{extra_where}"
        for field, value in (
            ("symbol=", symbol),
            ("status=", status),
            ("(created_at at time zone 'Asia/Shanghai')::date>=", from_date),
            ("(created_at at time zone 'Asia/Shanghai')::date<=", to_date),
        ):
            if value is not None:
                sql += " AND " + field + "%s"
                args.append(value)
        with self.db.connect() as c:
            rows = c.execute(
                sql + " ORDER BY created_at DESC, id LIMIT %s OFFSET %s",
                (*args, limit, (page - 1) * limit),
            ).fetchall()
            return {"items": rows}

    def read(self, owner, kind, id, section=None, page=1, page_size=20):
        with self.db.connect() as c:
            if kind == "tasks":
                t = owned(c, "background_task", owner, id, for_update=False)
                if t["task_type"] != "stock_research":
                    missing()
                r = hydrate_task(t)
                steps = list(r.get("steps_json") or [])
                evidences = list(r.get("evidence_json") or [])
                count = len(
                    {
                        (e.get("content") or {}).get("source_url")
                        for e in evidences
                        if (e.get("content") or {}).get("source_url")
                    }
                )
                questions = (
                    r["spec"].get("questions", [])
                    + r["spec"].get("focus_areas", [])
                    + r["supplements"]
                )
                remaining_qs = [
                    q
                    for q in questions
                    if not any(
                        x.get("question") == q and x.get("status") == "succeeded" for x in steps
                    )
                ]
                if r["published_report_id"]:
                    row = c.execute(
                        "SELECT report_json->'open_questions' AS questions FROM research_report WHERE id=%s AND owner_id=%s",
                        (r["published_report_id"], owner),
                    ).fetchone()
                    if row and row["questions"] is not None:
                        remaining_qs = row["questions"]
                return {
                    **t,
                    "task_id": r["id"],
                    "symbol": r["symbol"],
                    "depth": r["depth"],
                    "as_of": r["as_of"],
                    **balance(c, r),
                    "report_id": r["published_report_id"],
                    "stop_reason": r["stop_reason"],
                    "steps": steps,
                    "source_count": count,
                    "remaining_questions": remaining_qs,
                    "supplement_version": r["supplement_version"],
                    "supplements": r["supplements"],
                    "effective_budget": r["spec"].get("budget"),
                    "total_deadline_at": r["total_deadline_at"],
                }
            if kind != "reports":
                invalid("INVALID_REQUEST")
            report = owned(c, "research_report", owner, id, for_update=False)
            body = report.get("report_json") or {}
            section_names = ("summary", "key_findings", "questions", "gaps", "evidence_refs")
            all_sections = [
                {
                    "report_id": report["id"],
                    "section": name,
                    "content": body.get(name),
                    "content_sha256": digest(body.get(name)),
                }
                for name in section_names
                if name in body
            ]
            if section is not None:
                filtered = [s for s in all_sections if s["section"] == section]
                start = (page - 1) * page_size
                return {
                    **{k: v for k, v in report.items() if k != "report_json"},
                    "sections": filtered[start : start + page_size],
                }
            start = (page - 1) * page_size
            return {
                **{k: v for k, v in report.items() if k != "report_json"},
                **body,
                "markdown_report": report.get("markdown_report") or body.get("markdown_report", ""),
                "evidence_refs": report.get("evidence_refs_json") or body.get("evidence_refs", []),
                "sections": all_sections[start : start + page_size],
            }

    def compare_with_previous(self, owner, report_id):
        """Compare a published report with its parent or most recent earlier report for the same symbol."""
        with self.db.connect() as c:
            current = owned(c, "research_report", owner, report_id, for_update=False)
            previous = None
            if current.get("parent_report_id"):
                previous = c.execute(
                    "SELECT * FROM research_report WHERE owner_id=%s AND id=%s",
                    (owner, current["parent_report_id"]),
                ).fetchone()
            if previous is None:
                previous = c.execute(
                    """SELECT * FROM research_report
                    WHERE owner_id=%s
                      AND symbol=%s
                      AND id<>%s
                      AND (created_at < %s OR (created_at = %s AND id < %s))
                    ORDER BY created_at DESC, id DESC
                    LIMIT 1""",
                    (
                        owner,
                        current["symbol"],
                        current["id"],
                        current["created_at"],
                        current["created_at"],
                        current["id"],
                    ),
                ).fetchone()

        if previous is None:
            return {
                "has_previous": False,
                "current_report_id": str(current["id"]),
                "previous_report_id": None,
                "symbol": current["symbol"],
                "comparison_summary": "这是该标的的首份研报，暂无历史版本可供对比。",
                "conclusion_changes": [],
                "metric_changes": [],
                "new_sources": [],
                "mode": "none",
            }

        prev_refs = previous.get("evidence_refs_json") or (previous.get("report_json") or {}).get("evidence_refs") or []
        curr_refs = current.get("evidence_refs_json") or (current.get("report_json") or {}).get("evidence_refs") or []
        prev_urls = {r.get("source_url") for r in prev_refs if r.get("source_url")}
        new_sources = [
            {
                "title": r.get("title", ""),
                "source_url": r.get("source_url", ""),
                "published_at": r.get("published_at"),
            }
            for r in curr_refs
            if r.get("source_url") and r.get("source_url") not in prev_urls
        ]

        llm = getattr(self.service, "research_llm", None)
        mode = "deterministic"
        diff = None
        if llm is not None or OpenAICompatibleProvider.is_configured():
            payload = {
                "symbol": current["symbol"],
                "previous": {
                    "as_of": previous["as_of"].isoformat(),
                    "summary": previous.get("summary") or (previous.get("report_json") or {}).get("summary", ""),
                    "key_findings": (previous.get("report_json") or {}).get("key_findings", [])[:8],
                    "gaps": (previous.get("report_json") or {}).get("gaps", [])[:5],
                },
                "current": {
                    "as_of": current["as_of"].isoformat(),
                    "summary": current.get("summary") or (current.get("report_json") or {}).get("summary", ""),
                    "key_findings": (current.get("report_json") or {}).get("key_findings", [])[:8],
                    "gaps": (current.get("report_json") or {}).get("gaps", [])[:5],
                },
                "new_sources": new_sources[:8],
            }
            user = json.dumps(payload, ensure_ascii=False, default=str)
            try:
                if llm is not None:
                    resp = llm.complete(None, system=COMPARE_PROMPT, user=user)
                else:
                    cap = remaining(timeout_for("external"))
                    with httpx.Client(timeout=cap) as client:
                        resp = OpenAICompatibleProvider(client, max_tokens=1024).complete(
                            None, system=COMPARE_PROMPT, user=user
                        )
                text = (resp.content or "").strip()
                if text.startswith("```") and text.endswith("```"):
                    text = text[3:-3].removeprefix("json").strip()
                parsed = _CompareResult.model_validate_json(text)
                diff = parsed.model_dump()
                mode = "llm"
            except Exception:
                log.warning("LLM report comparison failed; falling back to deterministic diff", exc_info=True)

        if diff is None:
            diff = _deterministic_compare(previous, current, new_sources)

        return {
            "has_previous": True,
            "current_report_id": str(current["id"]),
            "previous_report_id": str(previous["id"]),
            "symbol": current["symbol"],
            "current_as_of": current["as_of"].isoformat(),
            "previous_as_of": previous["as_of"].isoformat(),
            **diff,
            "new_sources": new_sources,
            "mode": mode,
        }

    def callback(self, c, t):
        from .chat_store import ChatEntry

        store = self.service.chat_store
        conv = t.get("conversation_id")
        if not conv:
            return
        turn_id = "research_callback:" + str(t["id"])
        store._lock(c, conv)
        if c.execute(
            "SELECT 1 FROM chat_entry WHERE conversation_id=%s AND turn_id=%s LIMIT 1",
            (conv, turn_id),
        ).fetchone():
            return
        card = self.task_card(
            {
                **t,
                "task_id": t["id"],
                "symbol": t.get("symbol"),
                "as_of": t.get("as_of"),
                "report_id": t.get("published_report_id"),
                "stop_reason": t.get("stop_reason"),
            }
        )
        card["summary"] = (t.get("result_summary_json") or {}).get("summary", "")[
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
            turn_id,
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
                "depth",
                "as_of",
                "report_id",
                "status",
                "stage",
                "progress_text",
                "stop_reason",
                "source_count",
                "cancel_requested_at",
            )
            if k in row
        }

    def tool(self, ctx, name, args):
        owner = ctx.owner_id
        if name == "read_research_report":
            return self.report_page(owner, **args)
        if name == "get_research_status" and "task_id" in args:
            return self.task_card(self.read(owner, "tasks", args["task_id"]))
        if name == "get_research_status":
            kind = args.get("kind", "tasks")
            tasks = kind == "tasks"
            filters = ("symbol", "status") if tasks else ("symbol", "from_date", "to_date")
            rows = self.list(
                owner, kind, args["limit"], args["page"], **{k: args[k] for k in filters if k in args}
            )["items"]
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
        if name != "start_stock_research":
            invalid("INVALID_REQUEST")
        key = "~call~:" + digest([ctx.conversation_id, ctx.turn_id, ctx.tool_call_id])
        data = {"scope": list(TOOLS[:-1]), **args}
        parent = data.pop("parent_report_id", None)
        action = "continue" if parent is not None else "create"
        result = self.write(owner, action, parent, data, key, context=ctx)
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
        with self.db.connect() as c:
            report = owned(c, "research_report", owner, report_id)
        body = report["report_json"]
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
            elif section == "questions":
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
