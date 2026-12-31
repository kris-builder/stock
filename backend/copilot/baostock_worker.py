"""Isolated BaoStock SDK session for a single market sync batch."""

import json
import sys
from contextlib import redirect_stdout
from datetime import date

import baostock


def check(result):
    if result.error_code != "0":
        raise RuntimeError(f"Baostock returned {result.error_code}")


def rows(result):
    check(result)
    while result.next():
        yield result.get_row_data()
    check(result)


def fetch(symbols: list[str], start: str, end: str) -> dict:
    check(baostock.login())
    try:
        calendar_start = date.fromordinal(max(1, date.fromisoformat(start).toordinal() - 14))
        calendar_end = date.fromordinal(min(date.max.toordinal(), date.fromisoformat(end).toordinal() + 14))
        calendar_rows = list(rows(baostock.query_trade_dates(str(calendar_start), str(calendar_end))))
        if not calendar_rows:
            raise RuntimeError("Baostock returned an empty trading calendar")
        fields = "date,open,high,low,close,volume,amount,pctChg,tradestatus"
        bars = {}
        for symbol in symbols:
            code, exchange = symbol.lower().split(".")
            bars[symbol] = {
                adjust: list(rows(baostock.query_history_k_data_plus(
                    f"{exchange}.{code}", fields, start, end, frequency="d", adjustflag=flag,
                )))
                for adjust, flag in (("qfq", "2"), ("raw", "3"))
            }
        return {"calendar": [day for day, trading in calendar_rows if trading == "1"], "bars": bars}
    finally:
        check(baostock.logout())


if __name__ == "__main__":
    request = json.load(sys.stdin)
    with redirect_stdout(sys.stderr):
        payload = fetch(**request)
    print(json.dumps(payload))
