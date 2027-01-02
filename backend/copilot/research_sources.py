"""Time-safe read adapters. Never expose the main agent's toolbox."""

import re
import sys
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from .announcements import Announcements
from .deadline import deadline_monotonic
from .financial_source import REPORT_TYPES
from .financials import Financials, compute_metric, growth_pct, visible_valuation
from .market import SHANGHAI as SH
from .market import quote
from .models import MarketError

MARKET, FINANCE, ANN, NEWS, WEB = TOOLS = (
    "get_market_snapshot",
    "get_financial_metrics",
    "search_announcements",
    "get_market_news",
    "public_web_search",
)


def stamp(x):
    return datetime.fromisoformat(x) if isinstance(x, str) else x


def visible(ts, end, precision=None):
    ts = stamp(ts)
    if not ts or not ts.tzinfo or ts > end or precision == "unknown":
        return False
    if precision == "retrieved_at":
        return True
    local = ts.astimezone(SH)
    return local.date() < end.astimezone(SH).date() or (precision != "date_only" and local.time() != time.min)


def divergent(row, prior):
    if (
        not prior
        or row.get("basis", "cumulative") != prior.get("basis", "cumulative")
        or any(
            x.get("profit_basis", "cumulative") != x.get("cashflow_basis", "cumulative") for x in (row, prior)
        )
        or row["report_period"].replace(year=row["report_period"].year - 1) != prior["report_period"]
    ):
        return False
    a, b = row.get("net_profit"), prior.get("net_profit")
    cash = growth_pct(row.get("operating_cash_flow"), prior.get("operating_cash_flow"))
    return bool(a and b and a > b > 0 and cash is not None and cash < 0)


def needs_original(q):
    return bool(re.search("原表|页码|哪一?页|原文|正文|年报|披露细节", q))


def topic(q):
    if needs_original(q) and not re.search("网页|公开搜索|联网", q):
        return ANN
    if re.search("网页|公开搜索|联网", q):
        return WEB
    if re.search("海外|竞争|产能|境外|风险|应收|回款|存货", q):
        return ANN
    if re.search("股价|行情|成交|收盘|日线", q):
        return MARKET
    if re.search("财务|营收|利润|现金流|ROE|收入|毛利", q):
        return FINANCE
    return ANN


def related(q, item):
    """The provider scopes by issuer. Let reflection judge the relevance of its text."""
    return bool(
        item.get("title") and item.get("source_url") and (item.get("excerpt") or item.get("directory"))
    )


def _web_time(item, end):
    if item.get("published_at") or not item.get("retrieved_at"):
        return item
    retrieved = stamp(item["retrieved_at"])
    if not retrieved.tzinfo:
        retrieved = retrieved.replace(tzinfo=SH)
    return dict(
        item, published_at=min(retrieved.astimezone(SH), end).isoformat(), published_precision="retrieved_at"
    )


class Meter:
    def __init__(self, engine, t):
        self.engine, self.t = engine, t
        self.provider = engine.service.announcements

    def paid(self, fn, inputs):
        n = sum(len(x.encode()) + 16 for x in inputs)
        return self.engine.call(self.t, fn, model_calls=1, tokens=n, cost_usd=Decimal(n) / 1000000)

    def embed(self, texts):
        return self.paid(lambda: self.provider.embeddings.embed(texts), texts)

    def rerank(self, query, documents, top_n):
        return self.paid(
            lambda: self.provider.reranker.rerank(query, documents, top_n),
            [query] * len(documents) + documents,
        )


def financial(rows, end):
    history = {
        x["report_period"]: x
        for x in rows
        if (x["report_period"].month, x["report_period"].day) in REPORT_TYPES
        and any(x[k] is not None for k in ("net_profit", "revenue", "operating_cash_flow"))
        and visible(x["published_at"], end, x.get("published_precision"))
        and x["source_url"]
        and x["source_title"]
    }
    items = []
    for period, x in sorted(history.items(), reverse=True):
        prior = history.get(period.replace(year=period.year - 1))
        metric = compute_metric(visible_valuation(x, end), history)
        metric["divergent"] = divergent(x, prior)
        growth = growth_pct(x["operating_cash_flow"], prior["operating_cash_flow"]) if prior else None
        metric["operating_cashflow_yoy_pct"] = quote(growth)
        metric["inputs"] = [
            {
                "period": str(d),
                "observed_at": str(y["updated_at"]),
                "valuation_date": str(y.get("valuation_date") or ""),
                "values": {
                    k: str(y[k])
                    for k in ("revenue", "net_profit", "operating_cash_flow", "operating_cost", "equity")
                    if y.get(k) is not None
                },
                "title": y["source_title"],
                "url": y["source_url"],
                "published_at": str(y["published_at"]),
            }
            for d, y in history.items()
            if d in (period, period.replace(year=period.year - 1), date(period.year - 1, 12, 31))
        ]
        items.append(
            {
                "title": x["source_title"],
                "source_url": x["source_url"],
                "published_at": x["published_at"],
                "report_period": period,
                "metric": metric,
            }
        )
    return items


