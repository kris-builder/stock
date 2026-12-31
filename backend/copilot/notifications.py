"""Value, rolling deduplication and Shanghai delivery quota under the owner lock."""

from datetime import datetime, time, timedelta
from decimal import Decimal

from psycopg.types.json import Jsonb

from .goals import digest, get_goal, missing, uid
from .market import SHANGHAI
from .tasks import cfg, now


def identity(x):
    return digest(
        [
            x.get(k)
            for k in (
                "source_url",
                "content_sha256",
                "metric_basis",
                "page_number",
                "paragraph_index",
                "cell",
                "report_period",
                "published_at",
            )
        ]
    )


def changes(watch, rows, refs, conflict):
    if not watch:
        return [], []
    prior = set(watch["prior"])
    fresh = {x["evidence_id"] for x in refs if identity(x) not in prior}
    triggered = [x for x in rows if x["question"] == watch["question"] and str(x["id"]) in fresh]
    updates = []
    for rule in watch["hypotheses"]:
        ids = []
        signals = set()
        summaries = []
        for x in triggered:
            item = x["content"]
            ids.append(str(x["id"]))
            summaries.append(item["title"])
            cell = item.get("cell", {})
            values = {
                "close": (item.get("bars", [{}])[-1].get("close"), "元"),
                "pct_chg": (item.get("pct_chg"), "%"),
                "volume_ratio": (item.get("volume_ratio"), "倍"),
                "operating_cashflow": (cell.get("current"), cell.get("unit")),
            }
            value, unit = values.get(rule["metric"], (None, None))
            if value is None or unit != rule["unit"]:
                continue
            v = Decimal(str(value).replace(",", ""))
            summaries.append(f"{rule['metric']} {v}{unit}")
            for key, status in [
                ("support_gte", "supported"),
                ("counter_lte", "weakened"),
            ]:
                if rule[key] is None:
                    continue
                threshold = Decimal(str(rule[key]))
                if v >= threshold if key == "support_gte" else v <= threshold:
                    signals.add(status)
        status = next(iter(signals)) if len(signals) == 1 and not conflict else "uncertain"
        reason = {
            "supported": f"同口径指标达到支持线 {rule['support_gte']}{rule['unit']}",
            "weakened": f"同口径指标触及反证线 {rule['counter_lte']}{rule['unit']}",
            "uncertain": "尚无唯一可比判据，或存在冲突",
        }[status]
        updates.append(
            {
                "hypothesis": rule["hypothesis"],
                "status": status,
                "evidence_ids": ids,
                "prior_view": rule["hypothesis"],
                "new_evidence_summary": "，".join(summaries),
                "reason": reason,
                "next_checks": rule["next_checks"]
                or watch["counter_conditions"]
                or watch["watch_items"]
                or ["核对下一次同口径披露"],
            }
        )
    return updates, [r for r in refs if r["evidence_id"] in {str(x["id"]) for x in triggered}]


def quiet_until(ts, prefs):
    local = ts.astimezone(SHANGHAI)
    a, b = [
        time.fromisoformat(prefs.get(k, d)) for k, d in (("quiet_start", "22:00"), ("quiet_end", "08:00"))
    ]
    if a <= local.time() < b or (a > b and (local.time() >= a or local.time() < b)):
        return datetime.combine(local.date() + timedelta(days=int(a > b and local.time() >= a)), b, SHANGHAI)


