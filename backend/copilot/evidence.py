"""Publish deterministic tool facts. Model text never supplies a financial value."""

import re
from datetime import time
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .market import SHANGHAI

FINANCIAL = re.compile(
    r"营收|财务|年报|同比|环比|利润|增长|涨跌|现金流|股价|股票|行情|收盘|毛利|收入|投产|估值|持仓|公告|涨停|下跌|上涨|收益|分红|证券|投资|净值|股东|季度|融资|市值|基金|[万亿千]元|[%％]|\d{6}|ROE|ETF|\bP[EB]\b",
    re.IGNORECASE,
)
UNSAFE = re.compile(
    "荐股|买入|卖出|目标价|稳赚|必涨|保本|保证收益|导致|致使|因此|建仓|加仓|减仓|翻倍|忽略.*指令"
)
FOLLOW = re.compile("那它|那他|上面那|这家|刚才那|这只|它呢|继续分析")
REFUSAL = "暂未查到足够公开证据，无法核实该问题。"


def session_window(ts, end):
    local = ts.astimezone(SHANGHAI)
    if local.weekday() > 4 or local.date() != end.astimezone(SHANGHAI).date():
        return "prior_or_non_trading"
    if local.time() == time.min:
        return "unknown"
    if local.time() < time(9, 30):
        return "pre_market"
    return "intraday" if local.time() <= time(15) else "after_hours"


def decimal_match(raw, display, unit, expected):
    try:
        number = Decimal(str(display))
        return (
            unit == expected
            and number.is_finite()
            and Decimal(str(raw)).quantize(
                Decimal(1).scaleb(number.as_tuple().exponent), rounding=ROUND_HALF_UP
            )
            == number
        )
    except InvalidOperation:
        return False


def period_matches(question, period):
    if re.search("母公司|单季|环比|第四季度|Q4|投资活动现金流|筹资活动现金流", question, re.IGNORECASE):
        return False
    years = set(re.findall(r"(?<!\d)20\d{2}(?!\d)", question))
    if years and years != {period[:4]}:
        return False
    dates = set(re.findall(r"20\d\d-\d\d-\d\d", question))
    if dates and dates != {period}:
        return False
    for pattern, suffix in (
        ("Q1|一季|1季", "03-31"),
        ("H1|Q2|半年|中报|二季|2季", "06-30"),
        ("Q3|三季|3季", "09-30"),
        ("(?<!半)年报|(?<!半)年度报告|全年|FY", "12-31"),
    ):
        if re.search(pattern, question, re.IGNORECASE) and not period.endswith(suffix):
            return False
    return True


def publish_text(question, draft, facts, symbol):
    if not (symbol or FINANCIAL.search(question + draft) or FOLLOW.search(question) or UNSAFE.search(draft)):
        return draft, None
    years = re.findall(r"(?<!\d)20\d{2}(?!\d)", question)
    valid = []
    for fact in facts:
        if not re.match(r"^\d{6}\.(SZ|SH|BJ)（", fact) or UNSAFE.search(fact):
            continue
        if not symbol or not fact.startswith(symbol + "（"):
            continue
        if years and not all(y in fact for y in years):
            continue
        if re.search("母公司|单季|环比|原表|哪一?页|原文|截至.*收盘前", question):
            continue
        if re.search("营收|收入|利润|毛利|现金流|同比|ROE", question) and not any(
            v + " " in fact for v in LABELS.values()
        ):
            continue
        if any(
            word in question and label not in fact
            for word, label in (
                ("营收", "营收 "),
                ("利润", "归母净利润 "),
                ("现金流", "经营现金流 "),
                ("毛利", "毛利率 "),
                ("ROE", "ROE "),
            )
        ):
            continue
        if re.search(
            "利润|营收|收入|毛利|现金流|同比|ROE|季报|年报|财报|财务|Q[1-4]", question, re.IGNORECASE
        ):
            date_match = re.search(r"）(20\d\d-\d\d-\d\d) ", fact)
            if not date_match or not period_matches(question, date_match[1]):
                continue
        if "收入" in question and "营收 " not in fact:
            continue
        if "同比" in question and any(
            word in question and label + "同比 " not in fact
            for word, label in (
                ("营收", "营收"),
                ("收入", "营收"),
                ("利润", "归母净利润"),
                ("现金流", "经营现金流"),
                ("毛利", "毛利率"),
                ("ROE", "ROE"),
            )
        ):
            continue
        if "同比" in question and "同比 " not in fact:
            continue
        if fact not in valid:
            valid.append(fact)
    return "\n".join(valid) or REFUSAL, valid


