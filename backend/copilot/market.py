
import json
import logging
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from math import ceil
from zoneinfo import ZoneInfo

from psycopg.errors import QueryCanceled
from redis import Redis
from redis.exceptions import LockNotOwnedError

from backend.copilot.models import Adjustment, MarketError

from .catalog import infer_asset_type
from .db import CopilotDatabase
from .deadline import remaining
from .sources import BarSource, Listing, load_bars

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")
DEFAULT_DAYS = 120
PRICE_FIELDS = ("open", "high", "low", "close")


def quote(value: Decimal | None, *, price: bool = False) -> str | None:
    if value is None:
        return None
    return f"{value:.3f}" if price and value != value.quantize(Decimal("0.01")) else f"{value:.2f}"


def serialize_bar(row: dict) -> dict:
    bar = {field: quote(row[field], price=True) for field in PRICE_FIELDS}
    return {
        **bar, "trade_date": row["trade_date"].isoformat(), "volume": row["volume"],
        "amount": quote(row["amount"]), "pct_chg": quote(row["pct_chg"]),
    }


def expires_at(now: datetime, latest_day: date) -> datetime:
    local = now.astimezone(SHANGHAI)
    opening = datetime.combine(local.date(), time(9, 30), SHANGHAI)
    closing = datetime.combine(local.date(), time(15), SHANGHAI)
    if local.weekday() < 5 and opening <= local <= closing:
        return now + timedelta(seconds=30)
    if local.weekday() < 5 and local > closing and latest_day < local.date():
        # A provider may publish the closing bar later than the exchange.
        return now + timedelta(minutes=5)
    if local >= closing or local.weekday() >= 5:
        opening += timedelta(days=1)
    while opening.weekday() >= 5:
        opening += timedelta(days=1)
    return opening


