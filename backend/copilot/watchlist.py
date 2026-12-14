
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal

from psycopg.types.json import Jsonb

from backend.market.models import MarketError
from .catalog import SymbolCatalog, infer_asset_type
from .db import CopilotDatabase
from .market import MarketCache, quote
from .sources import Listing

ACTOR_SCOPE = "personal-copilot:watchlist"


def instant(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def serialize_item(row: dict, syncing: bool = False) -> dict:
    trade_date = row.get("trade_date")
    change = row.get("pct_chg")
    expires_at = row.get("expires_at")
    if syncing:
        status = "syncing"
    elif trade_date is None:
        status = "empty"
    else:
        status = "fresh" if expires_at and expires_at > datetime.now(timezone.utc) else "stale"
    return {
        "id": str(row["id"]), "symbol": row["symbol"], "name": row["name"],
        "asset_type": row["asset_type"], "group_name": row["group_name"],
        "latest_close": quote(row.get("close"), price=True), "pct_chg": quote(change),
        "volume": row.get("volume"), "amount": quote(row.get("amount")),
        "trade_date": trade_date.isoformat() if trade_date else None,
        "is_anomaly": change is not None and abs(change) > Decimal("3"),
        "cache_status": status, "created_at": instant(row["created_at"]),
    }


ITEMS_WITH_QUOTES = """
SELECT w.*, b.trade_date, b.close, b.pct_chg, b.volume, b.amount, b.expires_at
FROM watchlist_item w
LEFT JOIN LATERAL (
    SELECT b.trade_date, b.close, b.pct_chg, b.volume, b.amount, s.expires_at
    FROM market_bar_cache b
    JOIN market_bar_sync s ON s.symbol = b.symbol AND s.adjust = b.adjust
    WHERE b.symbol = w.symbol
    ORDER BY b.trade_date DESC, s.expires_at DESC, b.adjust DESC
    LIMIT 1
) b ON true
"""


class Watchlist:
    def __init__(self, database: CopilotDatabase, catalog: SymbolCatalog, market: MarketCache):
        self.database = database
        self.catalog = catalog
        self.market = market

    def list(self) -> dict:
        with self.database.connect() as conn:
            rows = conn.execute(ITEMS_WITH_QUOTES + " ORDER BY w.created_at, w.symbol").fetchall()
        with self.market.lock_redis.pipeline(transaction=False) as pipe:
            for row in rows:
                pipe.exists(self.market.lock_key(row["symbol"]))
            syncing = pipe.execute()
        return {
            "items": [serialize_item(row, bool(active)) for row, active in zip(rows, syncing)],
            "as_of": instant(datetime.now(timezone.utc)),
        }

    def find(self, symbol: str) -> dict | None:
        with self.database.connect() as conn:
            return conn.execute("SELECT * FROM watchlist_item WHERE symbol = %s", (symbol,)).fetchone()

    def add(self, symbol: str, name: str | None, asset_type: str, group_name: str, key: str | None):
        request = {"symbol": symbol, "name": name, "asset_type": asset_type, "group_name": group_name}

        def write(conn):
            listing = self.catalog.get(symbol)
            known_type = listing.asset_type if listing else infer_asset_type(symbol)
            if asset_type != "auto" and asset_type != known_type:
                raise MarketError(400, "INVALID_REQUEST", "asset_type does not match the security")
            row = conn.execute("""
                INSERT INTO watchlist_item (symbol, name, asset_type, group_name)
                VALUES (%s, %s, %s, %s) ON CONFLICT (symbol) DO NOTHING RETURNING id
            """, (symbol, name or (listing.name if listing else symbol), known_type, group_name)).fetchone()
            if row is None:
                raise MarketError(409, "DUPLICATE_WATCHLIST_ITEM", "Symbol is already on the watchlist")
            row = conn.execute(ITEMS_WITH_QUOTES + " WHERE w.id = %s", (row["id"],)).fetchone()
            return serialize_item(row)

        saved, changed = self._write("POST", request, key, write)
        listing = Listing(symbol, saved["name"], saved["asset_type"]) if changed else None
        return saved, listing

    def delete(self, symbol: str, key: str | None):
        def write(conn):
            row = conn.execute("DELETE FROM watchlist_item WHERE symbol = %s RETURNING id", (symbol,)).fetchone()
            if row is None:
                raise MarketError(404, "NOT_FOUND", "Symbol is not on the watchlist")
            return {"deleted": True, "symbol": symbol}

        saved, _ = self._write("DELETE", {"symbol": symbol}, key, write)
        return saved

    def _write(self, method, payload, key, write):
        with self.database.connect() as conn:
            if key is None:
                return write(conn), True
            fingerprint = hashlib.sha256(json.dumps([method, payload], sort_keys=True).encode()).hexdigest()
            claimed = conn.execute("""
                INSERT INTO operation_receipt (actor_scope, idempotency_key, request_hash)
                VALUES (%s, %s, %s) ON CONFLICT (actor_scope, idempotency_key) DO NOTHING RETURNING id
            """, (ACTOR_SCOPE, key, fingerprint)).fetchone()
            if claimed is None:
                receipt = conn.execute("""
                    SELECT request_hash, response_body FROM operation_receipt
                    WHERE actor_scope = %s AND idempotency_key = %s
                """, (ACTOR_SCOPE, key)).fetchone()
                if receipt["request_hash"] != fingerprint:
                    raise MarketError(409, "IDEMPOTENCY_CONFLICT", "Idempotency-Key was used for a different request")
                return receipt["response_body"], False
            response = write(conn)
            conn.execute(
                "UPDATE operation_receipt SET response_body = %s WHERE id = %s",
                (Jsonb(response), claimed["id"]),
            )
            return response, True
