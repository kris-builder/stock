import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from statistics import pstdev
from typing import Protocol

from ..market.models import MarketError
from ..market.store import MarketStore
from ..quant.strategy_store import new_id


A_SHARE_TIMEZONE = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class EvidenceItem:
    source: str
    title: str
    summary: str
    published_at: datetime | str
    symbols: Sequence[str]
    url: str | None = None


@dataclass(frozen=True)
class EvidenceRecord:
    evidence_id: str
    source: str
    title: str
    summary: str
    published_at: str
    symbols: list[str]
    url: str | None
    content_hash: str


class EvidenceProvider(Protocol):
    def fetch(self, symbols: list[str], as_of_date: date, horizon_days: int) -> Sequence[EvidenceItem]: ...


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def evidence_fields(item: EvidenceItem) -> dict:
    published = item.published_at
    if isinstance(published, str):
        published = datetime.fromisoformat(published)
    if published.utcoffset() is None:
        raise ValueError("Evidence publication time must include a timezone")
    fields = {
        "source": item.source.strip(),
        "title": item.title.strip(),
        "summary": item.summary.strip(),
        "published_at": utc_text(published),
        "symbols": sorted({symbol.strip().upper() for symbol in item.symbols}),
        "url": item.url.strip() if item.url else None,
    }
    if not all(fields[field] for field in ("source", "title", "summary")):
        raise ValueError("Evidence source, title and summary are required")
    if "" in fields["symbols"] or isinstance(item.symbols, str):
        raise ValueError("Evidence symbols must be a sequence of nonblank symbols")
    return fields


class EvidenceStore:
    def fetch(
        self, provider: EvidenceProvider, symbols: list[str], as_of_date: date, horizon_days: int,
    ) -> list[dict]:
        try:
            records = [evidence_fields(item) for item in provider.fetch(symbols, as_of_date, horizon_days)]
        except Exception as exc:
            raise MarketError(502, "EVIDENCE_SOURCE_ERROR", "Could not retrieve valid evidence from the source") from exc
        first = date.fromordinal(max(1, as_of_date.toordinal() - horizon_days + 1))
        requested = set(symbols)
        relevant = []
        for fields in records:
            published_day = datetime.fromisoformat(fields["published_at"]).astimezone(A_SHARE_TIMEZONE).date()
            if first <= published_day <= as_of_date and (not fields["symbols"] or requested.intersection(fields["symbols"])):
                relevant.append(fields)
        return relevant

    def persist(self, db: sqlite3.Connection, fields_list: list[dict]) -> list[EvidenceRecord]:
        records = {}
        for fields in fields_list:
            digest = sha256(canonical_json(fields).encode()).hexdigest()
            row = db.execute(
                """
                INSERT INTO evidence_record (id, source, title, summary, published_at, symbols_json, url, content_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (content_hash) DO UPDATE SET content_hash = excluded.content_hash
                RETURNING id
                """,
                (new_id(), fields["source"], fields["title"], fields["summary"], fields["published_at"],
                 canonical_json(fields["symbols"]), fields["url"], digest),
            ).fetchone()
            records[row["id"]] = EvidenceRecord(evidence_id=row["id"], content_hash=digest, **fields)
        return list(records.values())

    def load(self, db: sqlite3.Connection, ids: list[str]) -> list[dict]:
        records = []
        for evidence_id in ids:
            row = db.execute("SELECT * FROM evidence_record WHERE id = ?", (evidence_id,)).fetchone()
            if row is not None:
                record = dict(row)
                record["evidence_id"] = record.pop("id")
                record["symbols"] = json.loads(record.pop("symbols_json"))
                records.append(record)
        return records


class MarketWarehouseEvidenceProvider:
    def __init__(self, store: MarketStore):
        self.store = store

    def fetch(self, symbols: list[str], as_of_date: date, horizon_days: int) -> list[EvidenceItem]:
        _, history = self.store.anomaly_history(symbols, as_of_date)
        evidence = []
        for symbol, bars in history.items():
            bars = [bar for bar in bars if (as_of_date - bar["trade_date"]).days < horizon_days]
            if not bars:
                continue
            latest, *prior = bars
            day = latest["trade_date"]
            facts = [f"Latest stored forward-adjusted close: {latest['close']} on {day}."]
            if latest["pct_chg"] is not None:
                facts.append(f"Recorded pct_chg: {latest['pct_chg']}%.")
            if volumes := [bar["volume"] for bar in prior if bar["volume"] and bar["volume"] > 0][:20]:
                if latest["volume"] is not None:
                    ratio = Decimal(latest["volume"]) * len(volumes) / sum(volumes)
                    facts.append(f"Volume: {ratio:.4f} times the mean of {len(volumes)} prior valid sessions.")
            closes = [bar["close"] for bar in reversed(bars)]
            if len(closes) >= 2:
                peak = max(closes)
                if peak > 0:
                    facts.append(f"Drawdown from the {len(closes)}-session high as of {day}: {1 - closes[-1] / peak:.4%}.")
                returns = [close / previous - 1 for previous, close in zip(closes, closes[1:]) if previous > 0]
                if len(returns) >= 2:
                    facts.append(f"Daily return volatility (population std. dev., {len(returns)} returns): {pstdev(returns):.4%}.")
            evidence.append(EvidenceItem(
                source="duckdb_market_warehouse",
                title=f"{symbol} market warehouse observations through {day}",
                summary=" ".join(facts),
                published_at=datetime.combine(day, time(7), UTC),
                symbols=[symbol],
            ))
        return evidence
