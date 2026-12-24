from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol

from .market import SHANGHAI
from .sources import SourceFailure, akshare_request

REPORT_TYPES = {(3, 31): "Q1", (6, 30): "H1", (9, 30): "Q3", (12, 31): "FY"}


@dataclass(frozen=True)
class FinancialReport:
    report_period: date
    revenue: Decimal | None
    net_profit: Decimal | None
    operating_cost: Decimal | None
    equity: Decimal | None
    operating_cash_flow: Decimal | None
    pe_ttm: Decimal | None
    pb: Decimal | None
    source_name: str
    source_title: str
    source_url: str
    published_at: datetime | None
    valuation_date: date | None = None


class FinancialSource(Protocol):
    def reports(self, symbol: str) -> list[FinancialReport]: ...


def decimal_or_none(value) -> Decimal | None:
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() else None


def parse_day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


class AKShareFinancials:
    def reports(self, symbol: str) -> list[FinancialReport]:
        code, exchange = symbol.split(".")
        payload = akshare_request("financials", 30, ticker=exchange.lower() + code)
        if not payload["income"]:
            return []
        balance = {parse_day(row.get("报告日")): row for row in payload["balance"]}
        cashflow = {parse_day(row.get("报告日")): row for row in payload["cashflow"]}
        try:
            prices = akshare_request("valuation", 8, ticker=exchange.lower() + code)
        except SourceFailure:
            prices = []
        valuations = sorted(
            (day, index, row)
            for index, row in enumerate(prices)
            if (day := parse_day(row.get("数据日期"))) is not None
        )

        reports = []
        for income in payload["income"]:
            period = parse_day(income.get("报告日"))
            revenue = decimal_or_none(income.get("营业收入"))
            profit = decimal_or_none(income.get("归属于母公司所有者的净利润"))
            if period is None or (revenue is None and profit is None):
                continue
            published = parse_day(income.get("公告日期"))
            report_type = REPORT_TYPES.get((period.month, period.day))
            if report_type is None:
                continue
            # Use the last trading observation at report-period end, without looking ahead.
            valuation = next((row for day, _, row in reversed(valuations) if day <= period), {})
            reports.append(FinancialReport(
                report_period=period,
                revenue=revenue,
                net_profit=profit,
                operating_cost=decimal_or_none(income.get("营业成本")),
                equity=decimal_or_none(balance.get(period, {}).get("归属于母公司股东权益合计")),
                operating_cash_flow=decimal_or_none(cashflow.get(period, {}).get("经营活动产生的现金流量净额")),
                pe_ttm=decimal_or_none(valuation.get("PE(TTM)")),
                valuation_date=parse_day(valuation.get("数据日期")),
                pb=decimal_or_none(valuation.get("市净率")),
                source_name="akshare_financial_abstract",
                source_title=f"新浪财经 {symbol} {period.isoformat()} 财务报表",
                source_url=f"https://vip.stock.finance.sina.com.cn/corp/go.php/vFD_FinanceSummary/stockid/{code}.phtml",
                published_at=datetime.combine(published, datetime.min.time(), SHANGHAI) if published else None,
            ))
        return reports
