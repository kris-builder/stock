from datetime import date
from decimal import Decimal

from .store import MarketStore

PRICE_THRESHOLD = Decimal("0.02")
VOLUME_THRESHOLD = Decimal("1.8")
DRAWDOWN_THRESHOLD = Decimal("0.10")


def scan_anomalies(
    store: MarketStore,
    symbols: list[str] | None = None,
    as_of_date: date | None = None,
    portfolio_id: str | None = None,
) -> dict:
    if portfolio_id is not None:
        universe = store.portfolio_universe(portfolio_id)
        if symbols is None:
            symbols = universe
    if symbols is not None:
        symbols = [symbol.strip().upper() for symbol in symbols if symbol.strip()]

    target, history = store.anomaly_history(symbols, as_of_date)
    target = target or date.today()
    items = []
    for symbol, bars in history.items():
        today, *prior = bars
        if today["trade_date"] != target:
            continue

        context = f"{symbol} 在 {target.isoformat()}"
        pct = today["pct_chg"]
        if pct is not None:
            pct /= 100
        elif prior and prior[0]["close"]:
            previous = prior[0]["close"]
            pct = (today["close"] - previous) / previous
        if pct is not None and abs(pct) >= PRICE_THRESHOLD:
            direction = "上涨" if pct > 0 else "下跌"
            items.append({
                "symbol": symbol,
                "portfolio_id": None,
                "trade_date": target.isoformat(),
                "anomaly_type": "PRICE_SPIKE" if pct > 0 else "PRICE_DROP",
                "severity": "HIGH" if abs(pct) >= Decimal("0.04") else "MEDIUM",
                "metric_value": format(pct, "f"),
                "threshold": str(PRICE_THRESHOLD),
                "summary": f"{context}单日{direction} {abs(pct):.2%}",
                "suggested_prompt": f"用历史日线回测 {context}这类单日{direction}后的趋势延续性，比较有无趋势过滤的收益与回撤。",
            })

        volumes = [bar["volume"] for bar in prior if bar["volume"] and bar["volume"] > 0][:20]
        if len(volumes) == 20 and today["volume"] is not None:
            ratio = Decimal(today["volume"]) * 20 / sum(volumes)
            if ratio >= VOLUME_THRESHOLD:
                items.append({
                    "symbol": symbol,
                    "portfolio_id": None,
                    "trade_date": target.isoformat(),
                    "anomaly_type": "VOLUME_SURGE",
                    "severity": "HIGH" if ratio >= Decimal("2.5") else "MEDIUM",
                    "metric_value": f"{ratio:.2f}",
                    "threshold": str(VOLUME_THRESHOLD),
                    "summary": f"{context}的成交量为前20个有效交易日均量的 {ratio:.2f} 倍",
                    "suggested_prompt": f"回测 {context}这类放量后的趋势延续性，比较有无低波动过滤的表现。",
                })

    if portfolio_id is not None:
        snapshot = store.portfolio_drawdown(portfolio_id, target)
        if snapshot is not None:
            trade_date, value = snapshot
            drawdown = Decimal(value)
            if abs(drawdown) >= DRAWDOWN_THRESHOLD:
                items.append({
                    "symbol": None,
                    "portfolio_id": portfolio_id,
                    "trade_date": trade_date,
                    "anomaly_type": "DRAWDOWN_ALERT",
                    "severity": "HIGH" if abs(drawdown) >= Decimal("0.12") else "MEDIUM",
                    "metric_value": format(drawdown, "f"),
                    "threshold": str(DRAWDOWN_THRESHOLD),
                    "summary": f"模拟账户截至 {trade_date} 的净值回撤为 {abs(drawdown):.2%}",
                    "suggested_prompt": f"复盘模拟账户 {portfolio_id} 截至 {trade_date} 的回撤，找出主要拖累标的并回测降低仓位的效果。",
                })

    return {
        "as_of_date": target.isoformat(),
        "thresholds": {
            "pct_chg_abs": str(PRICE_THRESHOLD),
            "volume_ratio": str(VOLUME_THRESHOLD),
            "drawdown_alert": str(DRAWDOWN_THRESHOLD),
        },
        "items": items,
    }
