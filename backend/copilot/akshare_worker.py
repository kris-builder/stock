
"""Run AKShare outside the server process so stalled network calls can be terminated."""

import json
import sys
from contextlib import redirect_stdout


def catalog(akshare):
    from .catalog import canonical_symbol

    stocks = akshare.stock_info_a_code_name()
    etfs = akshare.fund_etf_category_sina(symbol="ETF基金")
    if stocks.empty or etfs.empty:
        raise ValueError("AKShare returned an incomplete security directory")

    listings = [
        {"symbol": canonical_symbol(str(code).zfill(6)), "name": name, "asset_type": "stock"}
        for code, name in stocks[["code", "name"]].itertuples(index=False, name=None)
    ]
    for ticker, name in etfs[["代码", "名称"]].itertuples(index=False, name=None):
        code = str(ticker)[-6:]
        listings.append({"symbol": canonical_symbol(code), "name": name, "asset_type": "etf"})
    return listings


def bars(akshare, symbol, asset_type, start, end, adjust):
    if asset_type == "etf":
        fetch = akshare.fund_etf_hist_em
    else:
        fetch = getattr(akshare, "stock_zh_a_hist_em", None) or akshare.stock_zh_a_hist
    frame = fetch(symbol=symbol.split(".")[0], start_date=start, end_date=end, adjust=adjust)
    return frame.to_dict("records")


def financials(akshare, ticker):
    from akshare.utils import http

    sheets = {"income": [], "balance": [], "cashflow": []}
    statements = (("income", "利润表", "lrb"), ("balance", "资产负债表", "fzb"),
                  ("cashflow", "现金流量表", "llb"))
    for name, indicator, source in statements:
        try:
            frame = akshare.stock_financial_report_sina(symbol=ticker, indicator=indicator)
            sheets[name] = frame.to_dict("records")
        except TypeError:
            # AKShare dereferences result.data even for Sina's successful empty envelope.
            response = http.get(
                "https://quotes.sina.cn/cn/api/openapi.php/CompanyFinanceService.getFinanceReport2022",
                params={"paperCode": ticker, "source": source, "type": "0", "page": "1", "num": "1000"},
            )
            response.raise_for_status()
            result = response.json().get("result") or {}
            if result.get("status", {}).get("code") != 0 or "data" not in result or result["data"] is not None:
                raise
        if name == "income" and not sheets[name]:
            break
    return sheets


def valuation(akshare, ticker):
    return akshare.stock_value_em(symbol=ticker[2:]).to_dict("records")


def main():
    import akshare
    from akshare.utils import http

    request = json.load(sys.stdin)
    action = request.pop("action")
    try:
        with redirect_stdout(sys.stderr):
            result = {"catalog": catalog, "bars": bars, "financials": financials, "valuation": valuation}[action](akshare, **request)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status == 429 or isinstance(exc, getattr(http, "Push2RateLimitError", ())):
            return 29
        raise
    print(json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
