import json
from decimal import Decimal, localcontext

from ..quant.matching import ZERO
from ..quant.strategy_store import _json, new_id


JSON_FIELDS = ("top_contributors", "top_detractors", "suggested_prompts")


def review_data(row):
    review = dict(row)
    review["review_id"] = review.pop("id")
    for field in JSON_FIELDS:
        review[field] = json.loads(review.pop(f"{field}_json"))
    review["overlay_applied"] = bool(review["overlay_applied"])
    return review


def record_review(db, portfolio_id, now, snapshot, positions, holdings, orders, exposure_change):
    with localcontext(prec=80):
        # Ending less beginning marks plus each symbol's net fill cash flow
        # reconciles to the daily change in equity, including full liquidations.
        pnl = {
            row["symbol"]: -(row["available_qty"] + row["frozen_qty"]) * Decimal(row["last_price"])
            for row in positions
        }
        for symbol, available, frozen, _, price in holdings:
            pnl[symbol] = pnl.get(symbol, ZERO) + (available + frozen) * Decimal(price)
        commission_total = slippage_total = ZERO
        for order in orders:
            if order["status"] != "FILLED":
                continue
            symbol, qty = order["symbol"], order["filled_qty"]
            commission = Decimal(order["commission"])
            notional = qty * Decimal(order["price"])
            cash_flow = notional if order["side"] == "SELL" else -notional
            pnl[symbol] = pnl.get(symbol, ZERO) + cash_flow - commission
            commission_total += commission
            # The matching engine records per-share slippage, already in the fill price.
            slippage_total += qty * Decimal(order["slippage"])
        contributors = sorted((s for s in pnl if pnl[s] > 0), key=lambda s: (-pnl[s], s))[:3]
        detractors = sorted((s for s in pnl if pnl[s] < 0), key=lambda s: (pnl[s], s))[:3]

        equity = Decimal(snapshot["total_equity"])
        headline = f"当日总权益 ¥{equity:,.2f}"
        summary = [f"当日净盈亏 ¥{sum(pnl.values(), ZERO):,.2f}。"]
        if contributors:
            symbol = contributors[0]
            summary.append(f"主要贡献来自 {symbol}（¥{pnl[symbol]:,.2f}）。")
        if detractors:
            symbol = detractors[0]
            summary.append(f"主要拖累来自 {symbol}（¥{pnl[symbol]:,.2f}）。")
        if exposure_change is not None:
            before, after = exposure_change
            summary.append(f"风控叠加生效，目标总仓位由 {before:.2%} 调整为 {after:.2%}。")
        summary.append(
            f"交易成本合计 ¥{commission_total + slippage_total:,.2f}"
            f"（佣金 ¥{commission_total:,.2f}，滑点 ¥{slippage_total:,.2f}）。"
        )
        prompts = [
            "回测降低调仓频率对净收益、换手率和交易成本的影响。",
            "对比不同仓位上限下的样本外收益和最大回撤。",
        ]
        if detractors or contributors:
            symbol = (detractors or contributors)[0]
            prompts.append(f"复查 {symbol} 的信号与成交，区分隔夜波动和日内交易对盈亏的影响。")
        row = {
            "id": new_id(), "portfolio_id": portfolio_id, "trade_date": snapshot["trade_date"],
            "headline": headline, "summary": "".join(summary),
            "top_contributors_json": _json([{"symbol": s, "pnl": pnl[s]} for s in contributors]),
            "top_detractors_json": _json([{"symbol": s, "pnl": pnl[s]} for s in detractors]),
            "commission_total": format(commission_total, "f"), "slippage_total": format(slippage_total, "f"),
            "overlay_applied": exposure_change is not None, "suggested_prompts_json": _json(prompts),
            "created_at": now,
        }
    db.execute("""
        INSERT INTO attribution_review (
            id, portfolio_id, trade_date, headline, summary, top_contributors_json, top_detractors_json,
            commission_total, slippage_total, overlay_applied, suggested_prompts_json, created_at
        ) VALUES (
            :id, :portfolio_id, :trade_date, :headline, :summary, :top_contributors_json, :top_detractors_json,
            :commission_total, :slippage_total, :overlay_applied, :suggested_prompts_json, :created_at
        )
    """, row)
    return review_data(row)
