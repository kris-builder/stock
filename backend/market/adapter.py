from abc import ABC, abstractmethod
from datetime import date
from typing import Protocol

from .models import Adjustment, Bar, MarketBatch, MarketError

CN_ETF_SYMBOLS = (
    "510300.SH", "510050.SH", "510500.SH", "510330.SH", "512100.SH",
    "588000.SH", "588080.SH", "512880.SH", "512000.SH", "512690.SH",
    "512480.SH", "515030.SH", "518880.SH", "513050.SH", "513100.SH",
    "513500.SH", "159915.SZ", "159919.SZ", "159949.SZ", "159869.SZ",
)


class MarketDataSource(Protocol):
    name: str

    def load(self, symbols: list[str], start: date, end: date) -> MarketBatch: ...


class MarketAdapter(ABC):
    market: str
    default_symbols: tuple[str, ...]

    @abstractmethod
    def load(self, symbols: list[str], start: date, end: date) -> MarketBatch: ...


class ChinaEtfAdapter(MarketAdapter):
    market = "CN_ETF"
    default_symbols = CN_ETF_SYMBOLS

    def __init__(self, primary: MarketDataSource, fallback: MarketDataSource):
        self.sources = (primary, fallback)

    def load(self, symbols: list[str], start: date, end: date) -> MarketBatch:
        outages = []
        for source in self.sources:
            try:
                return source.load(symbols, start, end)
            except (OSError, ValueError, RuntimeError) as exc:
                outages.append({"source": source.name, "reason": type(exc).__name__})
        raise MarketError(502, "UPSTREAM_DATA_ERROR", "Market data sources are unavailable", outages)


class SupplyDailyBars(ABC):
    """Normalize a provider with separate calendar and daily history calls."""

    name: str

    @abstractmethod
    def trading_days(self, start: date, end: date) -> list[date]: ...

    @abstractmethod
    def bars(self, symbol: str, start: date, end: date, adjust: Adjustment) -> list[Bar]: ...

    def load(self, symbols: list[str], start: date, end: date) -> MarketBatch:
        calendar = self.trading_days(
            date.fromordinal(max(start.toordinal() - 14, date.min.toordinal())),
            date.fromordinal(min(end.toordinal() + 14, date.max.toordinal())),
        )
        bars = {
            symbol: {
                "qfq": self.bars(symbol, start, end, "qfq"),
                "raw": self.bars(symbol, start, end, "raw"),
            }
            for symbol in symbols
        }
        return MarketBatch(self.name, calendar, bars)


class UnitedStatesAdapter(MarketAdapter):
    market = "US"
    default_symbols = ()

    def load(self, symbols: list[str], start: date, end: date) -> MarketBatch:
        raise MarketError(501, "MARKET_NOT_IMPLEMENTED", "US market data is not implemented")