def decide(c, g, n, ts):
    from .proactive import allowed

    prefs = g["notification_prefs_json"]
    owner = g["owner_id"]
    start = ts.astimezone(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    until = quiet_until(ts, prefs)
    current = n["payload_json"].get("important", True)
    if n["event_log_id"] and n["status"] == "deferred":
        from .proactive import snapshot

        event = c.execute(
            "select detail_json from proactive_event_log where id=%s",
            (n["event_log_id"],),
        ).fetchone()["detail_json"]
        if event["kind"] == "announcement":
            observations, _ = snapshot(c, g["task_payload_json"], ts)
            current = current and any(v["key"] == event["key"] for v in observations.values())
    status = "suppressed"
    reason = "授权或证据已失效" if n["payload_json"].get("important", True) else "无重要变化"
    if (
        current
        and allowed(g)
        and g["watch_version"] == n["goal_version"]
        and prefs.get("enabled", True)
        and g["latest_report_id"] == n["report_id"]
        and n["payload_json"]["evidence_refs"]
    ):
        if c.execute(
            """select 1 from proactive_notification where owner_id=%s and goal_id=%s and event_fingerprint=%s
             and delivered_at>%s""",
            (owner, g["id"], n["event_fingerprint"], ts - timedelta(hours=24)),
        ).fetchone():
            reason = "24 小时重复"
        elif until:
            status, reason = "deferred", "静默时段"
        else:
            counts = c.execute(
                """select count(*) total,count(*) filter(where goal_id=%s) personal from proactive_notification
                where owner_id=%s and delivered_at>=%s and delivered_at<%s""",
                (g["id"], owner, start, start + timedelta(days=1)),
            ).fetchone()
            if counts["total"] >= cfg("NOTIFICATION_DAILY_LIMIT", 3) or counts["personal"] >= prefs.get(
                "daily_limit", 3
            ):
                reason = "达到当日上限"
            else:
                status, reason = "delivered", "新增跟踪证据"
    c.execute(
        "update proactive_notification set status=%s,value_reason=%s,deliver_after=%s,delivered_at=%s where id=%s",
        (
            status,
            reason,
            until if status == "deferred" else None,
            ts if status == "delivered" else None,
            n["id"],
        ),
    )


def complete(c, r, rid, body):
    watch = r["spec"]["_watch"]
    e = c.execute(
        """update proactive_event_log set report_id=%s,status='completed',updated_at=now() where id=%s
        and task_id=%s and status='dispatched' returning *""",
        (rid, watch["event_id"], r["task_id"]),
    ).fetchone()
    if not e:
        raise PermissionError("stale event")
    g = c.execute(
        "update copilot_goal set latest_report_id=%s where id=%s and watch_version=%s returning *",
        (rid, e["goal_id"], e["goal_version"]),
    ).fetchone()
    payload = {
        "important": watch["detail"].get("important", True)
        or any(x["status"] != "uncertain" for x in body["hypothesis_updates"]),
        "evidence_refs": body["new_evidence"],
        "hypothesis_updates": body["hypothesis_updates"],
    }
    n = c.execute(
        """insert into proactive_notification(owner_id,goal_id,goal_version,symbol,event_log_id,task_id,report_id,
     parent_report_id,event_fingerprint,autonomy_level,status,value_reason,title,summary,payload_json)
     values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending','待核验',%s,%s,%s) returning *""",
        (
            e["owner_id"],
            g["id"],
            e["goal_version"],
            e["symbol"],
            e["id"],
            e["task_id"],
            rid,
            r["parent_report_id"],
            e["event_fingerprint"],
            g["auth_scope_json"]["level"],
            g["title"],
            body["summary"],
            Jsonb(payload),
        ),
    ).fetchone()
    decide(c, g, n, now(c))


def release(db, instant):
    from .proactive import owner_locks

    with db.connect() as c:
        rows = c.execute(
            "select * from proactive_notification where status='deferred' and deliver_after<=%s order by id",
            (instant,),
        ).fetchall()
    for row in rows:
        with db.connect() as c:
            owner_locks(c, row["owner_id"])
            g = get_goal(c, row["owner_id"], row["goal_id"], True)
            if row["event_log_id"]:
                c.execute("select id from proactive_event_log where id=%s for update", (row["event_log_id"],))
            n = c.execute(
                "select * from proactive_notification where id=%s and status='deferred' and deliver_after<=%s for update",
                (row["id"], instant),
            ).fetchone()
            if n:
                decide(c, g, n, instant)


def action(service, owner, nid, op):
    with service.database.connect() as c:
        row = (
            c.execute(
                "select * from proactive_notification where id=%s and owner_id=%s and status='delivered'",
                (uid(nid), owner),
            ).fetchone()
            or missing()
        )
        if op == "pause-goal":
            g = get_goal(c, owner, row["goal_id"])
            if g["watch_version"] != row["goal_version"]:
                from backend.copilot.models import MarketError

                raise MarketError(409, "VERSION_CONFLICT", "Watch changed")
        else:
            field = {"read": "read_at", "dismiss": "dismissed_at"}.get(op) or missing()
            return c.execute(
                f"update proactive_notification set {field}=coalesce({field},now()) where id=%s returning *",
                (row["id"],),
            ).fetchone()
    return service.goals.write(owner, {"status": "paused", "expected_version": g["version"]}, str(g["id"]))
