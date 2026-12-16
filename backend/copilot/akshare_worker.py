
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


def etf_profile(akshare, code, exchange):
    from datetime import date

    holdings = []
    this_year = date.today().year
    for year in (this_year, this_year - 1, this_year - 2):
        try:
            frame = akshare.fund_portfolio_hold_em(symbol=code, date=str(year))
            rows = frame.to_dict("records") if frame is not None and len(frame) else []
            if rows:
                holdings = rows
                break
        except Exception:
            continue

    industries = []
    try:
        ind_frame = akshare.fund_portfolio_industry_allocation_em(symbol=code)
        industries = ind_frame.to_dict("records") if ind_frame is not None and len(ind_frame) else []
    except Exception:
        industries = []

    dividends = []
    try:
        div_frame = akshare.fund_etf_dividend_sina(symbol=exchange.lower() + code)
        dividends = div_frame.to_dict("records") if div_frame is not None and len(div_frame) else []
    except Exception:
        dividends = []

    return {"holdings": holdings, "industries": industries, "dividends": dividends}


def announcements(akshare, code, asset_type, limit=15, start_date=None, end_date=None):
    from datetime import date, timedelta

    def _day_str(val):
        s = str(val or "").strip().replace("/", "-")
        return s[:10] if len(s) >= 10 else s

    def _in_range(day):
        if start_date and day and day < start_date:
            return False
        if end_date and day and day > end_date:
            return False
        return True

    items = []
    if asset_type == "etf":
        try:
            df = akshare.fund_announcement_report_em(symbol=code)
            if df is not None and len(df):
                rows = df.to_dict("records")
                rows = [r for r in rows if _in_range(_day_str(r.get("公告日期")))]
                rows.sort(key=lambda r: _day_str(r.get("公告日期")), reverse=True)
                for row in rows[:limit]:
                    items.append({"kind": "fund_announcement", "row": row})
        except Exception:
            pass
    else:
        today = date.today()
        if start_date and end_date:
            start_str, end_str = start_date.replace("-", ""), end_date.replace("-", "")
        elif start_date:
            start_str, end_str = start_date.replace("-", ""), today.strftime("%Y%m%d")
        elif end_date:
            end_dt = date.fromisoformat(end_date)
            start_str, end_str = (end_dt - timedelta(days=365)).strftime("%Y%m%d"), end_date.replace("-", "")
        else:
            start_str, end_str = (today - timedelta(days=365)).strftime("%Y%m%d"), today.strftime("%Y%m%d")
        try:
            df = akshare.stock_zh_a_disclosure_report_cninfo(
                symbol=code, market="沪深京", start_date=start_str, end_date=end_str,
            )
            if df is not None and len(df):
                rows = df.to_dict("records")
                rows.sort(key=lambda r: _day_str(r.get("公告时间")), reverse=True)
                for row in rows[:limit]:
                    items.append({"kind": "cninfo_disclosure", "row": row})
        except Exception:
            pass

    news_cap = min(8, limit)
    try:
        news_df = akshare.stock_news_em(symbol=code)
        if news_df is not None and len(news_df):
            rows = news_df.to_dict("records")
            rows = [r for r in rows if _in_range(_day_str(r.get("发布时间")))]
            rows.sort(key=lambda r: str(r.get("发布时间") or ""), reverse=True)
            for row in rows[:news_cap]:
                items.append({"kind": "eastmoney_news", "row": row})
    except Exception:
        pass
    return items


def market_news(akshare, limit=25):
    try:
        fn = getattr(akshare, "stock_news_global_cls", None) or getattr(akshare, "stock_info_global_cls")
        df = fn(symbol="全部")
        if df is not None and len(df):
            return {"source": "cailianpress_wire", "rows": df.head(limit).to_dict("records")}
    except Exception:
        pass

    fn_em = getattr(akshare, "stock_news_global_em", None) or getattr(akshare, "stock_info_global_em")
    df_em = fn_em()
    rows = df_em.head(limit).to_dict("records") if df_em is not None and len(df_em) else []
    return {"source": "eastmoney_wire", "rows": rows}


def main():
    import akshare
    from akshare.utils import http

    request = json.load(sys.stdin)
    action = request.pop("action")
    try:
        with redirect_stdout(sys.stderr):
            handlers = {
                "catalog": catalog,
                "bars": bars,
                "financials": financials,
                "valuation": valuation,
                "etf_profile": etf_profile,
                "announcements": announcements,
                "market_news": market_news,
            }
            result = handlers[action](akshare, **request)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status == 429 or isinstance(exc, getattr(http, "Push2RateLimitError", ())):
            return 29
        raise
    print(json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
