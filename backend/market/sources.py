import json
import os
import subprocess
import sys
from datetime import date
from decimal import Decimal, InvalidOperation

from .adapter import SupplyDailyBars
from .models import Adjustment, Bar, MarketBatch


def number(value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return Decimal("NaN")


def optional_number(value: object) -> Decimal | None:
    result = number(value)
    return result if result.is_finite() else None


class AKShareSource(SupplyDailyBars):
    name = "akshare"

    def trading_days(self, start: date, end: date) -> list[date]:
        import akshare

        days = akshare.calendar_trade_date_hist_sina()["trade_date"].tolist()
        if not days:
            raise ValueError("AKShare trading calendar is empty")
        return [day for day in days if start <= day <= end]

    def bars(self, symbol: str, start: date, end: date, adjust: Adjustment) -> list[Bar]:
        import akshare

        frame = akshare.fund_etf_hist_em(
            symbol=symbol.split(".")[0],
            start_date=start.isoformat().replace("-", ""),
            end_date=end.isoformat().replace("-", ""),
            adjust="qfq" if adjust == "qfq" else "",
        )
        rows = []
        for row in frame.to_dict("records"):
            lots = optional_number(row["成交量"])
            volume = int(lots * 100) if lots is not None else None
            rows.append(Bar(
                trade_date=date.fromisoformat(str(row["日期"])),
                open=number(row["开盘"]), high=number(row["最高"]),
                low=number(row["最低"]), close=number(row["收盘"]),
                volume=volume, amount=optional_number(row["成交额"]),
                pct_chg=optional_number(row["涨跌幅"]),
                is_suspended=volume == 0 if volume is not None else None,
            ))
        return rows

    def load(self, symbols: list[str], start: date, end: date) -> MarketBatch:
        from akshare.exceptions import AkshareException

        try:
            return super().load(symbols, start, end)
        except (AkshareException, KeyError, IndexError, TypeError) as exc:
            raise ValueError("AKShare request or response failed") from exc


class BaostockSource:
    name = "baostock"

    def load(self, symbols: list[str], start: date, end: date) -> MarketBatch:
        # The SDK uses a shared socket without a receive timeout. One child owns
        # the session and can be terminated if the server stops responding.
        try:
            from backend.copilot.deadline import remaining
            result = subprocess.run(
                [sys.executable, "-m", "backend.market.baostock_worker"],
                input=json.dumps({"symbols": symbols, "start": str(start), "end": str(end)}),
                text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                capture_output=True, timeout=remaining(60), check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
            raise RuntimeError("Baostock session failed") from exc

        payload = json.loads(result.stdout)
        return MarketBatch(
            self.name,
            [date.fromisoformat(day) for day in payload["calendar"]],
            {
                symbol: {adjust: [self._bar(row) for row in rows] for adjust, rows in series.items()}
                for symbol, series in payload["bars"].items()
            },
        )

    @staticmethod
    def _bar(row: list[str]) -> Bar:
        day, open_, high, low, close, volume, amount, pct_chg, status = row
        return Bar(
            date.fromisoformat(day),
            number(open_), number(high), number(low), number(close),
            int(volume) if volume else None, optional_number(amount), optional_number(pct_chg),
            is_suspended={"0": True, "1": False}.get(status),
        )