class MarketCache:
    def __init__(self, database: CopilotDatabase, cache_redis: Redis, lock_redis: Redis, sources: tuple[BarSource, ...]):
        self.database = database
        self.cache_redis = cache_redis
        self.lock_redis = lock_redis
        self.sources = sources

    @staticmethod
    def lock_key(symbol: str) -> str:
        return f"lock:sync:{symbol}"

    @staticmethod
    def cache_key(symbol: str) -> str:
        return f"quote:snap:{symbol}"

    def warm(self, listing: Listing):
        try:
            self.bars(listing, DEFAULT_DAYS, "qfq")
        except Exception:
            logger.exception("Could not warm watchlist bars for %s", listing.symbol)

    def bars(self, listing: Listing, days: int, adjust: Adjustment) -> dict:
        symbol = listing.symbol
        cached = self._current(symbol, days, adjust)
        if cached is None:
            # AKShare and BaoStock subprocesses have a combined 80s bound.
            lock = self.lock_redis.lock(self.lock_key(symbol), timeout=100, blocking_timeout=remaining(85))
            if not lock.acquire():
                raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "Market data sync is busy")
            try:
                cached = self._current(symbol, days, adjust)
                if cached is None:
                    cached = self._sync_guarded(listing, days, adjust)
            finally:
                try:
                    lock.release()
                except LockNotOwnedError:
                    logger.warning("Redis sync lock ownership was lost for %s", symbol)

        source, bars = cached
        return {
            "symbol": symbol, "name": listing.name, "asset_type": listing.asset_type,
            "adjust": adjust, "source": source, "as_of": bars[-1]["trade_date"], "bars": bars[-days:],
        }

    def _sync_guarded(self, listing: Listing, days: int, adjust: Adjustment):
        # Fence writers if the Redis lease expires or is lost on restart,
        # without keeping a SQL transaction open during the upstream request.
        with self.database.connect(autocommit=True) as session:
            session.execute("select set_config('statement_timeout',%s,false)", (str(max(1,int(remaining(85)*1000))),))
            try:
                session.execute(
                    "SELECT pg_advisory_lock(hashtextextended(%s, 0))", (self.lock_key(listing.symbol),),
                )
            except QueryCanceled as exc:
                raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "Market data sync is busy") from exc
            cached = self._current(listing.symbol, days, adjust)
            return cached if cached is not None else self._sync(listing, days, adjust)

    def _current(self, symbol: str, days: int, adjust: Adjustment):
        now = datetime.now(UTC)
        raw = self.cache_redis.hget(self.cache_key(symbol), adjust)
        if raw:
            entry = json.loads(raw)
            if entry["covered_days"] >= days and entry["expires_at"] > now.timestamp():
                return "redis_cache", entry["bars"]

        state, bars = self._stored(symbol, adjust)
        if state and bars and state["covered_days"] >= days and state["expires_at"] > now:
            self._remember(symbol, adjust, state, bars)
            return "postgres_cache", bars
        return None

    def _stored(self, symbol: str, adjust: Adjustment):
        with self.database.connect() as conn:
            # Fetch metadata and bars in a single statement snapshot. A reader
            # must not combine fresh coverage with an older series.
            rows = conn.execute("""
                SELECT s.covered_days, s.expires_at, b.trade_date, b.open, b.high, b.low,
                       b.close, b.volume, b.amount, b.pct_chg
                FROM market_bar_sync s CROSS JOIN LATERAL (
                    SELECT * FROM market_bar_cache
                    WHERE symbol = s.symbol AND adjust = s.adjust
                    ORDER BY trade_date DESC LIMIT s.covered_days
                ) b
                WHERE s.symbol = %s AND s.adjust = %s
                ORDER BY b.trade_date
            """, (symbol, adjust)).fetchall()
        return (rows[0], [serialize_bar(row) for row in rows]) if rows else (None, [])

    def _remember(self, symbol: str, adjust: Adjustment, state: dict, bars: list[dict]):
        expiry = state["expires_at"].timestamp()
        ttl = max(1, ceil(expiry - datetime.now(UTC).timestamp()))
        entry = {"covered_days": state["covered_days"], "expires_at": expiry, "bars": bars}
        key = self.cache_key(symbol)
        with self.cache_redis.pipeline() as pipe:
            # Store each adjustment independently while expiring the shared hash
            # after the longest-lived entry. Entries also carry their own expiry.
            pipe.hset(key, adjust, json.dumps(entry))
            pipe.expire(key, ttl, nx=True)
            pipe.expire(key, ttl, gt=True)
            pipe.execute()

    def _sync(self, listing: Listing, days: int, adjust: Adjustment):
        symbol = listing.symbol
        retry_key = f"quote:retry:{symbol}:{adjust}"
        retry = self.cache_redis.get(retry_key)
        if retry is not None:
            return self._stale_or_error(symbol, days, adjust, int(retry))

        previous, old_bars = self._stored(symbol, adjust)
        covered_days = max(days, previous["covered_days"] if previous else 0)
        end = datetime.now(SHANGHAI).date()
        start = end - timedelta(days=covered_days * 2 + 14)
        try:
            bars = load_bars(
                self.sources, symbol, listing.asset_type, start, end, adjust,
                min_bars=len(old_bars),
                latest_day=date.fromisoformat(old_bars[-1]["trade_date"]) if old_bars else None,
            )
        except MarketError as exc:
            self.cache_redis.set(retry_key, exc.status, ex=20)
            return self._stale_or_error(symbol, days, adjust, exc.status)

        expiry = expires_at(datetime.now(UTC), bars[-1].trade_date)
        with self.database.connect() as conn, conn.cursor() as cur:
            # Replace the cached adjustment atomically. Forward-adjusted
            # historical prices can change when a corporate action occurs.
            cur.execute("DELETE FROM market_bar_cache WHERE symbol = %s AND adjust = %s", (symbol, adjust))
            cur.executemany("""
                INSERT INTO market_bar_cache (symbol, trade_date, adjust, open, high, low, close, volume, amount, pct_chg)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, [
                (symbol, bar.trade_date, adjust, bar.open, bar.high, bar.low, bar.close,
                 bar.volume, bar.amount, bar.pct_chg)
                for bar in bars[-covered_days:]
            ])
            cur.execute("""
                INSERT INTO market_bar_sync (symbol, adjust, covered_days, expires_at)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (symbol, adjust) DO UPDATE
                SET covered_days = EXCLUDED.covered_days, expires_at = EXCLUDED.expires_at
            """, (symbol, adjust, covered_days, expiry))
        state, stored = self._stored(symbol, adjust)
        self._remember(symbol, adjust, state, stored)
        return "postgres_cache", stored

    def _stale_or_error(self, symbol: str, days: int, adjust: Adjustment, status: int):
        state, bars = self._stored(symbol, adjust)
        if state and (state["covered_days"] >= days or len(bars) >= days):
            return "postgres_cache", bars
        if status == 429:
            raise MarketError(429, "UPSTREAM_RATE_LIMITED", "Market data provider rate limited the request")
        raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "No market data provider returned usable bars")


def market_listing(symbol: str, catalog_listing: Listing | None, watchlist_item: dict | None) -> Listing:
    if watchlist_item is not None:
        return Listing(symbol, watchlist_item["name"], watchlist_item["asset_type"])
    return catalog_listing or Listing(symbol, symbol, infer_asset_type(symbol))
