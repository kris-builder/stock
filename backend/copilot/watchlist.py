from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from psycopg.types.json import Jsonb
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    ValidationError,
)

from backend.copilot.models import MarketError

from .catalog import SymbolCatalog, canonical_symbol, infer_asset_type
from .db import CopilotDatabase
from .market import MarketCache, quote
from .sources import Listing

ACTOR_SCOPE = "personal-copilot:watchlist"
HHMM = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
FocusText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^[^\x00]*$")]
GroupText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00]+$")]


class WatchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    watch_focus: FocusText | None = None
    alert_enabled: StrictBool | None = None
    quiet_start: HHMM | None = None
    quiet_end: HHMM | None = None
    daily_limit: Annotated[StrictInt, Field(ge=0, le=50)] | None = None
    anomaly_pct_threshold: Annotated[float, Field(gt=0, le=100)] | None = None
    volume_ratio_threshold: Annotated[float, Field(gt=0, le=100)] | None = None
    group_name: GroupText | None = None


def instant(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _threshold(value, default: float) -> float:
    return float(value) if value is not None else default


def serialize_item(row: dict, syncing: bool = False) -> dict:
    trade_date = row.get("trade_date")
    change = row.get("pct_chg")
    expires_at = row.get("expires_at")
    last_checked = row.get("last_checked_at")
    if syncing:
        status = "syncing"
    elif trade_date is None:
        status = "empty"
    else:
        status = "fresh" if expires_at and expires_at > datetime.now(UTC) else "stale"
    return {
        "id": str(row["id"]),
        "symbol": row["symbol"],
        "name": row["name"],
        "asset_type": row["asset_type"],
        "group_name": row["group_name"],
        "latest_close": quote(row.get("close"), price=True),
        "pct_chg": quote(change),
        "volume": row.get("volume"),
        "amount": quote(row.get("amount")),
        "trade_date": trade_date.isoformat() if trade_date else None,
        "is_anomaly": change is not None and abs(change) > Decimal(3),
        "cache_status": status,
        "watch_focus": row.get("watch_focus") or "",
        "alert_enabled": bool(row.get("alert_enabled", False)),
        "quiet_start": row.get("quiet_start") or "22:00",
        "quiet_end": row.get("quiet_end") or "08:00",
        "daily_limit": int(row["daily_limit"]) if row.get("daily_limit") is not None else 3,
        "anomaly_pct_threshold": _threshold(row.get("anomaly_pct_threshold"), 3.0),
        "volume_ratio_threshold": _threshold(row.get("volume_ratio_threshold"), 1.8),
        "last_checked_at": instant(last_checked) if last_checked else None,
        "created_at": instant(row["created_at"]),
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
        with self.market.locks.pipeline(transaction=False) as pipe:
            for row in rows:
                pipe.exists(self.market.lock_key(row["symbol"]))
            syncing = pipe.execute()
        return {
            "items": [serialize_item(row, bool(active)) for row, active in zip(rows, syncing)],
            "as_of": instant(datetime.now(UTC)),
        }

    def active_watches(self, conn=None) -> list[dict]:
        sql = """
            SELECT symbol, name, watch_focus
            FROM watchlist_item
            WHERE alert_enabled = TRUE
            ORDER BY updated_at DESC, symbol
            LIMIT 20
        """
        if conn is not None:
            rows = conn.execute(sql).fetchall()
        else:
            with self.database.connect() as c:
                rows = c.execute(sql).fetchall()
        return [
            {"symbol": row["symbol"], "name": row["name"], "watch_focus": row["watch_focus"] or ""}
            for row in rows
        ]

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
            row = conn.execute(
                """
                INSERT INTO watchlist_item (symbol, name, asset_type, group_name)
                VALUES (%s, %s, %s, %s) ON CONFLICT (symbol) DO NOTHING RETURNING id
                """,
                (symbol, name or (listing.name if listing else symbol), known_type, group_name),
            ).fetchone()
            if row is None:
                raise MarketError(409, "DUPLICATE_WATCHLIST_ITEM", "Symbol is already on the watchlist")
            row = conn.execute(ITEMS_WITH_QUOTES + " WHERE w.id = %s", (row["id"],)).fetchone()
            return serialize_item(row)

        saved, changed = self._write("POST", request, key, write)
        listing = Listing(symbol, saved["name"], saved["asset_type"]) if changed else None
        return saved, listing

    def _resolve_listing(self, symbol: str) -> Listing:
        listing = self.catalog.get(symbol)
        if listing is not None:
            return listing
        try:
            items = self.catalog.search(symbol, 5)["items"]
        except MarketError:
            items = []
        matched = next((item for item in items if item["symbol"] == symbol), None)
        if matched is None:
            raise MarketError(404, "INVALID_SYMBOL", "Symbol not found in security directory")
        return Listing(matched["symbol"], matched["name"], matched["asset_type"], matched.get("industry"))

    def update_watch(self, symbol: str, data: dict) -> dict:
        canon = canonical_symbol(symbol)
        try:
            patch = WatchUpdate.model_validate(data)
        except ValidationError as exc:
            raise MarketError(400, "INVALID_REQUEST", "Invalid watch settings") from exc
        updates = patch.model_dump(exclude_none=True)

        existing = self.find(canon)
        listing = None if existing is not None else self._resolve_listing(canon)

        with self.database.connect() as conn:
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO watchlist_item (symbol, name, asset_type, group_name)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (symbol) DO NOTHING
                    """,
                    (
                        canon,
                        listing.name,
                        listing.asset_type,
                        updates.get("group_name") or "默认自选",
                    ),
                )
            if updates:
                assignments = [f"{col} = %s" for col in updates]
                assignments.append("updated_at = clock_timestamp()")
                values = [
                    Decimal(str(val))
                    if col in ("anomaly_pct_threshold", "volume_ratio_threshold")
                    else val
                    for col, val in updates.items()
                ]
                conn.execute(
                    f"UPDATE watchlist_item SET {', '.join(assignments)} WHERE symbol = %s",
                    (*values, canon),
                )
            row = conn.execute(ITEMS_WITH_QUOTES + " WHERE w.symbol = %s", (canon,)).fetchone()
            if row is None:
                raise MarketError(404, "NOT_FOUND", "Symbol is not on the watchlist")
            return serialize_item(row)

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
            cache_key = f"idem:{ACTOR_SCOPE}:{key}"
            fingerprint = hashlib.sha256(json.dumps([method, payload], sort_keys=True).encode()).hexdigest()
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (cache_key,))
            existing = conn.execute(
                """
                SELECT value_json FROM kv_cache
                WHERE key = %s AND (expires_at IS NULL OR expires_at > clock_timestamp())
                """,
                (cache_key,),
            ).fetchone()
            if existing is not None:
                saved = existing["value_json"] or {}
                if saved.get("request_hash") != fingerprint:
                    raise MarketError(409, "IDEMPOTENCY_CONFLICT", "Idempotency-Key was used for a different request")
                return saved.get("response_body"), False
            response = write(conn)
            conn.execute(
                """
                INSERT INTO kv_cache (key, value_json, expires_at, updated_at)
                VALUES (%s, %s, clock_timestamp() + interval '24 hours', clock_timestamp())
                ON CONFLICT (key) DO UPDATE
                SET value_json = EXCLUDED.value_json,
                    expires_at = EXCLUDED.expires_at,
                    updated_at = EXCLUDED.updated_at
                """,
                (cache_key, Jsonb({"request_hash": fingerprint, "response_body": response})),
            )
            return response, True
