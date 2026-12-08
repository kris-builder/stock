from dataclasses import dataclass
from decimal import Decimal
from typing import Literal


ZERO = Decimal(0)
LOT = 100


@dataclass(frozen=True)
class ExecutionTerms:
    commission_rate: Decimal = Decimal("0.0003")
    min_commission: Decimal = Decimal("5.00")
    slippage_bps: int = 5
    fill_on: Literal["open", "close"] = "open"


@dataclass
class Position:
    available: int = 0
    frozen: int = 0

    @property
    def total(self) -> int:
        return self.available + self.frozen


class Portfolio:
    def __init__(self, cash: Decimal, universe: list[str], terms: ExecutionTerms):
        self.cash = cash
        self.positions = {symbol: Position() for symbol in universe}
        self.terms = terms
        self.day = None

    def start_day(self, day):
        if self.day is not None and day <= self.day:
            raise ValueError("Trading days must advance")
        self.day = day
        for position in self.positions.values():
            position.available += position.frozen
            position.frozen = 0

    def equity(self, bars, field):
        return self.cash + sum(
            position.total * bars[symbol][field] for symbol, position in self.positions.items()
        )

    def rebalance(self, weights, bars):
        field = self.terms.fill_on
        equity = self.equity(bars, field)
        orders = []
        for symbol, position in self.positions.items():
            target = int(equity * weights.get(symbol, ZERO) / bars[symbol][field])
            change = target - position.total
            if change:
                orders.append((symbol, change))
        # Sells fund buys. Within each side the priority is stable across runs.
        orders.sort(key=lambda item: (item[1] > 0, item[0]))
        return [
            self.match(symbol, "BUY" if change > 0 else "SELL", abs(change), bars[symbol])
            for symbol, change in orders
        ]

    def match(self, symbol: str, side: str, requested: int, bar: dict) -> dict:
        if self.day is None or requested <= 0 or side not in ("BUY", "SELL"):
            raise ValueError("A trading day, a side and positive quantity are required")
        buy = side == "BUY"
        position = self.positions[symbol]
        qty = requested // LOT * LOT if buy else requested
        reference = bar[self.terms.fill_on]
        impact = reference * self.terms.slippage_bps / 10_000
        price = reference + impact if buy else reference - impact
        notional = qty * price
        commission = max(notional * self.terms.commission_rate, self.terms.min_commission)

        reason = self._reject_reason(buy, bar, price, qty, position, notional, commission)
        if reason is None:
            if buy:
                position.frozen += qty
                self.cash -= notional + commission
            else:
                position.available -= qty
                self.cash += notional - commission

        return {
            "trade_date": self.day.isoformat(), "symbol": symbol, "side": side,
            "requested_qty": requested, "filled_qty": qty if reason is None else 0,
            "price": price if reason is None else ZERO,
            "commission": commission if reason is None else ZERO,
            "slippage": impact if reason is None else ZERO,
            "status": "FILLED" if reason is None else "REJECTED", "reject_reason": reason,
        }

    def _reject_reason(self, buy, bar, price, qty, position, notional, commission):
        if bar["is_suspended"] is True or (bar["is_suspended"] is None and bar["volume"] == 0):
            return "SUSPENDED"
        if buy:
            upper = bar["upper_limit"]
            if upper is not None and max(bar[self.terms.fill_on], price) >= upper:
                return "LIMIT_UP_BUY_REJECTED"
            if qty == 0:
                return "LOT_SIZE_BELOW_100"
            if notional + commission > self.cash:
                return "INSUFFICIENT_CASH"
        else:
            lower = bar["lower_limit"]
            if lower is not None and min(bar[self.terms.fill_on], price) <= lower:
                return "LIMIT_DOWN_SELL_REJECTED"
            if qty > position.total:
                return "INSUFFICIENT_AVAILABLE_QTY"
            if qty > position.available:
                return "T_PLUS_1_FROZEN"
            if self.cash + notional < commission:
                return "INSUFFICIENT_CASH"
        return None
