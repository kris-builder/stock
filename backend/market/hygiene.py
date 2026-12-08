from datetime import date
from decimal import Decimal

from .models import Adjustment, Bar, MarketBatch, MarketError

# Above the ordinary CN ETF daily price bands, with room for rounding.
MAX_QFQ_JUMP = Decimal("0.30")
MIN_PRICE = Decimal("0.00000001")
MAX_PRICE = Decimal("1000000000000")


def validate_batch(
    batch: MarketBatch,
    start: date,
    end: date,
    boundary_closes: dict[tuple[str, date], Decimal],
) -> None:
    expected = {day for day in batch.calendar if start <= day <= end}
    problems = []
    previous = max((day for day in batch.calendar if day < start), default=None)
    following = min((day for day in batch.calendar if day > end), default=None)

    for symbol, series in batch.bars.items():
        for adjust, bars in series.items():
            problems.extend(validate_series(
                symbol, adjust, bars, expected,
                boundary_closes.get((symbol, previous)),
                boundary_closes.get((symbol, following)),
            ))
    if problems:
        raise MarketError(422, "DATA_QUALITY_VIOLATION", "Market batch failed data quality checks", problems)


def validate_series(
    symbol: str,
    adjust: Adjustment,
    bars: list[Bar],
    expected: set[date],
    previous_close: Decimal | None,
    next_close: Decimal | None,
) -> list[dict]:
    problems = []
    seen = set()
    previous = previous_close

    def issue(code: str, dates: list[date]) -> None:
        problems.append({
            "code": code, "symbol": symbol, "adjust": adjust,
            "trade_dates": [str(day) for day in dates],
        })

    for bar in sorted(bars, key=lambda row: row.trade_date):
        if bar.trade_date in seen:
            issue("DUPLICATE_TRADING_DAY", [bar.trade_date])
            continue
        seen.add(bar.trade_date)
        prices = (bar.open, bar.high, bar.low, bar.close)
        if (
            not all(price.is_finite() and MIN_PRICE <= price < MAX_PRICE for price in prices)
            or not bar.high >= max(bar.open, bar.close) >= min(bar.open, bar.close) >= bar.low
        ):
            issue("INVALID_OHLC", [bar.trade_date])
            previous = None
            continue
        if adjust == "qfq" and jump(previous, bar.close):
            issue("ADJUSTMENT_JUMP", [bar.trade_date])
        previous = bar.close

    if adjust == "qfq" and seen and seen == expected and next_close is not None and jump(previous, next_close):
        issue("ADJUSTMENT_JUMP", [max(seen)])
    if missing := expected - seen:
        issue("MISSING_TRADING_DAYS", sorted(missing))
    if unexpected := seen - expected:
        issue("UNEXPECTED_TRADING_DAYS", sorted(unexpected))
    return problems


def jump(previous: Decimal | None, current: Decimal) -> bool:
    return previous is not None and abs(current - previous) > previous * MAX_QFQ_JUMP
