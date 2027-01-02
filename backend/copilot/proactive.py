"""Lightweight watchlist alert polling with deterministic checks and 2-sentence LLM commentary."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from decimal import Decimal
from time import monotonic

from psycopg.types.json import Jsonb

from backend.copilot.models import MarketError

from .agent import _DeepSeekChatClient
from .catalog import canonical_symbol
from .chat_store import env_int
from .market import SHANGHAI, market_listing
from .notifications import deliver_or_defer, release, trigger_deep_research
from .tasks import digest, now

log = logging.getLogger(__name__)

ALERT_SYSTEM_PROMPT = (
    "你是严谨客观的个人投研搭子。请严格依据输入的标的信息、用户关注要点以及新公告或收盘行情事实，"
    "用 2 句简洁、通俗的中文写一条轻提醒快评。"
    "严禁编造输入中未出现的数字，严禁输出买卖指令、涨跌承诺或目标价。"
    "直接输出 2 句纯文本，不要使用标题、项目符号或 Markdown。"
)


def _fallback_summary(watch: dict, event: dict) -> str:
    name = watch.get("name") or watch["symbol"]
    symbol = watch["symbol"]
    focus = (watch.get("watch_focus") or "").strip()
    detail = event.get("detail") or {}
    if event["event_type"] == "announcement":
        pub = str(detail.get("published_at") or event.get("published_at") or "")[:16].replace("T", " ")
        ann_title = detail.get("announcement_title") or event.get("source_title") or event["title"]
        s1 = f"{name}（{symbol}）发布新公告《{ann_title}》（发布时间：{pub or '最新'}）。"
        s2 = (
            f"结合你关注的「{focus}」，建议点开原文核实关键变化与影响。"
            if focus
            else "建议点开原文链接查看披露细节，如需深入拆解可一键展开深研。"
        )
        return s1 + s2

    trade_date = detail.get("trade_date") or "最新交易日"
    close_str = detail.get("close") or "--"
    pct_str = detail.get("pct_chg") or "--"
    ratio_str = detail.get("volume_ratio")
    vol_part = f"、量比 {ratio_str} 倍" if ratio_str else ""
    s1 = f"{name}（{symbol}）在 {trade_date} 收盘 {close_str} 元，日涨跌幅 {pct_str}%{vol_part}，已触发异动阈值。"
    s2 = (
        f"结合你关注的「{focus}」，建议对照当日公告与资金变化核实动因。"
        if focus
        else "建议结合最新公告与板块变化核实异动原因，必要时可一键展开深研。"
    )
    return s1 + s2


def _collect_baseline(conn, watch: dict, ts: datetime) -> dict:
    """Capture current announcements and latest trading bar as initial observation baseline."""
    symbol = watch["symbol"]
    observed: dict[str, str] = {}

    ann_rows = conn.execute(
        """
        SELECT id, title, detail_url, attachment_url, external_id, metadata_json
        FROM announcement_directory
        WHERE symbol = %s
          AND published_at <= %s
        ORDER BY published_at DESC, id DESC
        LIMIT 20
        """,
        (symbol, ts),
    ).fetchall()
    for row in ann_rows:
        external = row["external_id"] or row["detail_url"] or str(row["id"])
        obs_key = f"ann:{external}"
        meta = row["metadata_json"] or {}
        version = digest([row["title"], row["attachment_url"], meta.get("adjunctSize")])
        observed[obs_key] = f"ann:{digest([external, version])}"

    local_date = ts.astimezone(SHANGHAI).date()
    for adjust in ("raw", "qfq"):
        latest = conn.execute(
            """
            SELECT trade_date
            FROM market_bar_cache
            WHERE symbol = %s
              AND adjust = %s
              AND close > 0
              AND trade_date <= %s
            ORDER BY trade_date DESC
            LIMIT 1
            """,
            (symbol, adjust, local_date),
        ).fetchone()
        if latest is not None:
            observed["bar"] = f"bar:{latest['trade_date'].isoformat()}"
            break

    return observed


def _detect_events(conn, watch: dict, ts: datetime) -> list[dict]:
    symbol = watch["symbol"]
    name = watch.get("name") or symbol
    observed = dict(watch.get("observed_json") or {})
    events: list[dict] = []

    ann_rows = conn.execute(
        """
        SELECT id, title, source_name, detail_url, attachment_url,
               published_at, published_precision, external_id, metadata_json
        FROM announcement_directory
        WHERE symbol = %s
          AND published_at <= %s
        ORDER BY published_at DESC, id DESC
        LIMIT 20
        """,
        (symbol, ts),
    ).fetchall()
    for row in reversed(ann_rows):
        external = row["external_id"] or row["detail_url"] or str(row["id"])
        obs_key = f"ann:{external}"
        meta = row["metadata_json"] or {}
        version = digest([row["title"], row["attachment_url"], meta.get("adjunctSize")])
        obs_value = f"ann:{digest([external, version])}"
        if observed.get(obs_key) == obs_value:
            continue
        events.append(
            {
                "event_type": "announcement",
                "obs_key": obs_key,
                "obs_value": obs_value,
                "event_fingerprint": digest(["announcement", symbol, external, version]),
                "title": f"{name}新公告：{row['title']}",
                "source_url": row["attachment_url"] or row["detail_url"] or "",
                "source_title": row["title"],
                "published_at": row["published_at"].isoformat(),
                "detail": {
                    "announcement_id": str(row["id"]),
                    "external_id": external,
                    "announcement_title": row["title"],
                    "source_name": row["source_name"],
                    "published_at": row["published_at"].isoformat(),
                },
            }
        )

    local_date = ts.astimezone(SHANGHAI).date()
    bars = []
    adjust_used = "raw"
    for adjust in ("raw", "qfq"):
        rows = conn.execute(
            """
            SELECT trade_date, close, volume, pct_chg, high, low
            FROM market_bar_cache
            WHERE symbol = %s
              AND adjust = %s
              AND close > 0
              AND trade_date <= %s
            ORDER BY trade_date DESC
            LIMIT 6
            """,
            (symbol, adjust, local_date),
        ).fetchall()
        if len(rows) >= 2:
            bars = rows
            adjust_used = adjust
            break

    if len(bars) >= 2:
        latest = bars[0]
        prev = bars[1]
        close_dec = Decimal(str(latest["close"]))
        prev_close = Decimal(str(prev["close"]))
        if latest["pct_chg"] is not None:
            pct = Decimal(str(latest["pct_chg"]))
        else:
            pct = (close_dec / prev_close - Decimal(1)) * Decimal(100)

        prior_vols = [Decimal(b["volume"]) for b in bars[1:] if b["volume"] is not None and b["volume"] > 0]
        if latest["volume"] is not None and latest["volume"] > 0 and prior_vols:
            avg_vol = sum(prior_vols) / Decimal(len(prior_vols))
            vol_ratio = Decimal(latest["volume"]) / avg_vol
        else:
            vol_ratio = None

        pct_threshold = Decimal(str(watch.get("anomaly_pct_threshold") or "3.0"))
        vol_threshold = Decimal(str(watch.get("volume_ratio_threshold") or "1.8"))
        triggered = abs(pct) >= pct_threshold or (vol_ratio is not None and vol_ratio >= vol_threshold)

        obs_key = "bar"
        obs_value = f"bar:{latest['trade_date'].isoformat()}"
        if triggered and observed.get(obs_key) != obs_value:
            events.append(
                {
                    "event_type": "price_anomaly",
                    "obs_key": obs_key,
                    "obs_value": obs_value,
                    "event_fingerprint": digest(["price_anomaly", symbol, latest["trade_date"].isoformat()]),
                    "title": f"{name}收盘异动（{latest['trade_date'].isoformat()}）",
                    "source_url": f"/api/copilot/market/bars/{symbol}?adjust={adjust_used}&days=30",
                    "source_title": f"{name}（{symbol}）{latest['trade_date'].isoformat()} 日线行情",
                    "published_at": datetime.combine(latest["trade_date"], time(15, 0), SHANGHAI).isoformat(),
                    "detail": {
                        "trade_date": latest["trade_date"].isoformat(),
                        "close": str(close_dec.quantize(Decimal("0.01"))),
                        "pct_chg": str(pct.quantize(Decimal("0.01"))),
                        "volume_ratio": str(vol_ratio.quantize(Decimal("0.01"))) if vol_ratio is not None else None,
                        "adjust": adjust_used,
                    },
                }
            )

    return events


class Proactive:
    def __init__(self, service, *, alert_llm: Callable[[dict], str] | None = None):
        self.s = service
        self.db = service.database
        self.alert_llm = alert_llm
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="watch-alerts")
        self.future = None
        self.next_poll = 0.0

    def summarize_event(self, watch: dict, event: dict) -> str:
        prompt_data = {
            "symbol": watch["symbol"],
            "name": watch.get("name") or watch["symbol"],
            "watch_focus": watch.get("watch_focus") or "",
            "event_type": event["event_type"],
            "title": event["title"],
            "source_title": event.get("source_title") or "",
            "source_url": event.get("source_url") or "",
            "detail": event.get("detail") or {},
        }
        try:
            if self.alert_llm is not None:
                text = self.alert_llm(prompt_data)
            else:
                client = _DeepSeekChatClient()
                if not client.is_configured:
                    return _fallback_summary(watch, event)
                response = client.chat(
                    [
                        {"role": "system", "content": ALERT_SYSTEM_PROMPT},
                        {"role": "user", "content": json.dumps(prompt_data, ensure_ascii=False, default=str)},
                    ],
                    [],
                )
                text = response.get("content", "")
            cleaned = " ".join((text or "").split()).strip()
            if cleaned:
                return cleaned[:400]
        except Exception:
            log.warning(
                "Alert LLM summary failed for %s; falling back to deterministic summary",
                watch["symbol"],
                exc_info=True,
            )
        return _fallback_summary(watch, event)

    def _sync_symbol(self, watch: dict) -> None:
        symbol = watch["symbol"]
        if self.s.announcements.sync_source is not None:
            try:
                from .disclosures import record

                with self.s.locks.lock("lock:watch:ann:" + symbol, timeout=60, blocking_timeout=1):
                    end = datetime.now(SHANGHAI).date()
                    entries = self.s.announcements.sync_source.fetch(
                        symbol,
                        watch.get("asset_type") or "stock",
                        30,
                        start_date=(end - timedelta(days=14)).isoformat(),
                        end_date=end.isoformat(),
                    )
                    with self.db.connect() as conn:
                        for item in entries:
                            record(conn, symbol, item)
            except Exception:
                log.warning("Announcement directory sync skipped for %s", symbol, exc_info=True)

        try:
            listing = market_listing(symbol, self.s.catalog.get(symbol), watch)
            self.s.market.bars(listing, 10, "raw")
        except Exception:
            log.warning("Market bar sync skipped for %s", symbol, exc_info=True)

    def check_symbol(
        self,
        symbol: str,
        *,
        instant: datetime | None = None,
        sync: bool = True,
        baseline_on_first_scan: bool = True,
    ) -> dict:
        canon = canonical_symbol(symbol)
        with self.db.connect() as conn:
            watch = conn.execute("SELECT * FROM watchlist_item WHERE symbol = %s", (canon,)).fetchone()
        if watch is None:
            raise MarketError(404, "NOT_FOUND", "Symbol is not on the watchlist")
        if not watch["alert_enabled"]:
            return {"symbol": canon, "checked": False, "created": [], "reason": "alert_disabled"}

        if sync:
            self._sync_symbol(watch)

        with self.db.connect() as conn:
            ts = instant or now(conn)
            watch = conn.execute("SELECT * FROM watchlist_item WHERE symbol = %s", (canon,)).fetchone()
            if watch is None or not watch["alert_enabled"]:
                return {"symbol": canon, "checked": False, "created": [], "reason": "alert_disabled"}
            if (
                baseline_on_first_scan
                and watch.get("last_checked_at") is None
                and not (watch.get("observed_json") or {})
            ):
                locked = conn.execute(
                    "SELECT * FROM watchlist_item WHERE symbol = %s FOR UPDATE",
                    (canon,),
                ).fetchone()
                if locked is None or not locked["alert_enabled"]:
                    return {"symbol": canon, "checked": False, "created": [], "reason": "alert_disabled"}
                if locked.get("last_checked_at") is None and not (locked.get("observed_json") or {}):
                    write_ts = instant or now(conn)
                    baseline = _collect_baseline(conn, locked, write_ts)
                    conn.execute(
                        """
                        UPDATE watchlist_item
                        SET observed_json = %s,
                            last_checked_at = %s,
                            updated_at = clock_timestamp()
                        WHERE symbol = %s
                        """,
                        (Jsonb(baseline), write_ts, canon),
                    )
                    return {
                        "symbol": canon,
                        "checked": True,
                        "baseline_initialized": True,
                        "created": [],
                    }
                watch = locked
            events = _detect_events(conn, watch, ts)

        summaries = [self.summarize_event(watch, ev) for ev in events]

        created: list[dict] = []
        with self.db.connect() as conn:
            locked = conn.execute(
                "SELECT * FROM watchlist_item WHERE symbol = %s FOR UPDATE",
                (canon,),
            ).fetchone()
            if locked is None or not locked["alert_enabled"]:
                return {"symbol": canon, "checked": False, "created": [], "reason": "alert_disabled"}
            observed = dict(locked.get("observed_json") or {})
            write_ts = instant or now(conn)
            for ev, summary in zip(events, summaries, strict=True):
                if observed.get(ev["obs_key"]) == ev["obs_value"]:
                    continue
                notification = deliver_or_defer(conn, locked, ev, summary, write_ts)
                observed[ev["obs_key"]] = ev["obs_value"]
                created.append(notification)
            conn.execute(
                """
                UPDATE watchlist_item
                SET observed_json = %s,
                    last_checked_at = %s,
                    updated_at = clock_timestamp()
                WHERE symbol = %s
                """,
                (Jsonb(observed), write_ts, canon),
            )
        return {"symbol": canon, "checked": True, "created": created}

    def poll(
        self,
        *,
        instant: datetime | None = None,
        sync: bool = True,
        baseline_on_first_scan: bool = True,
    ) -> dict:
        released = self.release_deferred(instant)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT symbol FROM watchlist_item WHERE alert_enabled = TRUE ORDER BY symbol"
            ).fetchall()
        checked_symbols: list[str] = []
        created: list[dict] = []
        for row in rows:
            try:
                outcome = self.check_symbol(
                    row["symbol"],
                    instant=instant,
                    sync=sync,
                    baseline_on_first_scan=baseline_on_first_scan,
                )
                if outcome.get("checked"):
                    checked_symbols.append(row["symbol"])
                    created.extend(outcome.get("created") or [])
            except Exception:
                log.exception("Watch alert check failed for %s", row["symbol"])
        return {
            "checked_symbols": checked_symbols,
            "released": released,
            "created": created,
        }

    def release_deferred(self, instant: datetime | None = None) -> int:
        return release(self.db, instant)

    def trigger_deep_research(
        self,
        notification_id: str,
        *,
        owner: str = "default",
        key: str | None = None,
    ) -> dict:
        return trigger_deep_research(self.s, notification_id, owner=owner, key=key)

    def watch_from_report(self, owner: str, report_id: str, data: dict) -> dict:
        """Minimal compatibility bridge: enable light watchlist alerts from a research report."""
        from .research import owned

        with self.db.connect() as conn:
            report = owned(conn, "research_report", owner, report_id)
        focus = data.get("watch_focus")
        if focus is None:
            items = data.get("watch_items") or data.get("questions") or []
            if isinstance(items, list):
                focus = "；".join(str(x).strip() for x in items if str(x).strip())[:500]
            else:
                focus = ""
        patch: dict = {
            "alert_enabled": data.get("alert_enabled", True),
            "watch_focus": focus,
        }
        for field in ("quiet_start", "quiet_end", "daily_limit", "anomaly_pct_threshold", "volume_ratio_threshold"):
            if field in data and data[field] is not None:
                patch[field] = data[field]
        return self.s.watchlist.update_watch(report["symbol"], patch)

    def tick(self) -> None:
        if monotonic() < self.next_poll or (self.future and not self.future.done()):
            return
        self.next_poll = monotonic() + env_int("COPILOT_WATCH_POLL_SECONDS", 300, minimum=1)
        self.future = self.pool.submit(self.poll)
