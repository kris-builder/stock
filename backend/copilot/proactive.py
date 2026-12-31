"""Owner-serialized report watches. Provider calls run outside write transactions."""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from decimal import Decimal
from time import monotonic
from typing import Literal

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.copilot.models import MarketError

from .goals import digest, get_goal, lock, next_time
from .research import owned, specification
from .research_budget import research_owner_lock
from .research_sources import ANN, MARKET, SH, TOOLS, visible
from .tasks import cfg, now

log = logging.getLogger(__name__)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False)


class Hypothesis(Strict):
    hypothesis: str = Field(min_length=1)
    metric: Literal["close", "pct_chg", "volume_ratio", "operating_cashflow"] | None = None
    unit: str = ""
    support_gte: float | None = None
    counter_lte: float | None = None
    next_checks: list[str] = []


class Preferences(Strict):
    quiet_start: str = Field(default="22:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    quiet_end: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    daily_limit: int = Field(default=3, ge=0)
    enabled: bool = True


class Watch(Strict):
    symbol: str
    parent_report_id: str
    origin_report_id: str
    watch_items: list[str] = []
    hypotheses: list[Hypothesis] = []
    counter_conditions: list[str] = []
    questions: list[str] = ["公告披露"]
    scope: list[Literal[*TOOLS]] = list(TOOLS[:-1])
    depth: Literal["quick", "deep", "custom"] = "quick"
    budget: dict = {}
    event_types: list[Literal["announcement", "price_anomaly", "schedule"]] = Field(
        default=["announcement", "price_anomaly", "schedule"], min_length=1
    )
    anomaly_pct_threshold: float = Field(default=3, gt=0)
    volume_ratio_threshold: float = Field(default=1.8, gt=0)
    min_valid_bars: int = Field(default=5, ge=5)


def validate_watch(g, base):
    try:
        p = Watch.model_validate(g.task_payload)
        Preferences.model_validate(g.notification_prefs)
    except ValidationError as exc:
        raise MarketError(400, "INVALID_WATCH", "Invalid watch definition") from exc
    rid = str(base.get("origin_report_id") or base["id"])
    sym = base.get("symbol") or base["task_payload_json"]["symbol"]
    if (
        p.symbol != sym
        or p.origin_report_id != rid
        or p.parent_report_id != rid
        or ("schedule" in p.event_types and not {ANN, MARKET}.intersection(p.scope))
        or ("announcement" in p.event_types and ANN not in p.scope)
        or ("price_anomaly" in p.event_types and MARKET not in p.scope)
        or (g.auth_scope.authorized and g.auth_scope.level < 1)
    ):
        raise MarketError(400, "INVALID_WATCH", "Inconsistent authorization")
    data = p.model_dump()
    data["budget"] = specification(data)["budget"]
    return data


def allowed(g):
    a = g["auth_scope_json"]
    return (
        g["status"] == "active"
        and a.get("authorized") is True
        and a.get("level") in (3, 4)
        and "stock_research" in a["allowed_task_types"]
    )


def owner_locks(c, owner):
    lock(c, owner)
    research_owner_lock(c, owner)


def guard(c, t, *, retry=False):
    if not t.get("goal_id"):
        return True
    if t["task_type"] != "stock_research":
        get_goal(c, t["owner_id"], t["goal_id"], True)
        return True
    owner_locks(c, t["owner_id"])
    g = c.execute(
        "select * from copilot_goal where owner_id=%s and id=%s for update", (t["owner_id"], t["goal_id"])
    ).fetchone()
    if not g or g["task_type"] != "stock_research":
        return False
    e = c.execute("select * from proactive_event_log where id=%s for update", (t["event_log_id"],)).fetchone()
    if (
        retry
        and c.execute(
            "select 1 from background_task where goal_id=%s and status in ('running','pending')",
            (g["id"],),
        ).fetchone()
    ):
        return False
    return bool(
        allowed(g)
        and e
        and e["owner_id"] == g["owner_id"]
        and e["goal_id"] == g["id"]
        and e["task_id"] == t["id"]
        and t["conversation_id"] is None
        and t["source_channel"] == ("scheduler" if e["event_type"] == "schedule" else "event")
        and type(t["payload_json"].get("plan_version")) is int
        and (e["status"] == "dispatched" or (retry and e["status"] == "failed"))
        and g["watch_version"] == t["goal_version"] == e["goal_version"]
        and c.execute(
            """
        select 1 from research_run r join research_plan_version v on v.plan_id=r.plan_id and v.version=r.plan_version
        join research_plan p on p.id=r.plan_id where r.task_id=%s and r.owner_id=%s and p.owner_id=r.owner_id
        and r.id::text=%s and r.plan_id::text=%s and r.plan_version=%s and v.spec->'_watch'->>'event_id'=%s
        and r.as_of=p.as_of and p.symbol=r.symbol and p.parent_report_id=%s and r.symbol=%s""",
            (
                t["id"],
                t["owner_id"],
                t["payload_json"].get("run_id"),
                t["payload_json"].get("plan_id"),
                t["payload_json"]["plan_version"],
                str(e["id"]),
                g["latest_report_id"],
                e["symbol"],
            ),
        ).fetchone()
    )


def snapshot(c, p, ts):
    sym = p["symbol"]
    rows = c.execute(
        """select d.*,a.content_sha256,a.id document_id,a.final_url,a.retrieved_at parsed_at
    from announcement_directory d left join lateral (select * from announcement_document where directory_id=d.id
    and parse_status='parsed' and retrieved_at<=%s order by content_version desc limit 1) a on true
    where d.symbol=%s and d.source_category='official_disclosure' and d.published_precision!='unknown'
    order by d.published_at,d.retrieved_at""",
        (ts, sym),
    )
    items = {}
    pending = []
    for d in rows:
        external = d["external_id"] or d["detail_url"]
        if not visible(d["published_at"], ts, d["published_precision"]):
            pending.append(str(d["id"]))
            continue
        stamp = d["published_at"].astimezone(SH)
        if d["published_precision"] == "date_only" or stamp.time() == time.min:
            stamp = datetime.combine(stamp.date() + timedelta(days=1), time.min, SH)
        version = d["content_sha256"] or digest(
            [d["title"], d["attachment_url"], d["metadata_json"].get("adjunctSize")]
        )
        key = "ann:" + digest([external, version])
        cell = None
        if d["document_id"]:
            page = c.execute(
                """select table_metadata_json->'cell' as cell from announcement_parent
                where document_id=%s and table_metadata_json ? 'cell' order by page_number limit 1""",
                (d["document_id"],),
            ).fetchone()
            cell = page and page["cell"]
        items["ann:" + external] = {
            "key": key,
            "visible_at": stamp,
            "at": max(stamp, d["parsed_at"] or stamp),
            "kind": "announcement",
            "evidence": dict(
                title=d["title"],
                source_url=d["final_url"] or d["detail_url"],
                published_at=d["published_at"],
                published_precision=d["published_precision"],
                directory=not cell,
                excerpt=d["title"],
                **(
                    {
                        "cell": cell,
                        "page_number": cell["page_number"],
                        "paragraph_index": cell["paragraph_index"],
                    }
                    if cell
                    else {}
                ),
                document_id=d["document_id"],
                content_sha256=version,
                external_id=external,
            ),
        }
    local = ts.astimezone(SH)
    bars = c.execute(
        """select trade_date,close,volume,pct_chg,high,low from market_bar_cache where symbol=%s
        and adjust='raw' and volume>0 and close>0 and trade_date<=%s order by trade_date desc limit %s""",
        (
            sym,
            local.date() - timedelta(days=int(local.time() < time(15))),
            p["min_valid_bars"] + 1,
        ),
    ).fetchall()
    if len(bars) >= p["min_valid_bars"]:
        latest = bars[0]
        ratio = Decimal(latest["volume"]) * (len(bars) - 1) / sum(b["volume"] for b in bars[1:])
        pct = (
            latest["pct_chg"]
            if latest["pct_chg"] is not None
            else (latest["close"] / bars[1]["close"] - 1) * 100
        )
        stamp = datetime.combine(latest["trade_date"], time(15), SH)
        items["bar"] = {
            "key": "close:raw:pct_or_volume:" + str(latest["trade_date"]),
            "at": stamp,
            "kind": "price_anomaly",
            "important": abs(pct) >= Decimal(str(p["anomaly_pct_threshold"]))
            or ratio >= Decimal(str(p["volume_ratio_threshold"])),
            "evidence": {
                "title": sym + " 不复权日线",
                "source_url": f"/api/copilot/market/bars/{sym}?adjust=raw&days=120",
                "published_at": stamp,
                "bars": bars[::-1],
                "content_sha256": digest(bars),
                "metric_basis": {
                    "adjust": "raw",
                    "volume_reference_days": len(bars) - 1,
                    "pct_chg": str(pct),
                    "volume_ratio": str(ratio),
                },
                "low": str(min(x["low"] for x in bars)),
                "high": str(max(x["high"] for x in bars)),
                "pct_chg": str(pct),
                "volume_ratio": str(ratio),
            },
        }
    return items, pending


class Proactive:
    def __init__(self, service):
        self.s = service
        self.db = service.database
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="watch-refresh")
        self.future = None
        self.next_poll = 0

    def watch(self, owner, rid, data, key):
        if not key:
            raise MarketError(400, "KEY_REQUIRED", "Idempotency-Key required")
        with self.db.connect() as c:
            report = owned(c, "research_report", owner, rid)
        data = data.copy()
        level = data.pop("level", 3)
        if data.pop("authorized", False) is not True:
            raise MarketError(403, "CONSENT_REQUIRED", "Explicit authorization required")
        prefs = data.pop("notification_prefs", {})
        interval = data.pop("interval_seconds", 86400)
        sym = report["symbol"]
        return self.s.goals.write(
            owner,
            {
                "title": sym + " 持续跟踪",
                "objective": "核验新增证据",
                "task_type": "stock_research",
                "schedule_type": "interval",
                "schedule_spec": {"interval_seconds": interval},
                "notification_prefs": prefs,
                "auth_scope": {
                    "authorized": True,
                    "level": level,
                    "allowed_task_types": ["stock_research"],
                },
                "task_payload": {
                    "symbol": sym,
                    "origin_report_id": rid,
                    "parent_report_id": rid,
                    **data,
                },
            },
            key=key,
            report=report,
        )

    def baseline(self, c, g, r):
        ts = now(c)
        items, pending = snapshot(c, g["task_payload_json"], ts)
        return c.execute(
            """update copilot_goal set source_type='research_report',source_ref_id=%s,origin_report_id=%s,
        latest_report_id=%s,baseline_established_at=%s,observed_json=%s,pending_visible_json=%s where id=%s returning *""",
            (
                str(r["id"]),
                r["id"],
                r["id"],
                ts,
                Jsonb({k: v["key"] for k, v in items.items()}),
                Jsonb(pending),
                g["id"],
            ),
        ).fetchone()

    def active(self):
        with self.db.connect() as c:
            return c.execute("""select * from copilot_goal where task_type='stock_research' and status='active'
            and auth_scope_json->>'authorized'='true' and auth_scope_json->>'level' in ('3','4')""").fetchall()

    def scan(self, instant=None):
        for row in self.active():
            with self.db.connect() as c:
                owner_locks(c, row["owner_id"])
                g = get_goal(c, row["owner_id"], row["id"], True)
                if not allowed(g):
                    continue
                ts = instant or now(c)
                p = g["task_payload_json"]
                items, pending = snapshot(c, p, ts)
                due = g["next_run_at"]
                scheduled = due and due <= ts and not g["sync_error"]
                seen = g["observed_json"]
                scheduled_event = False
                for name, item in items.items():
                    if seen.get(name) == item["key"]:
                        continue
                    kind = item["kind"]
                    key = item["key"]
                    if kind not in p["event_types"] or not item.get("important", True):
                        if "schedule" not in p["event_types"]:
                            continue
                        if (ANN if kind == "announcement" else MARKET) not in p["scope"]:
                            continue
                        if not scheduled or scheduled_event:
                            continue
                        scheduled_event = True
                        kind = "schedule"
                        key = "due:" + due.isoformat()
                    seen[name] = item["key"]
                    c.execute(
                        """insert into proactive_event_log(owner_id,goal_id,goal_version,symbol,event_type,event_key,
                    event_fingerprint,event_time,first_observed_at,status,detail_json)
                    values(%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s) on conflict do nothing""",
                        (
                            g["owner_id"],
                            g["id"],
                            g["watch_version"],
                            p["symbol"],
                            kind,
                            key,
                            digest(item["key"]),
                            item["at"],
                            ts,
                            Jsonb(jsonable_encoder(item)),
                        ),
                    )
                if scheduled:
                    due = (
                        None
                        if g["schedule_type"] == "once"
                        else next_time(g["schedule_type"], g["schedule_spec_json"], g["timezone"], ts)
                    )
                c.execute(
                    """update copilot_goal set observed_json=%s,pending_visible_json=%s,last_checked_at=%s,next_run_at=%s where id=%s""",
                    (Jsonb(seen), Jsonb(pending), ts, due, g["id"]),
                )
                self.dispatch(c, g)

    def dispatch(self, c, g):
        if c.execute(
            "select 1 from background_task where goal_id=%s and status in ('pending','running')",
            (g["id"],),
        ).fetchone():
            return
        c.execute(
            "update proactive_event_log set status='failed' where goal_id=%s and status='dispatched'",
            (g["id"],),
        )
        e = c.execute(
            """select * from proactive_event_log where goal_id=%s and goal_version=%s and status in ('pending','waiting_budget','waiting_data')
        order by first_observed_at,id limit 1 for update""",
            (g["id"], g["watch_version"]),
        ).fetchone()
        if not e:
            return
        if (
            g["last_dispatched_at"]
            and (now(c) - g["last_dispatched_at"]).total_seconds()
            < g["auth_scope_json"]["min_interval_seconds"]
        ):
            return
        if e["event_time"] > now(c) or g["sync_error"]:
            c.execute(
                "update proactive_event_log set status='waiting_data' where id=%s",
                (e["id"],),
            )
            return
        try:
            with c.transaction():
                self.s.research.incremental(c, g, e)
                c.execute(
                    "update copilot_goal set last_dispatched_at=clock_timestamp() where id=%s", (g["id"],)
                )
        except MarketError as exc:
            if exc.code != "DAILY_BUDGET_EXHAUSTED":
                raise
            c.execute(
                "update proactive_event_log set status='waiting_budget',attempts=attempts+1 where id=%s",
                (e["id"],),
            )

    def release_deferred(self, now=None):
        from .notifications import release

        release(self.db, now or datetime.now(SH))

    def tick(self):
        if monotonic() < self.next_poll or (self.future and not self.future.done()):
            return
        self.next_poll = monotonic() + cfg("WATCH_POLL_SECONDS", 30)
        self.future = self.pool.submit(self.refresh)

    def refresh(self):
        try:
            self.release_deferred()
            groups = {}
            for g in self.active():
                if g["next_sync_retry_at"] and g["next_sync_retry_at"] > datetime.now(SH):
                    continue
                groups.setdefault(g["task_payload_json"]["symbol"], []).append(g)
            for sym, goals in groups.items():
                err = None
                try:
                    self.fetch(sym, goals)
                except Exception as exc:
                    log.exception("Refresh failed for %s", sym)
                    err = "数据未更新 " + type(exc).__name__
                for g in goals:
                    with self.db.connect() as c:
                        owner_locks(c, g["owner_id"])
                        current = get_goal(c, g["owner_id"], g["id"], True)
                        ts = now(c)
                        if not current["last_sync_at"] and current["watch_version"] == g["watch_version"]:
                            entries, _ = snapshot(c, current["task_payload_json"], ts)
                            history = {
                                name: item["key"]
                                for name, item in entries.items()
                                if item.get("visible_at", item["at"]) <= current["baseline_established_at"]
                            }
                            if history:
                                c.execute(
                                    "update copilot_goal set observed_json=observed_json||%s where id=%s",
                                    (Jsonb(history), g["id"]),
                                )
                        c.execute(
                            """update copilot_goal set sync_error=%s,next_sync_retry_at=%s,
                        last_sync_at=coalesce(%s,last_sync_at),covered_through=coalesce(%s,covered_through)
                        where id=%s and status='active' and watch_version=%s""",
                            (
                                err,
                                ts + timedelta(seconds=120 if err else 300),
                                None if err else ts,
                                None if err else ts,
                                g["id"],
                                g["watch_version"],
                            ),
                        )
            self.scan()
        except Exception:
            log.exception("Watch refresh failed")

    def fetch(self, sym, goals):
        from .disclosures import record
        from .pdf_worker import VERSION

        kinds = {k for g in goals for k in g["task_payload_json"]["event_types"]}
        if kinds - {"announcement"}:
            self.s.market.bars(
                self.s.catalog.get(sym),
                max(
                    120,
                    max(g["task_payload_json"]["min_valid_bars"] for g in goals) + 1,
                ),
                "raw",
            )
            if self.s.cache_redis.exists(f"quote:retry:{sym}:raw"):
                raise RuntimeError("stale quote")
        if kinds - {"price_anomaly"} and self.s.announcements.sync_source:
            with self.s.lock_redis.lock("lock:watch:ann:" + sym, timeout=120, blocking_timeout=1):
                end = datetime.now(SH).date()
                entries = self.s.announcements.sync_source.fetch(
                    sym,
                    "stock",
                    120,
                    start_date=(end - timedelta(days=30)).isoformat(),
                    end_date=end.isoformat(),
                )
                with self.db.connect() as c:
                    for item in entries:
                        if item.source_name == "巨潮资讯":
                            record(c, sym, item)
                    docs = c.execute(
                        """select d.* from announcement_directory d where d.symbol=%s and d.attachment_url is not null
                        and d.source_category='official_disclosure' and d.published_at>=%s
                        and not exists(select 1 from announcement_document a where a.directory_id=d.id and a.parser_version=%s)
                        order by d.published_at desc limit %s""",
                        (
                            sym,
                            min(g["baseline_established_at"] for g in goals),
                            VERSION,
                            cfg("WATCH_PDFS", 2),
                        ),
                    ).fetchall()
                for doc in docs:
                    refresh_document(self.db, doc)


def refresh_document(db, row):
    import re
    from urllib.parse import urlsplit

    from .disclosures import download, extract, store

    url = row["attachment_url"]
    raw, final = b"", url
    try:
        if urlsplit(url).hostname != "static.cninfo.com.cn" or not url.startswith("https://"):
            raise ValueError("unverified_attachment")
        raw, final = download(url)
        if urlsplit(final).hostname != "static.cninfo.com.cn" or not final.startswith("https://"):
            raise ValueError("unverified_attachment")
        pages = extract(raw, row["report_period"] and row["report_period"].year)
        if not re.search(
            r"(?:股票|证券)代码[：:\s]*" + row["symbol"][:6] + r"(?!\d)",
            "".join(x["text"] for x in pages[:20]),
        ):
            raise ValueError("issuer_mismatch")
    except ValueError as exc:
        # Persist a per-parser outcome. Transport errors and timeouts still retry.
        store(db, row, url, final, raw, [], error=str(exc) or "invalid_pdf")
        return
    store(db, row, url, final, raw, pages)
