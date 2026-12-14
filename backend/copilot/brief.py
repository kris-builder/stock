from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from redis import Redis

from backend.market.models import MarketError
from .announcements import Announcements
from .db import CopilotDatabase
from .market import SHANGHAI, MarketCache, quote
from .watchlist import Watchlist, instant

logger = logging.getLogger(__name__)

DISCLAIMER = "仅供个人投研辅助，不构成任何买卖建议或收益承诺。"
CITATION_FIELDS = ("title", "published_at", "source_name", "source_url")
DEFAULT_EMPTY_CHIPS = [
    "先添加几只关注的 A 股或 ETF 到自选池吧",
    "用大白话拆解 600519.SH 最新财报的亮点和风险",
    "查询 300750.SZ 最近 30 个交易日的行情走势",
]


def _validate_trade_date(trade_date: str | None) -> str | None:
    if trade_date is None:
        return None
    cleaned = trade_date.strip()
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise MarketError(400, "INVALID_REQUEST", "trade_date must be YYYY-MM-DD") from exc
    if len(cleaned) != 10 or parsed.isoformat() != cleaned:
        raise MarketError(400, "INVALID_REQUEST", "trade_date must be YYYY-MM-DD")
    return cleaned


def _format_published_date(value: datetime | str) -> str:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.astimezone(SHANGHAI).date().isoformat()


def _build_prompt_chips(anomalies: list[dict], watchlist_items: list[dict]) -> list[str]:
    chips: list[str] = []
    for item in anomalies[:2]:
        tags = item["anomaly_tags"]
        tag_desc = "放量异动" if "放量异动" in tags else ("上涨" if "涨幅超3%" in tags else "下跌")
        chips.append(f"为什么 {item['symbol']}（{item['name']}）今天{tag_desc}？")

    for watch in watchlist_items:
        if len(chips) >= 4:
            break
        candidate = f"用大白话拆解 {watch['symbol']}（{watch['name']}）最新财报的亮点和风险"
        if candidate not in chips:
            chips.append(candidate)

    for fallback in DEFAULT_EMPTY_CHIPS:
        if len(chips) >= 3:
            break
        if fallback not in chips:
            chips.append(fallback)

    return chips[:5]


