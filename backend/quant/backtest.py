from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, localcontext
from math import isfinite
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
        with localcontext(prec=80):
            curve, trades = self._simulate(inputs)
            return {
                "status": "BACKTEST_ONLY", "metrics": _metrics(curve, trades, inputs.initial_cash),
                "equity_curve": curve, "trades": trades,
                "monthly_returns": _monthly_returns(curve, inputs.initial_cash),
                "walk_forward": None, "robustness": None, "gate": None,
            }

    def _simulate(self, inputs: EvaluationInput, first_trade_index: int = 0):
        market = inputs.market
        cash = inputs.initial_cash
        benchmark_start = market.benchmark[market.days[max(0, first_trade_index - 1)]]
        with self.sandbox.open(inputs.code, inputs.universe) as signal:
            account = Portfolio(cash, inputs.universe, inputs.terms)
            history, curve, trades = [], [], []
            weights, peak = {}, cash
            for index, day in enumerate(market.days):
                if index >= first_trade_index:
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
                    if index + 1 >= first_trade_index:
                        weights = signal.weights(
                            history, {symbol: position.total for symbol, position in account.positions.items()},
                            inputs.params,
                        )
            return curve, trades


class WalkForwardBacktestEvaluator(BasicBacktestEvaluator):
    warmup_days = 30
    fold_count = 3
    minimum_fold_days = 90
    max_drawdown = Decimal("0.15")
    deep_loss = Decimal("-0.15")

    @classmethod
    def validate_history(cls, market: MarketHistory):
        minimum = cls.warmup_days + cls.fold_count * cls.minimum_fold_days
        if len(market.days) < minimum:
            raise MarketError(422, "INSUFFICIENT_MARKET_DATA", f"Walk-forward needs at least {minimum} trading days")

    def evaluate(self, inputs: EvaluationInput) -> dict:
        if not inputs.walk_forward:
            return super().evaluate(inputs)
        self.validate_history(inputs.market)

        with localcontext(prec=80):
            # Versions have immutable parameters and no fit hook. The IS prefix
            # expands while the single OOS ledger carries positions across folds.
            curve, trades = self._simulate(inputs, self.warmup_days)
            metrics = _metrics(curve, trades, inputs.initial_cash, include_first=True)
            folds, regimes = self._folds(inputs.market.days, curve, inputs.initial_cash)
            robustness, incomplete_checks = self._robustness(inputs, metrics)
            reasons = self._gate_reasons(metrics, robustness) + incomplete_checks
            return {
                "status": "GATE_FAILED" if reasons else "VERIFIED", "metrics": metrics,
                "equity_curve": curve, "trades": trades,
                "monthly_returns": _monthly_returns(curve, inputs.initial_cash),
                "walk_forward": {"folds": folds, "oos_metrics": metrics, "regime_breakdown": regimes},
                "robustness": robustness, "gate": {"passed": not reasons, "reasons": reasons},
            }

    def _folds(self, days, curve, initial):
        fold_size, remainder = divmod(len(curve), self.fold_count)
        regimes = {"BULL": [], "BEAR": [], "SIDEWAYS": []}
        folds = []
        start = 0
        for index in range(self.fold_count):
            end = start + fold_size + (index < remainder)
            equity = [row["equity"] for row in curve[start:end]]
            initial_equity = curve[start - 1]["equity"] if start else initial
            initial_benchmark = curve[start - 1]["benchmark_equity"] if start else initial
            benchmark_return = curve[end - 1]["benchmark_equity"] / initial_benchmark - 1
            returns = _returns([initial_equity, *equity])
            if benchmark_return >= Decimal("0.05"):
                regime = "BULL"
            elif benchmark_return <= Decimal("-0.05"):
                regime = "BEAR"
            else:
                regime = "SIDEWAYS"
            regimes[regime].extend(returns)
            folds.append({
                "fold_index": index + 1, "is_start": days[0].isoformat(),
                "is_end": days[self.warmup_days + start - 1].isoformat(),
                "oos_start": curve[start]["trade_date"], "oos_end": curve[end - 1]["trade_date"],
                "oos_sharpe": _sharpe(returns),
                "oos_return": equity[-1] / initial_equity - 1 if initial_equity else ZERO,
                "oos_max_drawdown": _max_drawdown([initial_equity, *equity]),
            })
            start = end

        breakdown = []
        for regime, returns in regimes.items():
            nav = [Decimal(1)]
            for daily_return in returns:
                nav.append(nav[-1] * (1 + daily_return))
            breakdown.append({
                "regime": regime, "days": len(returns), "return_pct": nav[-1] - 1,
                "max_drawdown": _max_drawdown(nav),
            })
        return folds, breakdown

    def _robustness(self, inputs, baseline):
        sharpe = baseline["sharpe_ratio"]
        checks = []
        incomplete_checks = []
        passed = True
        for name, value in sorted(inputs.params.items()):
            if type(value) not in (int, float):
                continue
            for delta in (-10, 10):
                perturbed = Decimal(str(value)) * (1 + Decimal(delta) / 100)
                if isinstance(value, int) and perturbed == perturbed.to_integral_value():
                    numeric = int(perturbed)
                else:
                    numeric = float(perturbed)
                    if not isfinite(numeric):
                        incomplete_checks.append(f"Parameter {name} ({delta:+d}%) is not finite")
                        continue
                variant = replace(inputs, params={**inputs.params, name: numeric})
                try:
                    curve, trades = self._simulate(variant, self.warmup_days)
                except MarketError as exc:
                    if exc.code not in ("SANDBOX_VIOLATION", "SANDBOX_TIMEOUT"):
                        raise
                    incomplete_checks.append(f"Parameter {name} ({delta:+d}%) could not be evaluated ({exc.code})")
                    continue
                metrics = _metrics(curve, trades, inputs.initial_cash, include_first=True)
                drop = max(ZERO, (sharpe - metrics["sharpe_ratio"]) / abs(sharpe) * 100) if sharpe else ZERO
                if drop > 40 or (baseline["total_return"] > 0 and metrics["total_return"] <= self.deep_loss):
                    passed = False
                checks.append({
                    "param": name, "delta_pct": delta, "perturbed_value": perturbed,
                    "oos_sharpe": metrics["sharpe_ratio"], "oos_return": metrics["total_return"],
                    "sharpe_drop_pct": drop,
                })
        return {"passed": passed and not incomplete_checks, "baseline_sharpe": sharpe, "perturbations": checks}, incomplete_checks

    def _gate_reasons(self, metrics, robustness):
        reasons = []
        if metrics["sharpe_ratio"] < Decimal("0.8") and metrics["excess_annualized_return"] <= 0:
            reasons.append("OOS Sharpe < 0.8 and OOS annualized excess return <= 0")
        if metrics["max_drawdown"] > self.max_drawdown:
            reasons.append("OOS maximum drawdown > 0.15")
        if not robustness["passed"]:
            reasons.append("OOS parameter robustness failed")
        if metrics["total_trades"] < 6:
            reasons.append("OOS filled trades < 6")
        return reasons


