from decimal import Decimal, ROUND_DOWN, localcontext
from fractions import Fraction
from itertools import chain
from math import isfinite

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ..market.models import MarketError
from .backtest import MarketHistory, WalkForwardBacktestEvaluator, _metrics
from .factors import FACTOR_CATALOG, compute_factors
from .matching import ExecutionTerms, Portfolio
from .ml_requests import MLConfig, MLCreateRequest
from .stepper import step_session


FEATURE_LABELS = {item["name"]: item["description"] for item in FACTOR_CATALOG}
METRIC_NAMES = ("total_return", "annualized_return", "sharpe_ratio", "max_drawdown")


def _dataset(days, adjusted, universe, horizon):
    # Row layout is [trading day, symbol, feature]. Only trailing factor
    # operators see the full price array. Forward labels stay separate.
    bars = pd.DataFrame([
        {"symbol": symbol, **adjusted[day][symbol]}
        for day in days for symbol in universe
    ])
    features = compute_factors(bars, normalize=False).to_numpy()
    close = bars["close"].to_numpy(dtype=float).reshape(len(days), len(universe))
    labels = close[horizon:] / close[:-horizon] - 1
    return features.reshape(len(days), len(universe), -1), labels


def _fit(model_type, hyperparams, features, labels):
    if model_type == "ridge":
        model = Ridge(**hyperparams, random_state=42)
    else:
        model = LGBMRegressor(
            **hyperparams, subsample=0.8, colsample_bytree=0.8,
            random_state=42, n_jobs=1, verbosity=-1,
        )
    pipeline = make_pipeline(
        SimpleImputer(strategy="median"), StandardScaler().set_output(transform="pandas"), model,
    )
    return pipeline.fit(features, labels)


def _fit_window(model_type, config, features, labels, refit_index):
    end = refit_index - config.horizon_days + 1
    first = end - config.train_window_days if config.window_mode == "rolling" else 0
    train = features[first:end].reshape(-1, features.shape[-1])
    realized = labels[first:end]
    pipeline = _fit(model_type, config.hyperparams, train, realized.ravel())
    return pipeline, first, end, train, realized


def paper_target_weights(model_type: str, config: MLConfig, universe, adjusted):
    days = sorted(adjusted)
    first_signal = config.train_window_days + config.horizon_days - 1
    signal_index = len(days) - 1
    if signal_index < first_signal:
        return {}
    refit_index = signal_index - (signal_index - first_signal) % config.retrain_every_days
    features, labels = _dataset(days, adjusted, universe, config.horizon_days)
    # A refit may only use labels realized by its scheduled refit day.
    pipeline, *_ = _fit_window(model_type, config, features, labels, refit_index)
    return _target_weights(
        universe, pipeline.predict(features[signal_index]), config.top_k, config.max_weight, config.min_score,
    )


def _target_weights(universe, scores, top_k, max_weight, min_score):
    threshold = max(Decimal(0), min_score)
    selected = sorted(
        ((symbol, float(score)) for symbol, score in zip(universe, scores)
         if isfinite(score) and Decimal(str(score)) > threshold),
        key=lambda item: (-item[1], item[0]),
    )[:top_k]
    remaining = [(symbol, Fraction(str(score))) for symbol, score in selected]
    weights = {}
    # Round down before converting the cap to a fraction, even for very small inputs.
    with localcontext(prec=29, rounding=ROUND_DOWN):
        cap_weight = max_weight.quantize(Decimal("1e-28"))
    if not cap_weight:
        return {}
    cap = Fraction(cap_weight)
    budget = Fraction(1)
    with localcontext(prec=28, rounding=ROUND_DOWN):
        # Descending scores mean only the first name needs a cap check.
        while remaining:
            total = sum(score for _, score in remaining)
            symbol, score = remaining[0]
            if budget * score / total <= cap:
                for name, value in remaining:
                    share = budget * value / total
                    weights[name] = Decimal(share.numerator) / Decimal(share.denominator)
                break
            weights[symbol] = cap_weight
            budget -= cap
            remaining = remaining[1:]
    return weights


def _correlations(scores, realized):
    valid = np.isfinite(scores) & np.isfinite(realized)
    scores, realized = scores[valid], realized[valid]
    if len(scores) < 3 or np.ptp(scores) == 0 or np.ptp(realized) == 0:
        return None
    pearson = np.corrcoef(scores, realized)[0, 1]
    ranks = pd.DataFrame({"scores": scores, "realized": realized}).rank()
    spearman = np.corrcoef(ranks.to_numpy().T)[0, 1]
    if not np.isfinite([pearson, spearman]).all():
        return None
    return pearson, spearman


def _mean_and_ir(values):
    if len(values) < 2 or np.ptp(values) == 0:
        return None, None
    deviation = np.std(values, ddof=1)
    if deviation == 0:
        return None, None
    mean = np.mean(values)
    return mean, mean / deviation


