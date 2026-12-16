from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from redis import Redis
from redis.exceptions import LockNotOwnedError

from .catalog import SymbolCatalog, infer_asset_type
from .market import SHANGHAI
from .sources import SourceFailure, akshare_request

logger = logging.getLogger(__name__)

DEFAULT_ETF_PROFILE_TTL_SECONDS = 86_400
DEFAULT_MARKET_NEWS_TTL_SECONDS = 300
DEFAULT_RETRY_COOLDOWN_SECONDS = 120


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


def _decimal_str(value: Any) -> str | None:
    if value is None:
        return None
    try:
        parsed = Decimal(str(value).replace("%", "").strip())
    except InvalidOperation:
        return None
    if not parsed.is_finite():
        return None
    return f"{parsed:.2f}"


def _parse_published_at(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=SHANGHAI)
    text = str(value or "").strip()
    if text:
        cleaned = text.replace("/", "-")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return datetime.strptime(cleaned[: len(fmt)], fmt).replace(tzinfo=SHANGHAI)
            except ValueError:
                continue
        try:
            dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=SHANGHAI)
        except ValueError:
            pass
    return datetime.now(timezone.utc).astimezone(SHANGHAI)


def _normalize_title_key(title: str) -> str:
    return re.sub(r"\s+", "", title).strip().lower()


@dataclass(frozen=True)
class AnnouncementSyncItem:
    title: str
    published_at: datetime
    source_name: str
    source_url: str
    content_markdown: str


class EtfProfileSource(Protocol):
    def fetch(self, symbol: str) -> dict[str, Any]: ...