def collect(engine, t, r, tool, q, phase, *, steps=0, limit=5):
    if tool not in TOOLS or tool not in r["spec"]["scope"]:
        raise PermissionError(tool)
    s = engine.service
    end = r["as_of"].astimezone(SH)
    sym = r["symbol"]
    listing = s.catalog.get(sym)

    deadline = deadline_monotonic.get()

    def fetch(fn):
        nonlocal steps
        charge, steps = steps, 0

        def request():
            # The budget runner may use its own worker pool after the graph's to_thread hop.
            token = deadline_monotonic.set(deadline)
            try:
                return fn()
            finally:
                deadline_monotonic.reset(token)

        return engine.call(t, request, steps=charge, searches=1)

    watch = r["spec"].get("_watch")
    if watch and q == watch["question"]:
        return [watch["detail"]["evidence"]]
    if tool == WEB:
        from .public_web import web_items

        # web_items checks visibility before returning, so normalize provider rows at its fetch boundary.
        def fetch_pages(fn):
            result = fetch(fn)
            return {**result, "items": [_web_time(page, end) for page in result["items"]]}

        pages = web_items(engine.db, listing, fetch_pages, end, query=q)
        normalized = (_web_time(page, end) for page in pages)
        hits = [p for p in normalized if visible(p.get("published_at"), end, p.get("published_precision"))]
        # Prefer the dated original over a second, undated copy of the same publisher's snippet.
        dated = [p for p in hits if p.get("published_precision") != "retrieved_at"]
        return [
            p
            for p in hits
            if p.get("published_precision") != "retrieved_at"
            or not any(
                d.get("source_domain")
                and d["source_domain"] == p.get("source_domain")
                and d["title"] == p["title"]
                and d.get("excerpt")
                and p.get("excerpt", "").startswith(d["excerpt"])
                for d in dated
            )
        ][:limit]
    if tool == ANN and (needs_original(q) or re.search("公告|披露", q)):
        from .disclosures import original

        return original(engine.db, s, sym, q, end, fetch)

    if tool == MARKET:
        with engine.db.connect() as c:
            cached = c.execute(
                """select trade_date::text,high::text,low::text,close::text,volume from market_bar_cache
             where symbol=%s and adjust='raw' and trade_date<=%s order by trade_date desc limit 30""",
                (sym, end.date() - timedelta(days=int(end.time() < time(15)))),
            ).fetchall()
        data = (
            {"adjust": "raw", "bars": cached[::-1]}
            if cached and end.date() < datetime.now(SH).date()
            else fetch(lambda: s.market.bars(listing, 120, "raw"))
        )
        if data["adjust"] != "raw":
            raise ValueError("unverified adjustment")
        bars = [
            b
            for b in data["bars"]
            if datetime.combine(date.fromisoformat(b["trade_date"]), time(15), SH) <= end
        ][-30:]
        if not bars:
            return []
        volumes = [Decimal(b["volume"]) for b in bars if b["volume"] is not None]
        return [
            {
                "title": sym + " 不复权日线",
                "source_url": f"/api/copilot/market/bars/{sym}?adjust=raw&days=120",
                "published_at": bars[-1]["trade_date"] + "T15:00:00+08:00",
                "bars": bars,
                "high": str(max(Decimal(x["high"]) for x in bars)),
                "low": str(min(Decimal(x["low"]) for x in bars)),
                "mean_volume": str(sum(volumes) / len(volumes)) if volumes else None,
            }
        ]
    if tool == FINANCE:
        with engine.db.connect() as c:
            rows = Financials._stored(c, sym)
        financials = getattr(s, "financials", None)
        if not Financials._fresh(rows) and getattr(financials, "source", None) is not None:
            try:
                rows = fetch(lambda: financials._reports(sym))
            except TimeoutError:
                raise
            except (MarketError, OSError, RuntimeError, ValueError):
                if not rows:
                    return []
        items = financial(rows, end)
        from .evidence import period_matches

        items = [x for x in items if period_matches(q, str(x["report_period"]))]
        fields = {
            "利润": "net_profit",
            "现金流": "operating_cashflow",
            "营收": "revenue",
            "收入": "revenue",
            "ROE": "roe_pct",
            "毛利": "gross_margin_pct",
        }
        required = {k for word, k in fields.items() if word in q}
        if "同比" in q:
            if not required or required & {"gross_margin_pct", "roe_pct"}:
                return []
            if "net_profit" in required:
                required.add("net_profit_yoy_pct")
            if "revenue" in required:
                required.add("revenue_yoy_pct")
            if "operating_cashflow" in required:
                required.add("operating_cashflow_yoy_pct")
        return [item for item in items if all(item["metric"].get(k) is not None for k in required)][:4]
    if tool == NEWS:
        if not s.market_news.source:
            return []
        rows = fetch(lambda: s.market_news.source.fetch(sys.maxsize, query=listing.name))["items"]
        items = [
            dict(x, excerpt=x["summary"], source_category="media_news", content_kind="media_summary")
            for x in rows
            if listing.name in x["title"] + x["summary"] or sym[:6] in x["title"] + x["summary"]
        ]
    else:
        a = s.announcements
        meter = Meter(engine, t)
        local = Announcements(engine.db, meter if a.embeddings else None, meter if a.reranker else None)
        items = local.search(
            sym,
            listing.name if a.embeddings or a.reranker else q,
            10,
            until=end + timedelta(microseconds=1),
            exclude_instant=end.replace(hour=0, minute=0, second=0, microsecond=0),
        )["items"]
        if a.sync_source and not any(related(q, x) for x in items):
            raw = fetch(lambda: a.sync_source.fetch(sym, "stock", 60, end_date=end.date().isoformat()))
            items.extend(
                dict(asdict(x), excerpt=x.content_markdown)
                for x in raw
                if not (x.metadata or {}).get("media")
                and not re.search("东财|东方财富|财联社", x.source_name)
            )
    result = []
    for x in items:
        if (
            not visible(x["published_at"], end, x.get("published_precision"))
            or not x.get("source_url")
            or not x.get("title")
        ):
            continue
        if tool == ANN and x.get("content_kind") in (
            "legacy_unverified",
            "media_summary",
            "directory_placeholder",
        ):
            continue
        x["directory"] = "来源：巨潮资讯网法定信息披露" in x.get("excerpt", "")
        if related(q, x):
            result.append(x)
    return result[:limit]
