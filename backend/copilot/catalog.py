
from datetime import datetime, timedelta, timezone
from functools import cache
from importlib.resources import files
import logging
import re

from redis import Redis
from redis.exceptions import LockError

from backend.market.models import MarketError
from .db import CopilotDatabase
from .sources import AssetType, CatalogSource, Listing

logger = logging.getLogger(__name__)
SYMBOL = re.compile(r"([0-9]{6})(?:\.(SH|SZ|BJ))?")
# Listing names sometimes use a non-default reading of a character.
PHRASE_INITIALS = {
    "重庆": "CQ", "长沙": "CS", "长春": "CC", "长江": "CJ", "长城": "CC",
    "长安": "CA", "长青": "CQ", "厦门": "XM", "六安": "LA",
    "银行": "YH", "证券": "ZQ", "重工": "ZG", "重机": "ZJ",
    "音乐": "YY", "快乐": "KL", "乐山": "LS", "铝业": "LY",
}
SEEDS = (
    Listing("600519.SH", "贵州茅台", "stock", "白酒", "GZMT"),
    Listing("300750.SZ", "宁德时代", "stock", "电池", "NDSD"),
    Listing("510300.SH", "沪深300ETF", "etf", None, "HS300ETF"),
    Listing("830799.BJ", "艾融软件", "stock", "软件", "ARRJ"),
)


def canonical_symbol(value: str) -> str:
    match = SYMBOL.fullmatch(value.strip().upper())
    if match:
        code, supplied = match.groups()
        if code.startswith(("6", "5")):
            exchange = "SH"
        elif code.startswith(("4", "8", "92")):
            exchange = "BJ"
        elif code.startswith(("00", "30", "15", "16")):
            exchange = "SZ"
        else:
            exchange = None
        if exchange and (supplied is None or supplied == exchange):
            return f"{code}.{exchange}"
    raise MarketError(400, "INVALID_SYMBOL", "Use a six-digit A-share or ETF code")


def infer_asset_type(symbol: str) -> AssetType:
    return "etf" if symbol.startswith(("5", "15", "16")) else "stock"


@cache
def mandarin_initials() -> dict[str, str]:
    table = files("backend.copilot").joinpath("mandarin_initials.txt")
    result = {}
    for line in table.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            initial, characters = line.split(maxsplit=1)
            result.update(dict.fromkeys(characters, initial))
    return result


def pinyin_initials(name: str) -> str:
    for phrase, abbreviation in PHRASE_INITIALS.items():
        name = name.replace(phrase, abbreviation)
    table = mandarin_initials()
    return "".join(char.upper() if char.isascii() and char.isalnum() else table.get(char, "") for char in name)


class SymbolCatalog:
    def __init__(self, database: CopilotDatabase, cache_redis: Redis, lock_redis: Redis, source: CatalogSource):
        self.database = database
        self.cache_redis = cache_redis
        self.lock_redis = lock_redis
        self.source = source

    def seed(self):
        self._write(SEEDS, seed=True)

    def _write(self, listings, *, seed: bool):
        entries = []
        for item in listings:
            symbol = canonical_symbol(item.symbol)
            code, exchange = symbol.split(".")
            entries.append((
                symbol, code, item.name, item.asset_type, exchange, item.industry,
                item.initials or pinyin_initials(item.name), seed,
            ))
        entries.sort(key=lambda entry: entry[0])
        with self.database.connect() as conn, conn.cursor() as cur:
            conflict = "DO NOTHING" if seed else """
                DO UPDATE SET name = EXCLUDED.name, asset_type = EXCLUDED.asset_type,
                    industry = COALESCE(EXCLUDED.industry, symbol_catalog.industry),
                    initials = EXCLUDED.initials, is_seed = false, updated_at = now()
            """
            cur.executemany("""
                INSERT INTO symbol_catalog (symbol, code, name, asset_type, exchange, industry, initials, is_seed)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (symbol)
            """ + conflict, entries)
        return len(entries)

    def get(self, symbol: str) -> Listing | None:
        with self.database.connect() as conn:
            row = conn.execute("""
                SELECT symbol, name, asset_type, industry, initials
                FROM symbol_catalog WHERE symbol = %s
            """, (symbol,)).fetchone()
        return Listing(**row) if row else None

    def warm(self):
        try:
            if not self.cache_redis.exists("catalog:refresh_ok", "catalog:refresh_failed"):
                self.refresh(blocking=False)
        except MarketError:
            return
        except Exception:
            logger.exception("Could not refresh security catalogue in the background")

    def refresh(self, *, force: bool = False, blocking: bool = True) -> int:
        try:
            with self.lock_redis.lock("lock:sync:catalog", timeout=75, blocking=blocking, blocking_timeout=60):
                if not force:
                    with self.database.connect() as conn:
                        row = conn.execute("""
                            SELECT max(updated_at) AS refreshed_at FROM symbol_catalog WHERE NOT is_seed
                        """).fetchone()
                    refreshed_at = row["refreshed_at"]
                    if refreshed_at and refreshed_at > datetime.now(timezone.utc) - timedelta(days=1):
                        self.cache_redis.set("catalog:refresh_ok", "1", ex=300)
                        return 0
                    if self.cache_redis.exists("catalog:refresh_failed"):
                        return 0
                try:
                    listings = self.source.listings()
                    if not listings:
                        raise ValueError("Empty catalogue")
                except Exception as exc:
                    self.cache_redis.set("catalog:refresh_failed", "1", ex=60)
                    logger.warning("Could not refresh security catalogue (%s)", exc)
                    raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "Security directory refresh failed") from exc
                count = self._write(listings, seed=False)
                self.cache_redis.set("catalog:refresh_ok", "1", ex=86400)
                self.cache_redis.delete("catalog:refresh_failed")
                return count
        except LockError as exc:
            raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "Security directory is refreshing") from exc

    def search(self, query: str, limit: int):
        items, as_of = self._search(query, limit)
        if not items and self.refresh():
            items, as_of = self._search(query, limit)
        return {"items": items, "source": "catalog_cache",
                "as_of": as_of.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")}

    def _search(self, query: str, limit: int):
        with self.database.connect() as conn:
            items = conn.execute("""
                SELECT symbol, code, name, asset_type, exchange, industry FROM symbol_catalog
                WHERE starts_with(code, %(q)s) OR symbol = upper(%(q)s)
                    OR strpos(lower(name), lower(%(q)s)) > 0 OR starts_with(initials, upper(%(q)s))
                ORDER BY CASE WHEN symbol = upper(%(q)s) OR code = %(q)s THEN 0
                              WHEN starts_with(code, %(q)s) OR name = %(q)s THEN 1 ELSE 2 END,
                         symbol LIMIT %(limit)s
            """, {"q": query, "limit": limit}).fetchall()
            latest = conn.execute("SELECT max(updated_at) AS as_of FROM symbol_catalog").fetchone()
        return items, latest["as_of"]
