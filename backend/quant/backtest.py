from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from typing import Protocol

from ..market.models import MarketError
from ..market.store import MarketStore
from .matching import ExecutionTerms, Portfolio, ZERO
from .sandbox import SandboxRunner


@dataclass(frozen=True)
class MarketHistory:
    days: list[date]
    adjusted: dict[date, dict[str, dict]]
    execution: dict[date, dict[str, dict]]
    benchmark: dict[date, Decimal]


def load_history(
    store: MarketStore, universe: list[str], benchmark: str, start: date, end: date,
) -> MarketHistory:
    def bars(symbol, adjust):
        try:
            return {row["trade_date"]: row for row in store.bars("CN_ETF", symbol, adjust, start, end)}
        except MarketError as exc:
            if exc.code != "SYMBOL_NOT_FOUND":
                raise
            raise MarketError(422, "INSUFFICIENT_MARKET_DATA", f"Missing daily bars for {symbol}") from exc

    benchmark_rows = bars(benchmark, "qfq")
    adjusted = {symbol: benchmark_rows if symbol == benchmark else bars(symbol, "qfq") for symbol in universe}
    execution = {symbol: bars(symbol, "raw") for symbol in universe}
    days = sorted(benchmark_rows)
    if len(days) < 2 or any(
        series.keys() != benchmark_rows.keys() for series in (*adjusted.values(), *execution.values())
    ):
        raise MarketError(422, "INSUFFICIENT_MARKET_DATA", "At least two aligned trading days are required for all symbols")
    return MarketHistory(
        days,
        {day: {symbol: adjusted[symbol][day] for symbol in universe} for day in days},
        {day: {symbol: execution[symbol][day] for symbol in universe} for day in days},
        {day: benchmark_rows[day]["close"] for day in days},
    )


@dataclass(frozen=True)
class EvaluationInput:
    code: str
    params: dict
    universe: list[str]
    market: MarketHistory
    initial_cash: Decimal
    terms: ExecutionTerms
    walk_forward: bool = False


class BacktestEvaluator(Protocol):
    """Return a report body from a market snapshot and immutable strategy version."""

    def evaluate(self, inputs: EvaluationInput) -> dict: ...


class BasicBacktestEvaluator:
    def __init__(self, sandbox: SandboxRunner):
        self.sandbox = sandbox

    def evaluate(self, inputs: EvaluationInput) -> dict:
        # Give the ledger a fixed precision independent of the HTTP worker's context.
        with localcontext(prec=80), self.sandbox.open(inputs.code, inputs.universe) as signal:
            market = inputs.market
            cash = inputs.initial_cash
            account = Portfolio(cash, inputs.universe, inputs.terms)
            history, curve, trades = [], [], []
            weights, peak = {}, cash
            benchmark_start = market.benchmark[market.days[0]]
            for day in market.days:
                account.start_day(day)
                bars = market.execution[day]
                trades.extend(account.rebalance(weights, bars))
                equity = account.equity(bars, "close")
                peak = max(peak, equity)
                curve.append({
                    "trade_date": day.isoformat(), "equity": equity, "cash": account.cash,
                    "benchmark_equity": cash * market.benchmark[day] / benchmark_start,
                    "drawdown": (peak - equity) / peak,
                })
                if day != market.days[-1]:
                    history.extend(_signal_rows(market.adjusted[day]))
                    weights = signal.weights(
                        history, {symbol: position.total for symbol, position in account.positions.items()},
                        inputs.params,
                    )

            return {
                "status": "BACKTEST_ONLY", "metrics": _metrics(curve, trades, cash),
                "equity_curve": curve, "trades": trades,
                "monthly_returns": _monthly_returns(curve, cash),
                "walk_forward": None, "robustness": None, "gate": None,
            }


def _signal_rows(bars):
    for symbol, bar in bars.items():
        yield {
            "symbol": symbol, "trade_date": bar["trade_date"].isoformat(),
            **{field: float(bar[field]) if bar[field] is not None else None
               for field in ("open", "high", "low", "close", "amount", "pct_chg")},
            "volume": bar["volume"],
        }


def _metrics(curve, trades, initial):
    equity = [row["equity"] for row in curve]
    daily_returns = [after / before - 1 if before else ZERO for before, after in zip(equity, equity[1:])]
    n_days = len(daily_returns)
    days_per_year = Decimal(252)
    annual_periods = days_per_year / n_days
    annual_return = (equity[-1] / initial) ** annual_periods - 1
    benchmark_return = (curve[-1]["benchmark_equity"] / initial) ** annual_periods - 1
    mean_return = sum(daily_returns) / n_days
    variance = sum((ret - mean_return) ** 2 for ret in daily_returns) / (n_days - 1) if n_days > 1 else ZERO

    underwater = max_underwater = 0
    for row in curve:
        underwater = underwater + 1 if row["drawdown"] else 0
        max_underwater = max(max_underwater, underwater)
    fills = [trade for trade in trades if trade["status"] == "FILLED"]
    value_traded = sum(fill["filled_qty"] * fill["price"] for fill in fills)
    mean_equity = sum(equity) / len(equity)
    return {
        "total_return": equity[-1] / initial - 1, "annualized_return": annual_return,
        "benchmark_annualized_return": benchmark_return,
        "excess_annualized_return": annual_return - benchmark_return,
        "sharpe_ratio": days_per_year.sqrt() * mean_return / variance.sqrt() if variance else ZERO,
        "max_drawdown": max(row["drawdown"] for row in curve), "max_underwater_days": max_underwater,
        "win_rate": Decimal(sum(ret > 0 for ret in daily_returns)) / n_days,
        "turnover_annualized": value_traded / mean_equity * annual_periods,
        "total_trades": len(fills), "total_commission": sum((fill["commission"] for fill in fills), ZERO),
        "ending_equity": equity[-1],
    }


def _monthly_returns(curve, initial):
    month_ends = {}
    for point in curve:
        month_ends[point["trade_date"][:7]] = point["equity"]
    prev = initial
    results = []
    for month, equity in month_ends.items():
        results.append({
            "year": int(month[:4]), "month": int(month[5:]),
            "return_pct": equity / prev - 1 if prev else ZERO,
        })
        prev = equity
    return results
