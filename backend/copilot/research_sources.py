"""Time-safe read adapters. Never expose the main agent's toolbox."""

import re
import sys
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from .announcements import Announcements
from .financial_source import REPORT_TYPES
from .financials import compute_metric, growth_pct
from .market import SHANGHAI as SH
from .market import quote

MARKET, FINANCE, ANN, NEWS = TOOLS = (
    "get_market_snapshot",
    "get_financial_metrics",
    "search_announcements",
    "get_market_news",
)
FOLLOW = "应收账款、存货与回款变化能否解释利润与经营现金流背离"


def stamp(x):
    return datetime.fromisoformat(x) if isinstance(x, str) else x


def visible(ts, end, precision=None):
    ts = stamp(ts)
    if not ts or not ts.tzinfo or ts > end or precision == "unknown":
        return False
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


def topic(q):
    if re.search("海外|竞争|产能|境外|风险|应收|回款|存货", q):
        return ANN
    if re.search("股价|行情|成交|收盘|日线", q):
        return MARKET
    if re.search("财务|营收|利润|现金流|ROE|收入|毛利", q):
        return FINANCE
    return ANN


def related(q, item):
    if item.get("directory"):
        return bool(re.search("公告|披露", q)) and q in ("公告", "重大披露", "披露")
    text = item.get("excerpt", "")
    if not text:
        return False
    if "巨潮资讯网法定信息披露" in text:
        return q in ("公告", "重大披露", "披露")
    if q == FOLLOW:
        return bool(re.search("应收|存货|回款", text))
    if "海外" in q or "境外" in q:
        return bool(
            re.search("海外|境外|国外|出海|欧洲|北美", text)
            and ("产能" not in q or re.search("产能|工厂|投产", text))
            and ("风险" not in q or re.search("风险|延期|推迟|压力|关税|延误|下滑|停产", text))
        )
    return any(q[i : i + 2] in text for i in range(max(1, len(q) - 1)))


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


def financial(rows, end, historical):
    history = {
        x["report_period"]: x
        for x in rows
        if (x["report_period"].month, x["report_period"].day) in REPORT_TYPES
        and any(x[k] is not None for k in ("net_profit", "revenue", "operating_cash_flow"))
        and visible(x["published_at"], end, x.get("published_precision"))
        and x["source_url"]
        and x["source_title"]
        and (not historical or x["updated_at"] <= end)
    }
    items = []
    for period, x in sorted(history.items(), reverse=True):
        prior = history.get(period.replace(year=period.year - 1))
        metric = compute_metric(x, history)
        metric["divergent"] = divergent(x, prior)
        growth = growth_pct(x["operating_cash_flow"], prior["operating_cash_flow"]) if prior else None
        metric["operating_cashflow_yoy_pct"] = quote(growth)
        metric["inputs"] = [
            {
                "period": str(d),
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
    return items[:4]


def collect(engine, t, r, tool, q, phase, *, steps=0):
    if tool not in TOOLS or tool not in r["spec"]["scope"]:
        raise PermissionError(tool)
    s = engine.service
    end = r["as_of"].astimezone(SH)
    sym = r["symbol"]
    listing = s.catalog.get(sym)

    def fetch(fn):
        return engine.call(t, fn, steps=steps, searches=1)

    if tool == MARKET:
        data = fetch(lambda: s.market.bars(listing, 120, "raw"))
        if data["adjust"] != "raw":
            raise ValueError("unverified adjustment")
        bars = [
            b
            for b in data["bars"]
            if datetime.combine(date.fromisoformat(b["trade_date"]), time(15), SH) <= end
        ][-30:]
        if not bars:
            return []
        return [
            {
                "title": sym + " 不复权日线",
                "source_url": f"/api/copilot/market/bars/{sym}?adjust=raw&days=120",
                "published_at": bars[-1]["trade_date"] + "T15:00:00+08:00",
                "bars": bars,
                "high": str(max(Decimal(x["high"]) for x in bars)),
                "low": str(min(Decimal(x["low"]) for x in bars)),
                "mean_volume": str(sum(Decimal(x["volume"]) for x in bars) / len(bars)),
            }
        ]
    if tool == FINANCE:
        if r["spec"]["historical"]:
            with engine.db.connect() as c:
                rows = s.financials._stored(c, sym)
        else:
            rows = fetch(lambda: s.financials._reports(sym))
        items = financial(rows, end, r["spec"]["historical"])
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
            if "net_profit" in required:
                required.add("net_profit_yoy_pct")
            if "revenue" in required:
                required.add("revenue_yoy_pct")
            if "operating_cashflow" in required:
                required.add("operating_cashflow_yoy_pct")
        return [item for item in items if all(item["metric"].get(k) is not None for k in required)]
    query = q + (" 风险 下滑 延期 反证" if phase == "counter_evidence" else "")
    if tool == NEWS:
        if not s.market_news.source:
            return []
        rows = fetch(
            lambda: s.market_news.source.fetch(
                sys.maxsize,
                query=listing.name
                + (" 海外" if "海外" in q else "")
                + (" 风险" if phase == "counter_evidence" else ""),
            )
        )["items"]
        items = [
            dict(x, excerpt=x["summary"])
            for x in rows
            if listing.name in x["title"] + x["summary"] or sym[:6] in x["title"] + x["summary"]
        ]
    else:
        a = s.announcements
        meter = Meter(engine, t)
        local = Announcements(engine.db, meter if a.embeddings else None, meter if a.reranker else None)
        items = local.search(
            sym,
            query,
            10,
            until=end + timedelta(microseconds=1),
            exclude_instant=end.replace(hour=0, minute=0, second=0, microsecond=0),
        )["items"]
        if a.sync_source and not any(related(q, x) for x in items):
            raw = fetch(lambda: a.sync_source.fetch(sym, "stock", 60, end_date=end.date().isoformat()))
            items.extend(dict(asdict(x), excerpt=x.content_markdown) for x in raw)
    result = []
    for x in items:
        if (
            not visible(x["published_at"], end, x.get("published_precision"))
            or not x.get("source_url")
            or not x.get("title")
        ):
            continue
        x["directory"] = "来源：巨潮资讯网法定信息披露" in x.get("excerpt", "")
        if related(q, x):
            result.append(x)
    if phase == "counter_evidence":
        result = [x for x in result if re.search("风险|下滑|延期|否认|下降|压力|不及|减少", x["excerpt"])]
    return result[:5]