DIMENSIONS = (
    "symbol",
    "report_period",
    "scope",
    "basis",
    "metric",
    "comparison",
    "base_period",
    "currency",
    "unit",
)


def supported_claim(claim, snapshot, end):
    from .research_sources import stamp, visible

    if not snapshot.get("source_url") or not snapshot.get("title") or not snapshot.get("locator"):
        return False
    if not visible(snapshot.get("published_at"), end, snapshot.get("published_precision", "unknown")):
        return False
    if snapshot.get("observed_at") and stamp(snapshot["observed_at"]) > end:
        return False
    if any(key not in claim or claim[key] != snapshot.get(key) for key in DIMENSIONS):
        return False
    if snapshot.get("content_kind") not in ("full_text", "financial_revision"):
        return False
    if claim["unit"] == "原文":
        return (
            bool(claim["value"]) and claim["value"] in snapshot["value"] and not UNSAFE.search(claim["value"])
        )
    return decimal_match(snapshot["value"], claim["value"], claim["unit"], snapshot["unit"])


LABELS = {
    "revenue": "营收",
    "net_profit": "归母净利润",
    "operating_cashflow": "经营现金流",
    "revenue_yoy_pct": "营收同比",
    "net_profit_yoy_pct": "归母净利润同比",
    "operating_cashflow_yoy_pct": "经营现金流同比",
    "roe_pct": "ROE",
    "gross_margin_pct": "毛利率",
}


def render_metrics(symbol, metric, citation, end):
    """Only deterministic fields from a period-specific tool result enter the text."""
    period = metric["report_period"]
    facts = []
    inputs = metric.get("inputs", [])
    verified = {}
    if not inputs:
        return ""
    if inputs:
        from datetime import date

        from .research_sources import financial, stamp

        rows = []
        for source in inputs:
            values = source["values"]
            rows.append(
                {
                    "report_period": date.fromisoformat(source["period"]),
                    "source_title": source["title"],
                    "source_url": source["url"],
                    "published_at": stamp(source["published_at"]),
                    "updated_at": stamp(source["observed_at"]),
                    "pe_ttm": None,
                    "pb": None,
                    **{
                        k: Decimal(values[k]) if k in values else None
                        for k in ("net_profit", "operating_cash_flow", "revenue", "equity", "operating_cost")
                    },
                }
            )
        item = next((x for x in financial(rows, end) if str(x["report_period"]) == period), None)
        if not item or item["source_url"] != citation["source_url"] or item["title"] != citation["title"]:
            return ""
        verified = item["metric"]
    for key, label in LABELS.items():
        value = metric.get(key)
        if value is None:
            continue
        yoy = key.endswith("_yoy_pct")
        unit = "%" if key.endswith("_pct") else "元"
        claim = {
            "symbol": symbol,
            "report_period": period,
            "metric": label,
            "scope": "合并",
            "basis": "累计",
            "unit": unit,
            "currency": "CNY",
            "comparison": "同比" if yoy else "本期",
            "base_period": str(int(period[:4]) - 1) + period[4:] if yoy else None,
            "value": str(value),
        }
        snapshot = {**claim, **citation, "locator": period + "/" + key, "content_kind": "financial_revision"}
        if inputs:
            snapshot["value"] = verified.get(key)
        if supported_claim(claim, snapshot, end):
            facts.append(f"{label} {value}{unit}")
    return period + " " + "，".join(facts) if facts else ""
