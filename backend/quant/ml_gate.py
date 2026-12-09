from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
from sys import float_info

from ..market.models import MarketError
from .backtest import WalkForwardBacktestEvaluator
from .ml_engine import ml_oos_metrics


def _variants(config):
    parameters = [
        ("retrain_every_days", config.retrain_every_days, (5, 60)),
        ("horizon_days", config.horizon_days, (1, 20)),
    ]
    if config.model_type == "ridge":
        parameters.append(("alpha", config.hyperparams["alpha"], None))
    else:
        parameters.extend([
            ("n_estimators", config.hyperparams["n_estimators"], (10, 300)),
            ("learning_rate", config.hyperparams["learning_rate"], None),
        ])

    for name, original, bounds in parameters:
        for factor, rounding in ((Decimal("0.9"), ROUND_FLOOR), (Decimal("1.1"), ROUND_CEILING)):
            value = Decimal(str(original)) * factor
            if bounds is not None:
                lower, upper = bounds
                value = min(upper, max(lower, int(value.to_integral_value(rounding=rounding))))
                if value == original:
                    continue
                numeric = value
            else:
                maximum = Decimal("0.5") if name == "learning_rate" else Decimal(str(float_info.max))
                numeric = float(min(value, maximum))
                value = Decimal(str(numeric))

            updates = {name: numeric}
            if name in config.hyperparams:
                updates = {"hyperparams": {**config.hyperparams, **updates}}
            yield name, factor, value, config.model_copy(update=updates)


def evaluate_ml_gate(market, config):
    minimum = (
        config.train_window_days + config.horizon_days
        + WalkForwardBacktestEvaluator.fold_count * WalkForwardBacktestEvaluator.minimum_fold_days
    )
    if len(market.days) < minimum:
        raise MarketError(422, "INSUFFICIENT_MARKET_DATA", f"ML walk-forward needs at least {minimum} trading days")

    baseline = ml_oos_metrics(market, config)
    sharpe = baseline["sharpe_ratio"]
    variants = []
    with localcontext(prec=80):
        for name, factor, value, variant in _variants(config):
            metrics = ml_oos_metrics(market, variant)
            variant_sharpe = metrics["sharpe_ratio"]
            total_return = metrics["total_return"]
            if sharpe > 0:
                sharpe_ok = max(0, (sharpe - variant_sharpe) / sharpe * 100) <= 40
            else:
                sharpe_ok = variant_sharpe >= sharpe
            deep_loss = baseline["total_return"] > 0 and total_return <= WalkForwardBacktestEvaluator.deep_loss
            variants.append({
                "param": name, "factor": factor, "value": Decimal(value),
                "sharpe_ratio": variant_sharpe, "total_return": total_return, "passed": sharpe_ok and not deep_loss,
            })
    reasons = WalkForwardBacktestEvaluator._gate_reasons(baseline, {"passed": all(item["passed"] for item in variants)})
    return {"passed": not reasons, "reasons": reasons, "robustness": {"variants": variants}}
