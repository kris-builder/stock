"""Advance a portfolio by one trading session with the shared matching rules."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from types import MappingProxyType

from ..market.models import MarketError
from .matching import Portfolio
from .sandbox import SignalSession


def _unit_decimal(value, field_name: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise MarketError(422, "INVALID_RISK_OVERLAY", f"{field_name} must be a number between 0 and 1") from exc
    if not number.is_finite() or not 0 <= number <= 1:
        raise MarketError(422, "INVALID_RISK_OVERLAY", f"{field_name} must be a number between 0 and 1")
    return number


@dataclass(frozen=True)
class RiskOverlayConstraint:
    exposure_scale: Decimal
    symbol_caps: Mapping[str, Decimal] = field(default_factory=dict)

    def __post_init__(self):
        scale = _unit_decimal(self.exposure_scale, "exposure_scale")
        caps = {symbol: _unit_decimal(cap, f"symbol_caps[{symbol}]") for symbol, cap in self.symbol_caps.items()}
        object.__setattr__(self, "exposure_scale", scale)
        object.__setattr__(self, "symbol_caps", MappingProxyType(caps))


def apply_risk_overlay(
    weights: Mapping[str, Decimal | float], overlay: RiskOverlayConstraint | None,
) -> dict[str, Decimal]:
    targets = {symbol: _unit_decimal(weight, f"weights[{symbol}]") for symbol, weight in weights.items()}
    if sum(map(Fraction, targets.values())) > 1:
        raise MarketError(422, "INVALID_RISK_OVERLAY", "Target weights must sum to at most one")
    if overlay is None:
        return targets

    # A product needs at most the combined number of input digits.
    scale = overlay.exposure_scale
    digits = max((len(weight.as_tuple().digits) for weight in targets.values()), default=1)
    with localcontext(prec=digits + len(scale.as_tuple().digits)):
        return {
            symbol: min(weight * scale, overlay.symbol_caps.get(symbol, Decimal(1)))
            for symbol, weight in targets.items()
        }


@dataclass(frozen=True)
class SessionResult:
    target_weights: dict[str, Decimal]
    orders: list[dict]
    fills: list[dict]
    snapshot: dict


def step_session(
    portfolio: Portfolio,
    day: date,
    bars: Mapping[str, dict],
    *,
    weights: Mapping[str, Decimal | float] | None = None,
    signal: SignalSession | None = None,
    history: Sequence[dict] = (),
    params: Mapping | None = None,
    overlay: RiskOverlayConstraint | None = None,
) -> SessionResult:
    """Advance a portfolio in place using its execution terms.

    Supply precomputed weights or a signal with adjusted history ending before
    the execution day. With neither, the target is all cash. The orders retain
    matching outcomes, and fills contains the filled subset of those orders.
    """
    if signal is not None:
        if weights is not None:
            raise ValueError("Provide a signal or precomputed weights")
        positions = {symbol: position.total for symbol, position in portfolio.positions.items()}
        weights = signal.weights(history, positions, params if params is not None else {})
    targets = apply_risk_overlay(weights if weights is not None else {}, overlay)
    if not targets.keys() <= portfolio.positions.keys():
        raise MarketError(422, "INVALID_RISK_OVERLAY", "Target weights must be within the portfolio universe")

    with localcontext(prec=80):
        portfolio.start_day(day)
        orders = portfolio.rebalance(targets, bars)
        snapshot = {"trade_date": day.isoformat(), "equity": portfolio.equity(bars, "close"), "cash": portfolio.cash}
    fills = [order for order in orders if order["status"] == "FILLED"]
    return SessionResult(targets, orders, fills, snapshot)
