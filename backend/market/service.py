import hashlib
import json
import re
from datetime import date

from .adapter import MarketAdapter
from .models import MarketError
from .store import MarketStore

CN_ETF_SYMBOL = re.compile(r"(?:5[0-9]{5}\.SH|1[56][0-9]{4}\.SZ)")


class MarketService:
    def __init__(self, store: MarketStore, adapters: tuple[MarketAdapter, ...]):
        self.store = store
        self.adapters = {adapter.market: adapter for adapter in adapters}

    def sync(
        self, market: str, symbols: list[str] | None, start: date, end: date, key: str, request_id: str,
    ) -> dict:
        adapter = self.adapters.get(market)
        if adapter is None:
            raise MarketError(400, "UNSUPPORTED_MARKET", "Market is unsupported")

        selected = sorted(set(adapter.default_symbols if symbols is None else (
            symbol.strip().upper() for symbol in symbols
        )))
        if market == "CN_ETF" and (
            not selected or any(not CN_ETF_SYMBOL.fullmatch(symbol) for symbol in selected)
        ):
            raise MarketError(400, "INVALID_SYMBOLS", "Provide A-share ETF symbols with .SH or .SZ suffix")

        canonical = json.dumps([market, selected, str(start), str(end)], separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        receipt_id, cached = self.store.reserve(key, digest, request_id)
        if cached is not None:
            return cached

        batch = adapter.load(selected, start, end)
        return self.store.write_batch(market, batch, start, end, receipt_id)
