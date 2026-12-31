import json
import os
import subprocess
import sys
from datetime import date
from decimal import Decimal, InvalidOperation

from .deadline import remaining
from .models import Bar, MarketBatch


def number(value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return Decimal("NaN")


def optional_number(value: object) -> Decimal | None:
    result = number(value)
    return result if result.is_finite() else None


class BaostockSource:
    name = "baostock"

    def load(self, symbols: list[str], start: date, end: date) -> MarketBatch:
        # The SDK uses a shared socket without a receive timeout. One child owns
        # the session and can be terminated if the server stops responding.
        try:
            result = subprocess.run(
                [sys.executable, "-m", "backend.copilot.baostock_worker"],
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
