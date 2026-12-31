import logging
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from redis import Redis
from redis.exceptions import LockNotOwnedError

from backend.copilot.models import MarketError

from .catalog import SymbolCatalog, infer_asset_type
from .db import CopilotDatabase
from .deadline import remaining
from .financial_source import REPORT_TYPES, FinancialSource
from .market import SHANGHAI, quote
from .sources import SourceFailure

logger = logging.getLogger(__name__)

UPSERT = """
    INSERT INTO financial_metric_snapshot (
        symbol, report_period, revenue, net_profit, operating_cost, equity, operating_cash_flow,
        pe_ttm, pb, source_name, source_title, source_url, published_at, valuation_date
    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (symbol, report_period) DO UPDATE SET
        revenue = EXCLUDED.revenue, net_profit = EXCLUDED.net_profit,
        operating_cost = EXCLUDED.operating_cost, equity = EXCLUDED.equity,
        operating_cash_flow = EXCLUDED.operating_cash_flow, pe_ttm = EXCLUDED.pe_ttm, pb = EXCLUDED.pb,
        roe = NULL, source_name = EXCLUDED.source_name, source_title = EXCLUDED.source_title,
        source_url = EXCLUDED.source_url, published_at = EXCLUDED.published_at, valuation_date=EXCLUDED.valuation_date, updated_at = now()
"""


def pct(numerator: Decimal | None, denominator: Decimal | None) -> Decimal | None:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator * 100 / denominator


def growth_pct(value: Decimal | None, prior: Decimal | None) -> Decimal | None:
    if value is None or prior is None or prior == 0:
        return None
    return pct(value - prior, abs(prior))


PREVIOUS_QUARTER = {(3, 31): (12, 31), (6, 30): (3, 31), (9, 30): (6, 30), (12, 31): (9, 30)}


def previous_quarter(period: date) -> date:
    month, day = PREVIOUS_QUARTER[(period.month, period.day)]
    year = period.year - 1 if period.month == 3 else period.year
    return date(year, month, day)


def quarter_profit(period: date, history: dict[date, dict]) -> Decimal | None:
    cumulative = history.get(period, {}).get("net_profit")
    if cumulative is None or period.month == 3:
        return cumulative
    previous = history.get(previous_quarter(period), {}).get("net_profit")
    return cumulative - previous if previous is not None else None


def visible_valuation(row: dict, end: datetime) -> dict:
    day = row.get("valuation_date")
    if day and datetime.combine(day, time(15), SHANGHAI) <= end.astimezone(SHANGHAI):
        return row
    return dict(row, pe_ttm=None, pb=None)


def compute_metric(row: dict, history: dict[date, dict]) -> dict:
    period = row["report_period"]
    prior = history.get(period.replace(year=period.year - 1), {})
    opening = history.get(date(period.year - 1, 12, 31), {}).get("equity")
    revenue, cost = row["revenue"], row["operating_cost"]
    profit, equity = row["net_profit"], row["equity"]
    average_equity = (opening + equity) / 2 if opening is not None and equity is not None else None
    gross_profit = revenue - cost if revenue is not None and cost is not None else None
    return {
        "report_period": period.isoformat(),
        "report_type": REPORT_TYPES[(period.month, period.day)],
        "revenue": quote(revenue),
        "revenue_yoy_pct": quote(growth_pct(revenue, prior.get("revenue"))),
        "net_profit": quote(profit),
        "net_profit_yoy_pct": quote(growth_pct(profit, prior.get("net_profit"))),
        "roe_pct": quote(pct(profit, average_equity)),
        "gross_margin_pct": quote(pct(gross_profit, revenue)),
        "operating_cashflow": quote(row["operating_cash_flow"]),
        "pe_ttm": quote(row["pe_ttm"]),
        "pb": quote(row["pb"]),
    }