def _signal_rows(bars):
    for symbol, bar in bars.items():
        yield {
            "symbol": symbol, "trade_date": bar["trade_date"].isoformat(),
            **{field: float(bar[field]) if bar[field] is not None else None
               for field in ("open", "high", "low", "close", "amount", "pct_chg")},
            "volume": bar["volume"],
        }


def _returns(equity):
    return [after / before - 1 if before else ZERO for before, after in zip(equity, equity[1:])]


def _sharpe(returns):
    n_days = len(returns)
    mean_return = sum(returns) / n_days
    variance = sum((ret - mean_return) ** 2 for ret in returns) / (n_days - 1) if n_days > 1 else ZERO
    return Decimal(252).sqrt() * mean_return / variance.sqrt() if variance else ZERO


def _max_drawdown(equity):
    peak = equity[0]
    maximum = ZERO
    for value in equity:
        peak = max(peak, value)
        maximum = max(maximum, (peak - value) / peak) if peak else maximum
    return maximum


def _metrics(curve, trades, initial, *, include_first=False):
    equity = [row["equity"] for row in curve]
    daily_returns = _returns([initial, *equity] if include_first else equity)
    n_days = len(daily_returns)
    annual_periods = Decimal(252) / n_days
    annual_return = (equity[-1] / initial) ** annual_periods - 1
    benchmark_return = (curve[-1]["benchmark_equity"] / initial) ** annual_periods - 1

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
        "sharpe_ratio": _sharpe(daily_returns),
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