def _number(value):
    return None if value is None else format(Decimal(str(value)), "f")


def _top_features(pipeline):
    model = pipeline.steps[-1][1]
    importance = np.abs(model.coef_) if isinstance(model, Ridge) else model.feature_importances_
    total = importance.sum()
    weights = importance / total if total else np.full(len(FEATURE_LABELS), 1 / len(FEATURE_LABELS))
    ranked = sorted(zip(FEATURE_LABELS, weights), key=lambda item: (-item[1], item[0]))
    return [
        {"feature_name": name, "label": FEATURE_LABELS[name], "importance": _number(weight)}
        for name, weight in ranked[:8]
    ]


def run_ml_backtest(market: MarketHistory, config: MLCreateRequest) -> dict:
    metrics, report = _simulate_ml(market, config, collect_diagnostics=True)
    return {**report, "oos_summary": {name: metrics[name] for name in METRIC_NAMES}}


def ml_oos_metrics(market: MarketHistory, config: MLCreateRequest) -> dict:
    metrics, _ = _simulate_ml(market, config, collect_diagnostics=False)
    return metrics


def _simulate_ml(market, config, *, collect_diagnostics):
    days = market.days
    horizon, window = config.horizon_days, config.train_window_days
    minimum_days = window + horizon + 2
    if len(days) < minimum_days:
        raise MarketError(422, "INSUFFICIENT_MARKET_DATA", f"ML training needs at least {minimum_days} aligned trading days")

    features, labels = _dataset(days, market.adjusted, config.universe, horizon)
    first_signal = window + horizon - 1
    signal_indices = range(first_signal, len(days) - 1)
    signals = signal_indices
    if not collect_diagnostics:
        # Preserve the model schedule and ledger across the contiguous OOS folds.
        signals = chain.from_iterable(
            signal_indices[start:end] for start, end in WalkForwardBacktestEvaluator._fold_ranges(len(signal_indices))
        )
    benchmark_start = market.benchmark[days[first_signal]]
    cash = Decimal(config.initial_cash)
    terms = ExecutionTerms(Decimal(config.commission_rate), Decimal(config.min_commission), config.slippage_bps)
    account = Portfolio(cash, config.universe, terms)
    curve, trades, audit, oos_ics, train_ics = [], [], [], [], []
    peak = cash

    with localcontext(prec=80):
        for index in signals:
            if (index - first_signal) % config.retrain_every_days == 0:
                pipeline, first, end, train, realized = _fit_window(config.model_type, config, features, labels, index)
                if collect_diagnostics:
                    for scores, actual in zip(pipeline.predict(train).reshape(realized.shape), realized):
                        if (correlations := _correlations(scores, actual)) is not None:
                            train_ics.append(correlations[0])
                    audit.append({
                        "signal_date": days[index].isoformat(),
                        "train_start_date": days[first].isoformat(),
                        "train_end_date": days[end - 1].isoformat(),
                        "max_label_date": days[index].isoformat(),
                        "train_samples": realized.size,
                    })

            scores = pipeline.predict(features[index])
            if collect_diagnostics and index < len(labels):
                if (correlations := _correlations(scores, labels[index])) is not None:
                    oos_ics.append(correlations)

            targets = _target_weights(config.universe, scores, config.top_k, config.max_weight, config.min_score)
            day = days[index + 1]
            result = step_session(account, day, market.execution[day], weights=targets)
            trades.extend(result.fills)
            equity = result.snapshot["equity"]
            peak = max(peak, equity)
            curve.append({
                **result.snapshot,
                "benchmark_equity": cash * market.benchmark[day] / benchmark_start,
                "drawdown": (peak - equity) / peak,
            })
        metrics = _metrics(curve, trades, cash, include_first=True)

    if not collect_diagnostics:
        return metrics, None
    ics, rank_ics = zip(*oos_ics) if oos_ics else ((), ())
    ic_mean, icir = _mean_and_ir(ics)
    rank_ic_mean, rank_icir = _mean_and_ir(rank_ics)
    # Each refit contributes its valid daily training cross sections.
    is_ic = np.mean(train_ics) if train_ics else None
    return metrics, {
        "diagnostics": {
            "oos_ic_mean": _number(ic_mean), "oos_rank_ic_mean": _number(rank_ic_mean),
            "oos_icir": _number(icir), "oos_rank_icir": _number(rank_icir),
            "is_ic_mean": _number(is_ic),
            "ic_decay": _number(is_ic - ic_mean) if is_ic is not None and ic_mean is not None else None,
            "valid_ic_days": len(oos_ics), "refit_count": len(audit),
            "top_features": _top_features(pipeline),
        },
        "equity_curve": curve,
        "refit_audit": audit,
    }