class Financials:
    def __init__(
        self, database: CopilotDatabase, catalog: SymbolCatalog, cache_redis: Redis, lock_redis: Redis,
        source: FinancialSource,
    ):
        self.database = database
        self.catalog = catalog
        self.cache_redis = cache_redis
        self.lock_redis = lock_redis
        self.source = source

    def read(self, symbol: str, periods: int, *, verify=False):
        listing = self.catalog.get(symbol)
        asset_type = listing.asset_type if listing else infer_asset_type(symbol)
        rows = self._reports(symbol) if asset_type == "stock" else []
        end = datetime.now(SHANGHAI)
        rows = [
            visible_valuation(row, end) for row in rows
            if (row["report_period"].month, row["report_period"].day) in REPORT_TYPES
            and any(row[field] is not None for field in ("revenue", "net_profit", "operating_cash_flow"))
        ]
        history = {row["report_period"]: row for row in rows}
        latest = rows[0] if rows else None
        response = {
            "status": "OK" if latest else "NO_EVIDENCE",
            "symbol": symbol,
            "name": listing.name if listing else symbol,
            "as_of": latest["report_period"].isoformat() if latest else None,
            "source": latest["source_name"] if latest else None,
            "metrics": [compute_metric(row, history) for row in rows[:periods]],
            "computed_by": "deterministic_python",
        }
        if verify and latest:
            from .research_sources import financial
            verified = financial(rows, end)
            if verified and verified[0]["report_period"]==latest["report_period"]:
                response["verified_metric"]=verified[0]["metric"]
        if latest:
            period = latest["report_period"]
            latest = {
                **latest,
                "net_margin_pct": pct(latest["net_profit"], latest["revenue"]),
                "net_profit_qoq_pct": growth_pct(
                    quarter_profit(period, history), quarter_profit(previous_quarter(period), history),
                ),
            }
        return response, latest

    def _reports(self, symbol: str):
        with self.database.connect() as conn:
            rows = self._stored(conn, symbol)
        if self._fresh(rows):
            return rows

        key = f"financials:empty:{symbol}"
        if self.cache_redis.exists(key):
            return rows
        lock_key = f"lock:sync:financials:{symbol}"
        lock = self.lock_redis.lock(lock_key, timeout=45, blocking_timeout=remaining(35))
        if not lock.acquire():
            if rows:
                return rows
            raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "Financial reports are syncing")
        try:
            with self.database.connect(autocommit=True) as conn:
                conn.execute("select set_config('statement_timeout',%s,false)",(str(max(1,int(remaining(35)*1000))),))
                conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (lock_key,))
                rows = self._stored(conn, symbol)
                if self._fresh(rows) or self.cache_redis.exists(key):
                    return rows
                try:
                    reports = self.source.reports(symbol)
                except SourceFailure as exc:
                    if rows:
                        return rows
                    if exc.limited:
                        raise MarketError(429, "UPSTREAM_RATE_LIMITED", "Financial data provider is rate limited") from exc
                    raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "Financial data provider is unavailable") from exc
                if not reports:
                    self.cache_redis.set(key, "1", ex=300)
                    return rows

                with conn.transaction(), conn.cursor() as cursor:
                    cursor.executemany(UPSERT, [
                        (symbol, report.report_period.isoformat(), report.revenue, report.net_profit,
                         report.operating_cost, report.equity, report.operating_cash_flow, report.pe_ttm,
                         report.pb, report.source_name, report.source_title, report.source_url, report.published_at, report.valuation_date)
                        for report in reports
                    ])
                return self._stored(conn, symbol)
        finally:
            try:
                lock.release()
            except LockNotOwnedError:
                logger.warning("Financial report sync lock expired for %s", symbol)

    @staticmethod
    def _fresh(rows) -> bool:
        return bool(rows and max(row["updated_at"] for row in rows) > datetime.now(UTC) - timedelta(days=1))

    @staticmethod
    def _stored(conn, symbol: str) -> list[dict]:
        return conn.execute("""
            SELECT * FROM financial_metric_snapshot WHERE symbol = %s ORDER BY report_period DESC
        """, (symbol,)).fetchall()