class AnnouncementSyncSource(Protocol):
    def fetch(
        self,
        symbol: str,
        asset_type: str,
        limit: int,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[AnnouncementSyncItem]: ...


class MarketNewsSource(Protocol):
    def fetch(self, limit: int) -> dict[str, Any]: ...


class AKShareEtfProfile:
    def fetch(self, symbol: str) -> dict[str, Any]:
        code, exchange = symbol.split(".")
        raw = akshare_request("etf_profile", 25, code=code, exchange=exchange)

        holdings_rows = raw.get("holdings") or []
        latest_quarter = None
        if holdings_rows:
            quarters = [str(r.get("季度") or "").strip() for r in holdings_rows if r.get("季度")]
            latest_quarter = max(quarters) if quarters else None
        filtered_holdings = [
            r for r in holdings_rows
            if latest_quarter is None or str(r.get("季度") or "").strip() == latest_quarter
        ]
        top_holdings = []
        seen_codes: set[str] = set()
        for row in filtered_holdings:
            stock_code = str(row.get("股票代码") or "").strip()
            stock_name = str(row.get("股票名称") or "").strip()
            if not stock_name or stock_code in seen_codes:
                continue
            seen_codes.add(stock_code)
            top_holdings.append({
                "code": stock_code,
                "name": stock_name,
                "weight_pct": _decimal_str(row.get("占净值比例")),
                "shares_wan": _decimal_str(row.get("持股数")),
                "market_value_wan": _decimal_str(row.get("持仓市值")),
            })
            if len(top_holdings) >= 10:
                break

        industry_rows = raw.get("industries") or []
        latest_ind_date = None
        if industry_rows:
            dates = [str(r.get("截止时间") or "").strip() for r in industry_rows if r.get("截止时间")]
            latest_ind_date = max(dates) if dates else None
        filtered_ind = [
            r for r in industry_rows
            if latest_ind_date is None or str(r.get("截止时间") or "").strip() == latest_ind_date
        ]
        industry_allocation = []
        for row in filtered_ind:
            industry_name = str(row.get("行业类别") or "").strip()
            weight = _decimal_str(row.get("占净值比例"))
            if not industry_name or weight is None:
                continue
            industry_allocation.append({
                "industry": industry_name,
                "weight_pct": weight,
                "market_value_wan": _decimal_str(row.get("市值")),
            })
        industry_allocation.sort(key=lambda it: Decimal(it["weight_pct"] or "0"), reverse=True)

        dividend_rows = raw.get("dividends") or []
        dividends = []
        for row in dividend_rows[:8]:
            div_date = str(row.get("日期") or "").strip()[:10]
            cumulative = _decimal_str(row.get("累计分红"))
            if div_date:
                dividends.append({"date": div_date, "cumulative_dividend": cumulative})

        as_of = latest_ind_date or latest_quarter or (dividends[0]["date"] if dividends else None)
        return {
            "status": "OK" if (top_holdings or industry_allocation or dividends) else "NO_EVIDENCE",
            "symbol": symbol,
            "asset_type": "etf",
            "holdings_period": latest_quarter,
            "industry_as_of": latest_ind_date,
            "as_of": as_of,
            "source": "etf_profile",
            "computed_by": "deterministic_python",
            "top_holdings": top_holdings,
            "industry_allocation": industry_allocation[:10],
            "dividends": dividends,
            "source_url": f"https://fundf10.eastmoney.com/ccmx_{code}.html",
        }


class EtfProfileCache:
    """Cached ETF penetration profile (top-10 holdings, industry allocation, dividends)."""

    def __init__(
        self,
        catalog: SymbolCatalog,
        cache_redis: Redis,
        lock_redis: Redis,
        source: EtfProfileSource | None,
    ):
        self.catalog = catalog
        self.cache_redis = cache_redis
        self.lock_redis = lock_redis
        self.source = source

    def read(self, symbol: str) -> dict[str, Any]:
        listing = self.catalog.get(symbol)
        name = listing.name if listing else symbol
        if self.source is None:
            return {
                "status": "NO_EVIDENCE",
                "symbol": symbol,
                "name": name,
                "asset_type": "etf",
                "as_of": None,
                "source": "etf_profile",
                "computed_by": "deterministic_python",
                "top_holdings": [],
                "industry_allocation": [],
                "dividends": [],
            }

        cache_key = f"etf:profile:{symbol}"
        cached = self.cache_redis.get(cache_key)
        if cached:
            data = json.loads(cached)
            data.setdefault("name", name)
            return data

        retry_key = f"etf:retry:{symbol}"
        if self.cache_redis.exists(retry_key):
            return {
                "status": "NO_EVIDENCE",
                "symbol": symbol,
                "name": name,
                "asset_type": "etf",
                "as_of": None,
                "source": "etf_profile",
                "computed_by": "deterministic_python",
                "top_holdings": [],
                "industry_allocation": [],
                "dividends": [],
            }

        lock = self.lock_redis.lock(f"lock:sync:etf:{symbol}", timeout=35, blocking_timeout=25)
        if not lock.acquire():
            return {
                "status": "NO_EVIDENCE",
                "symbol": symbol,
                "name": name,
                "asset_type": "etf",
                "as_of": None,
                "source": "etf_profile",
                "computed_by": "deterministic_python",
                "top_holdings": [],
                "industry_allocation": [],
                "dividends": [],
            }
        try:
            cached = self.cache_redis.get(cache_key)
            if cached:
                data = json.loads(cached)
                data.setdefault("name", name)
                return data
            try:
                profile = self.source.fetch(symbol)
            except (SourceFailure, Exception) as exc:
                logger.warning("ETF profile sync failed for %s (%s)", symbol, type(exc).__name__)
                self.cache_redis.set(retry_key, "1", ex=DEFAULT_RETRY_COOLDOWN_SECONDS)
                return {
                    "status": "NO_EVIDENCE",
                    "symbol": symbol,
                    "name": name,
                    "asset_type": "etf",
                    "as_of": None,
                    "source": "etf_profile",
                    "computed_by": "deterministic_python",
                    "top_holdings": [],
                    "industry_allocation": [],
                    "dividends": [],
                }
            profile["name"] = name
            ttl = _env_int("COPILOT_ETF_PROFILE_TTL_SECONDS", DEFAULT_ETF_PROFILE_TTL_SECONDS)
            if profile.get("status") == "OK":
                self.cache_redis.set(cache_key, json.dumps(profile, ensure_ascii=False), ex=ttl)
            else:
                self.cache_redis.set(retry_key, "1", ex=DEFAULT_RETRY_COOLDOWN_SECONDS)
            return profile
        finally:
            try:
                lock.release()
            except LockNotOwnedError:
                pass


class AKShareAnnouncementSync:
    """Fetch official disclosures (CNINFO / Eastmoney Fund) and symbol news via AKShare."""

    def fetch(
        self,
        symbol: str,
        asset_type: str,
        limit: int,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[AnnouncementSyncItem]:
        code, _ = symbol.split(".")
        raw_items = akshare_request(
            "announcements",
            25,
            code=code,
            asset_type=asset_type,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
        )
        items: list[AnnouncementSyncItem] = []
        seen_titles: set[str] = set()
        for entry in raw_items or []:
            kind = entry.get("kind")
            row = entry.get("row") or {}
            if kind == "fund_announcement":
                title = str(row.get("公告标题") or "").strip()
                if not title:
                    continue
                key = _normalize_title_key(title)
                if key in seen_titles:
                    continue
                seen_titles.add(key)
                fund_name = str(row.get("基金名称") or symbol).strip()
                pub = _parse_published_at(row.get("公告日期"))
                report_id = str(row.get("报告ID") or "").strip()
                url = (
                    f"https://np-cnotice-fund.eastmoney.com/api/content/ann?art_code={report_id}"
                    if report_id
                    else f"https://fundf10.eastmoney.com/jjgg_{code}.html"
                )
                body = f"# {title}\n\n基金：{fund_name}（{symbol}），公告日期：{pub.date().isoformat()}。该条为东方财富披露的公开基金公告。"
                items.append(AnnouncementSyncItem(title, pub, "东方财富基金公告", url, body))
            elif kind == "cninfo_disclosure":
                title = str(row.get("公告标题") or "").strip()
                if not title:
                    continue
                key = _normalize_title_key(title)
                if key in seen_titles:
                    continue
                seen_titles.add(key)
                pub = _parse_published_at(row.get("公告时间"))
                url = str(row.get("公告链接") or f"https://www.cninfo.com.cn/new/disclosure/stock?stockCode={code}").strip()
                short_name = str(row.get("简称") or symbol).strip()
                body = f"# {title}\n\n标的：{short_name}（{symbol}），披露时间：{pub.date().isoformat()}。来源：巨潮资讯网法定信息披露。"
                items.append(AnnouncementSyncItem(title, pub, "巨潮资讯", url, body))
            elif kind == "eastmoney_news":
                title = str(row.get("新闻标题") or "").strip()
                content = str(row.get("新闻内容") or "").strip()
                if not title:
                    continue
                key = _normalize_title_key(title)
                if key in seen_titles:
                    continue
                seen_titles.add(key)
                pub = _parse_published_at(row.get("发布时间"))
                src = str(row.get("文章来源") or "东方财富资讯").strip()
                url = str(row.get("新闻链接") or f"https://so.eastmoney.com/news/s?keyword={code}").strip()
                body = f"# {title}\n\n{content}" if content else f"# {title}\n\n发布时间：{pub.date().isoformat()}。"
                items.append(AnnouncementSyncItem(title, pub, src, url, body))
            if len(items) >= limit:
                break
        return items


class AKShareMarketNews:
    """Fetch Cailianpress 7x24 wire (primary) with Eastmoney global wire fallback."""

    def fetch(self, limit: int) -> dict[str, Any]:
        payload = akshare_request("market_news", 15, limit=limit)
        source = payload.get("source") or "cailianpress_wire"
        rows = payload.get("rows") or []
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            title = str(row.get("标题") or "").strip()
            body = str(row.get("内容") or row.get("摘要") or "").strip()
            if not title and not body:
                continue
            dedup_key = _normalize_title_key(title or body[:40])
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            if "发布日期" in row:
                pub_str = f"{row.get('发布日期', '')} {row.get('发布时间', '')}".strip()
            else:
                pub_str = str(row.get("发布时间") or "").strip()
            pub_dt = _parse_published_at(pub_str)
            url = str(row.get("链接") or "https://www.cls.cn/telegraph").strip()
            items.append({
                "title": title or body[:36],
                "summary": body[:280],
                "published_at": pub_dt.isoformat(),
                "source_name": "财联社电报" if source == "cailianpress_wire" else "东方财富快讯",
                "source_url": url,
            })
            if len(items) >= limit:
                break
        as_of = items[0]["published_at"] if items else None
        return {"status": "OK" if items else "NO_EVIDENCE", "source": source, "as_of": as_of, "items": items}


class MarketNewsCache:
    """Short-TTL Redis cache for authoritative 7x24 financial market wires (no unbounded DB growth)."""

    def __init__(self, cache_redis: Redis, lock_redis: Redis, source: MarketNewsSource | None):
        self.cache_redis = cache_redis
        self.lock_redis = lock_redis
        self.source = source

    def read(self, *, query: str | None = None, limit: int = 10) -> dict[str, Any]:
        if self.source is None:
            return {"status": "NO_EVIDENCE", "source": "cailianpress_wire", "as_of": None, "items": []}

        cache_key = "news:global:cls"
        raw = self.cache_redis.get(cache_key)
        data: dict[str, Any] | None = json.loads(raw) if raw else None

        if data is None and not self.cache_redis.exists("news:global:retry"):
            lock = self.lock_redis.lock("lock:sync:news:global", timeout=20, blocking_timeout=12)
            if lock.acquire():
                try:
                    raw = self.cache_redis.get(cache_key)
                    if raw:
                        data = json.loads(raw)
                    else:
                        try:
                            data = self.source.fetch(25)
                            ttl = _env_int("COPILOT_MARKET_NEWS_TTL_SECONDS", DEFAULT_MARKET_NEWS_TTL_SECONDS)
                            if data.get("status") == "OK":
                                self.cache_redis.set(cache_key, json.dumps(data, ensure_ascii=False), ex=ttl)
                            else:
                                self.cache_redis.set("news:global:retry", "1", ex=60)
                        except (SourceFailure, Exception) as exc:
                            logger.warning("Global market news sync failed (%s)", type(exc).__name__)
                            self.cache_redis.set("news:global:retry", "1", ex=60)
                            data = None
                finally:
                    try:
                        lock.release()
                    except LockNotOwnedError:
                        pass

        if not data or not data.get("items"):
            return {"status": "NO_EVIDENCE", "source": "cailianpress_wire", "as_of": None, "items": []}

        items = list(data["items"])
        if query and query.strip():
            terms = [t for t in re.split(r"[\s,，、]+", query.strip().lower()) if t]
            matched = [
                it for it in items
                if any(term in (it["title"] + " " + it["summary"]).lower() for term in terms)
            ]
            # If strict query matched nothing in the latest wire window, still return top headlines flagged cleanly.
            if matched:
                items = matched

        sliced = items[:limit]
        return {
            "status": "OK" if sliced else "NO_EVIDENCE",
            "source": data.get("source") or "cailianpress_wire",
            "as_of": data.get("as_of"),
            "items": sliced,
        }


def resolve_asset_type(catalog: SymbolCatalog | None, symbol: str) -> str:
    if catalog is not None:
        listing = catalog.get(symbol)
        if listing is not None:
            return listing.asset_type
    return infer_asset_type(symbol)
