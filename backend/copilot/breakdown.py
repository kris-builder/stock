import json
import logging
from datetime import datetime, time, timedelta

import httpx

from backend.copilot.llm_provider import LLMProvider, OpenAICompatibleProvider

from .announcements import Announcements
from .deadline import remaining, timeout_for
from .financials import Financials, pct
from .market import SHANGHAI, quote

logger = logging.getLogger(__name__)
DISCLAIMER = "仅供个人投研辅助，不构成任何买卖建议或收益承诺。"
CITATION_FIELDS = ("title", "published_at", "source_name", "source_url")
REPORT_TITLES = {
    "Q1": ("一季度报告", "第一季度报告", "一季报"),
    "H1": ("半年度报告", "半年度财报", "半年报"),
    "Q3": ("三季度报告", "第三季度报告", "三季报"),
    "FY": ("年度报告", "年度财报", "年报"),
}


def select_summary(choices: list[str], llm: LLMProvider | None) -> str:
    # The model can choose emphasis. Every visible word and number comes from Python.
    try:
        if llm is not None or OpenAICompatibleProvider.is_configured():
            with httpx.Client(timeout=remaining(timeout_for("external"))) as client:
                provider = llm if llm is not None else OpenAICompatibleProvider(client, max_tokens=4096)
                completion = provider.complete(
                    None,
                    system="从给定事实中挑选最值得关注的一项。仅返回其零起始索引，不要改写或计算。",
                    user=json.dumps(choices, ensure_ascii=False),
                )
            answer = completion.content.strip()
            if answer in {str(index) for index in range(len(choices))}:
                return choices[int(answer)]
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Breakdown narrative selection unavailable (%s)", type(exc).__name__)
    return choices[0]


class FinancialBreakdown:
    def __init__(self, financials: Financials, announcements: Announcements, llm: LLMProvider | None):
        self.financials = financials
        self.announcements = announcements
        self.llm = llm

    def read(self, symbol: str) -> dict:
        report, latest = self.financials.read(symbol, 4)
        metrics = report["metrics"]
        beats = []
        risks = []
        citations = []
        published_at = latest["published_at"] if latest else None
        has_source = bool(latest and published_at and latest["source_url"] and latest["source_title"])
        if latest is None:
            summary = "暂未查到可用于财报拆解的结构化数据。"
        elif not has_source:
            summary = "财务快照缺少完整的出处或发布日期，暂无法据此给出解读。"
        else:
            metric = metrics[0]
            period = latest["report_period"]
            summary = f"已查到截至 {period.isoformat()} 的财报。"
            margin = latest["net_margin_pct"]
            if margin is not None:
                summary += f"归母净利率为 {quote(margin)}%。"
            for field, label in (("revenue_yoy_pct", "营业收入"), ("net_profit_yoy_pct", "归母净利润")):
                value = metric[field]
                if value and value not in ("0.00", "-0.00"):
                    if value.startswith("-"):
                        risks.append(f"截至 {period.isoformat()}，{label}同比下降 {value[1:]}%。")
                    else:
                        beats.append(f"截至 {period.isoformat()}，{label}同比增长 {value}%。")
            qoq = quote(latest["net_profit_qoq_pct"])
            if qoq is not None and qoq not in ("0.00", "-0.00"):
                if qoq.startswith("-"):
                    risks.append(f"截至 {period.isoformat()}，单季归母净利润环比下降 {qoq[1:]}%。")
                else:
                    beats.append(f"截至 {period.isoformat()}，单季归母净利润环比增长 {qoq}%。")
            cash_profit_ratio = pct(latest["operating_cash_flow"], latest["net_profit"])
            if cash_profit_ratio is not None and cash_profit_ratio < 100:
                risks.append(
                    f"截至 {period.isoformat()}，归母净利润为 {metric['net_profit']} 元，"
                    f"经营活动现金流净额为 {metric['operating_cashflow']} 元，"
                    f"现金流相当于归母净利润的 {quote(cash_profit_ratio)}%。"
                )
            facts = beats + risks
            if facts:
                summary += select_summary(facts, self.llm)
            citations.append({
                "title": latest["source_title"],
                "published_at": published_at.astimezone(SHANGHAI).date().isoformat(),
                "source_name": latest["source_name"],
                "source_url": latest["source_url"],
            })

        since = datetime.combine(latest["report_period"], time.min, SHANGHAI) if latest else None
        search = self.announcements.search(
            symbol, "财报 年度报告 半年度报告 季度报告 营业收入 净利润 现金流", 5,
            since=since, until=(published_at + timedelta(days=31)) if published_at else None,
            title_terms=REPORT_TITLES[metrics[0]["report_type"]] if metrics else (),
        )
        for item in search["items"]:
            citation = {field: item[field] for field in CITATION_FIELDS}
            citation["published_at"] = datetime.fromisoformat(
                item["published_at"],
            ).astimezone(SHANGHAI).date().isoformat()
            if citation not in citations:
                citations.append(citation)

        return {
            "status": "OK" if has_source else "NO_EVIDENCE",
            "symbol": symbol,
            "name": report["name"],
            "summary": summary,
            "beats": beats,
            "risks": risks,
            "metrics": metrics,
            "citations": citations,
            "disclaimer": DISCLAIMER,
        }