class EodBriefService:
    def __init__(
        self,
        database: CopilotDatabase,
        watchlist: Watchlist,
        market: MarketCache,
        announcements: Announcements,
        cache_redis: Redis,
    ):
        self.database = database
        self.watchlist = watchlist
        self.market = market
        self.announcements = announcements
        self.cache_redis = cache_redis

    def invalidate(self) -> None:
        try:
            keys = list(self.cache_redis.scan_iter("brief:eod:*"))
            if keys:
                self.cache_redis.delete(*keys)
        except Exception:
            logger.warning("Failed to invalidate EOD brief cache", exc_info=True)

    def _latest_watchlist_trade_date(self, symbols: list[str]) -> str | None:
        if not symbols:
            return None
        with self.database.connect() as conn:
            row = conn.execute(
                "SELECT MAX(trade_date) AS latest_date FROM market_bar_cache WHERE symbol = ANY(%s)",
                (symbols,),
            ).fetchone()
        if row and row["latest_date"] is not None:
            return row["latest_date"].isoformat()
        return None

    def _recent_bars(self, symbol: str, target_date: str) -> list[dict]:
        with self.database.connect() as conn:
            return conn.execute(
                """
                SELECT DISTINCT ON (trade_date)
                       trade_date, close, pct_chg, volume, adjust
                FROM market_bar_cache
                WHERE symbol = %s AND trade_date <= %s
                ORDER BY trade_date DESC, (adjust = 'qfq') DESC, adjust DESC
                LIMIT 21
                """,
                (symbol, target_date),
            ).fetchall()

    def _latest_announcements_in_window(self, symbol: str, since: datetime, until: datetime) -> list[dict]:
        with self.database.connect() as conn:
            return conn.execute(
                """
                SELECT DISTINCT ON (published_at, title, source_url)
                       title, published_at, source_name, source_url, content_markdown
                FROM announcement_chunk
                WHERE symbol = %s AND published_at >= %s AND published_at < %s
                ORDER BY published_at DESC, title, source_url, chunk_index ASC
                LIMIT 3
                """,
                (symbol, since, until),
            ).fetchall()

    def _attribute_anomaly(self, symbol: str, name: str, bar_date: date) -> tuple[str, list[dict]]:
        since = datetime.combine(bar_date - timedelta(days=3), time.min, SHANGHAI)
        until = datetime.combine(bar_date + timedelta(days=2), time.min, SHANGHAI)
        search_res = self.announcements.search(
            symbol,
            f"{name} 公告 业绩 异动 增减持 订单",
            5,
            since=since,
            until=until,
        )
        hits = search_res.get("items") or []

        citations: list[dict] = []
        primary_title: str | None = None
        primary_excerpt: str | None = None

        if hits:
            for item in hits:
                citation = {
                    "title": item["title"],
                    "published_at": _format_published_date(item["published_at"]),
                    "source_name": item["source_name"],
                    "source_url": item["source_url"],
                }
                if citation not in citations:
                    citations.append(citation)
            primary_title = hits[0]["title"]
            primary_excerpt = (hits[0].get("context_excerpt") or hits[0].get("excerpt") or "").strip()
        else:
            fallback_rows = self._latest_announcements_in_window(symbol, since, until)
            for row in fallback_rows:
                citation = {
                    "title": row["title"],
                    "published_at": _format_published_date(row["published_at"]),
                    "source_name": row["source_name"],
                    "source_url": row["source_url"],
                }
                if citation not in citations:
                    citations.append(citation)
            if fallback_rows:
                primary_title = fallback_rows[0]["title"]
                primary_excerpt = (fallback_rows[0].get("content_markdown") or "").strip()

        if not citations or not primary_title:
            return "暂未查到直接公开公告催化", []

        cleaned_excerpt = " ".join(primary_excerpt.split())[:160]
        if cleaned_excerpt:
            attribution = f"近3日公告《{primary_title}》提及：{cleaned_excerpt}"
        else:
            attribution = f"近3日披露公告：《{primary_title}》"
        return attribution, citations

    def get_brief(self, trade_date: str | None = None) -> dict:
        requested_date = _validate_trade_date(trade_date)
        watchlist_items = self.watchlist.list()["items"]
        now_iso = instant(datetime.now(timezone.utc))

        if not watchlist_items:
            return {
                "trade_date": requested_date,
                "generated_at": now_iso,
                "watchlist_count": 0,
                "anomaly_count": 0,
                "prompt_chips": list(DEFAULT_EMPTY_CHIPS),
                "items": [],
                "disclaimer": DISCLAIMER,
            }

        symbols = [item["symbol"] for item in watchlist_items]
        target_date = requested_date or self._latest_watchlist_trade_date(symbols)

        if target_date is not None:
            cache_key = f"brief:eod:{target_date}"
            cached = self.cache_redis.get(cache_key)
            if cached:
                return json.loads(cached)

        anomaly_items: list[dict] = []
        if target_date is not None:
            for watch in watchlist_items:
                symbol = watch["symbol"]
                bars = self._recent_bars(symbol, target_date)
                if not bars:
                    continue
                bar = bars[0]
                if requested_date is not None and bar["trade_date"].isoformat() != requested_date:
                    continue

                pct_chg = bar["pct_chg"]
                preceding_vols = [
                    b["volume"]
                    for b in bars[1:21]
                    if b["volume"] is not None and b["volume"] > 0
                ]
                volume_ratio: Decimal | None = None
                if bar["volume"] is not None and bar["volume"] > 0 and preceding_vols:
                    avg_vol = Decimal(sum(preceding_vols)) / Decimal(len(preceding_vols))
                    if avg_vol > 0:
                        volume_ratio = (Decimal(bar["volume"]) / avg_vol).quantize(Decimal("0.01"))

                tags: list[str] = []
                if pct_chg is not None and pct_chg >= Decimal("3.0"):
                    tags.append("涨幅超3%")
                if pct_chg is not None and pct_chg <= Decimal("-3.0"):
                    tags.append("跌幅超3%")
                if volume_ratio is not None and volume_ratio >= Decimal("1.8"):
                    tags.append("放量异动")

                if not tags:
                    continue

                attribution, citations = self._attribute_anomaly(symbol, watch["name"], bar["trade_date"])
                anomaly_items.append({
                    "symbol": symbol,
                    "name": watch["name"],
                    "close": quote(bar["close"], price=True),
                    "pct_chg": quote(pct_chg),
                    "volume_ratio": quote(volume_ratio) if volume_ratio is not None else None,
                    "anomaly_tags": tags,
                    "attribution": attribution,
                    "citations": citations,
                })

        anomaly_items.sort(
            key=lambda item: (-abs(Decimal(item["pct_chg"] or "0")), item["symbol"]),
        )

        result = {
            "trade_date": target_date,
            "generated_at": now_iso,
            "watchlist_count": len(watchlist_items),
            "anomaly_count": len(anomaly_items),
            "prompt_chips": _build_prompt_chips(anomaly_items, watchlist_items),
            "items": anomaly_items,
            "disclaimer": DISCLAIMER,
        }

        if target_date is not None:
            self.cache_redis.set(
                f"brief:eod:{target_date}",
                json.dumps(result, ensure_ascii=False),
                ex=300,
            )

        return result
