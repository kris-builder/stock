
import json
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol

from backend.copilot.models import Adjustment, Bar, MarketError
from backend.copilot.baostock_source import BaostockSource, number, optional_number

from .deadline import remaining

AssetType = Literal["stock", "etf"]
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Listing:
    symbol: str
    name: str
    asset_type: AssetType
    industry: str | None = None
    initials: str = ""


class CatalogSource(Protocol):
    def listings(self) -> list[Listing]: ...


class BarSource(Protocol):
    def bars(
        self, symbol: str, asset_type: AssetType, start: date, end: date, adjust: Adjustment,
    ) -> list[Bar]: ...


class SourceFailure(RuntimeError):
    def __init__(self, source: str, reason: str, *, limited: bool = False):
        super().__init__(f"{source}: {reason}")
        self.limited = limited


def akshare_request(action: str, timeout: int, **params):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "backend.copilot.akshare_worker"],
            input=json.dumps({"action": action, **params}),
            text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, timeout=remaining(timeout), check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise SourceFailure("AKShare", "request timed out") from exc
    except subprocess.CalledProcessError as exc:
        raise SourceFailure("AKShare", "provider request failed", limited=exc.returncode == 29) from exc
    return json.loads(result.stdout)


class AKShareCatalog:
    def listings(self) -> list[Listing]:
        return [Listing(**row) for row in akshare_request("catalog", 55)]


class AKShareBars:
    def bars(self, symbol, asset_type, start, end, adjust) -> list[Bar]:
        records = akshare_request(
            "bars", 20, symbol=symbol, asset_type=asset_type,
            start=start.strftime("%Y%m%d"), end=end.strftime("%Y%m%d"),
            adjust="qfq" if adjust == "qfq" else "",
        )
        bars = []
        for row in records:
            lots = optional_number(row["成交量"])
            bars.append(Bar(
                trade_date=date.fromisoformat(row["日期"]),
                open=number(row["开盘"]), high=number(row["最高"]),
                low=number(row["最低"]), close=number(row["收盘"]),
                volume=int(lots * 100) if lots is not None else None,
                amount=optional_number(row["成交额"]), pct_chg=optional_number(row["涨跌幅"]),
            ))
        return bars


class BaostockBars:
    def bars(self, symbol, asset_type, start, end, adjust) -> list[Bar]:
        batch = BaostockSource().load([symbol], start, end)
        return batch.bars[symbol][adjust]


def load_bars(
    sources: tuple[BarSource, ...], symbol: str, asset_type: AssetType,
    start: date, end: date, adjust: Adjustment, *,
    min_bars: int, latest_day: date | None,
) -> list[Bar]:
    limited = False
    for provider in sources:
        try:
            rows = provider.bars(symbol, asset_type, start, end, adjust)
            bars = {
                row.trade_date: row for row in rows
                if start <= row.trade_date <= end
                and not row.is_suspended
                and all(value.is_finite() for value in (row.open, row.high, row.low, row.close))
            }
            if bars and len(bars) >= min_bars and (latest_day is None or max(bars) >= latest_day):
                return [bars[day] for day in sorted(bars)]
            logger.warning("%s returned missing or older bars for %s", type(provider).__name__, symbol)
        except Exception as exc:
            logger.debug("Provider failed",exc_info=True)
            limited |= isinstance(exc, SourceFailure) and exc.limited
            logger.warning("%s could not load bars for %s (%s)", type(provider).__name__, symbol, exc)
    if limited:
        raise MarketError(429, "UPSTREAM_RATE_LIMITED", "Market data provider rate limited the request")
    raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "No market data provider returned usable bars")
