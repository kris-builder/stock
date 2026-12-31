from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

Adjustment = Literal["qfq", "raw"]


@dataclass(frozen=True)
class Bar:
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int | None
    amount: Decimal | None
    pct_chg: Decimal | None
    upper_limit: Decimal | None = None
    lower_limit: Decimal | None = None
    is_suspended: bool | None = None


@dataclass(frozen=True)
class MarketBatch:
    source: str
    calendar: list[date]
    bars: dict[str, dict[Adjustment, list[Bar]]]


class MarketError(Exception):
    def __init__(self, status: int, code: str, message: str, details: list[dict] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details or []
