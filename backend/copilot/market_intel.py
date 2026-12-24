from __future__ import annotations

import hashlib
import inspect
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from redis import Redis
from redis.exceptions import LockNotOwnedError

from .catalog import SymbolCatalog, infer_asset_type
from .market import SHANGHAI
from .sources import akshare_request

logger = logging.getLogger(__name__)

DEFAULT_ETF_PROFILE_TTL_SECONDS = 86_400
DEFAULT_MARKET_NEWS_TTL_SECONDS = 300
DEFAULT_KEYWORD_NEWS_TTL_SECONDS = 300
DEFAULT_SYMBOL_NEWS_SYNC_LIMIT = 8
DEFAULT_RETRY_COOLDOWN_SECONDS = 120

_QUARTER_PERIOD_RE = re.compile(r"(\d{4})年\s*([1-4])\s*季度")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_QUARTER_END_MMDD = {"1": "03-31", "2": "06-30", "3": "09-30", "4": "12-31"}


def _quarter_end_iso(period_text: str | None) -> str | None:
    if not period_text:
        return None
    match = _QUARTER_PERIOD_RE.search(period_text)
    if not match:
        return None
    return f"{match.group(1)}-{_QUARTER_END_MMDD[match.group(2)]}"


def _accepts_kwarg(fn: Any, name: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == name:
            return True
    return False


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


def _parse_published_at(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("/", "-")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.astimezone(SHANGHAI) if dt.tzinfo else dt.replace(tzinfo=SHANGHAI)


def _normalize_title_key(title: str) -> str:
    return re.sub(r"\s+", "", title).strip().lower()


@dataclass(frozen=True)
class AnnouncementSyncItem:
    title: str
    published_at: datetime
    source_name: str
    source_url: str
    content_markdown: str
    metadata: dict | None = None


class EtfProfileSource(Protocol):
    def fetch(self, symbol: str, *, year: int | None = None) -> dict[str, Any]: ...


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
    def fetch(self, limit: int, *, query: str | None = None) -> dict[str, Any]: ...


class AKShareEtfProfile:
    def fetch(self, symbol: str, *, year: int | None = None) -> dict[str, Any]:
        code, exchange = symbol.split(".")
        raw = akshare_request("etf_profile", 25, code=code, exchange=exchange, year=year)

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
            dates = [
                str(r.get("截止时间") or "").strip()[:10]
                for r in industry_rows
                if _ISO_DATE_RE.fullmatch(str(r.get("截止时间") or "").strip()[:10])
            ]
            latest_ind_date = max(dates) if dates else None
        filtered_ind = [
            r for r in industry_rows
            if latest_ind_date is not None and str(r.get("截止时间") or "").strip()[:10] == latest_ind_date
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
            if _ISO_DATE_RE.fullmatch(div_date):
                dividends.append({"date": div_date, "cumulative_dividend": cumulative})

        holdings_as_of = _quarter_end_iso(latest_quarter)
        div_as_of = None if year is not None else max((d["date"] for d in dividends if d.get("date")), default=None)
        date_candidates = [d for d in (latest_ind_date, holdings_as_of, div_as_of) if d]
        as_of = max(date_candidates) if date_candidates else latest_quarter
        has_evidence = bool(top_holdings or industry_allocation) if year is not None else bool(
            top_holdings or industry_allocation or dividends
        )
        result: dict[str, Any] = {
            "status": "OK" if has_evidence else "NO_EVIDENCE",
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
        if year is not None:
            result["requested_year"] = year
        return result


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

    def read(self, symbol: str, *, year: int | None = None) -> dict[str, Any]:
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

        scope = str(year) if year is not None else "latest"
        cache_key = f"etf:profile:{symbol}:{scope}"
        cached = self.cache_redis.get(cache_key)
        if cached:
            data = json.loads(cached)
            data.setdefault("name", name)
            return data

        retry_key = f"etf:retry:{symbol}:{scope}"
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

        lock = self.lock_redis.lock(f"lock:sync:etf:{symbol}:{scope}", timeout=35, blocking_timeout=25)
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
                if _accepts_kwarg(self.source.fetch, "year"):
                    profile = self.source.fetch(symbol, year=year)
                else:
                    profile = self.source.fetch(symbol)
            except Exception as exc:
                logger.debug("Provider failed",exc_info=True)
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
        news_limit = min(30, _env_int("COPILOT_SYMBOL_NEWS_SYNC_LIMIT", DEFAULT_SYMBOL_NEWS_SYNC_LIMIT, minimum=0))
        raw_items = akshare_request(
            "announcements",
            25,
            code=code,
            asset_type=asset_type,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
            news_limit=news_limit,
        )
        items: list[AnnouncementSyncItem] = []
        seen_titles: set[str] = set()
        disclosure_count = 0
        news_count = 0
        for entry in raw_items or []:
            kind = entry.get("kind")
            row = entry.get("row") or {}
            field = {"fund_announcement": "公告日期", "cninfo_disclosure": "公告时间",
                     "eastmoney_news": "发布时间"}.get(kind)
            pub = _parse_published_at(row.get(field)) if field else None
            if kind=="cninfo_disclosure" and row.get("announcementTime"):
                pub=datetime.fromtimestamp(int(row["announcementTime"])/1000,SHANGHAI)
            if pub is None:
                continue
            if kind == "fund_announcement":
                if disclosure_count >= limit:
                    continue
                title = str(row.get("公告标题") or "").strip()
                if not title:
                    continue
                key = _normalize_title_key(title)
                if key in seen_titles:
                    continue
                seen_titles.add(key)
                fund_name = str(row.get("基金名称") or symbol).strip()
                report_id = str(row.get("报告ID") or "").strip()
                url = (
                    f"https://np-cnotice-fund.eastmoney.com/api/content/ann?art_code={report_id}"
                    if report_id
                    else f"https://fundf10.eastmoney.com/jjgg_{code}.html"
                )
                body = f"# {title}\n\n基金：{fund_name}（{symbol}），公告日期：{pub.date().isoformat()}。该条为东方财富披露的公开基金公告。"
                items.append(AnnouncementSyncItem(title, pub, "东方财富基金公告", url, body))
                disclosure_count += 1
            elif kind == "cninfo_disclosure":
                if disclosure_count >= limit:
                    continue
                title = str(row.get("公告标题") or "").strip()
                if not title:
                    continue
                key = _normalize_title_key(title)
                if key in seen_titles:
                    continue
                seen_titles.add(key)
                url = str(row.get("公告链接") or f"https://www.cninfo.com.cn/new/disclosure/stock?stockCode={code}").strip()
                short_name = str(row.get("简称") or symbol).strip()
                body = f"# {title}\n\n标的：{short_name}（{symbol}），披露时间：{pub.date().isoformat()}。来源：巨潮资讯网法定信息披露。"
                items.append(AnnouncementSyncItem(title, pub, "巨潮资讯", url, body, row if row.get("adjunctUrl") else None))
                disclosure_count += 1
            elif kind == "eastmoney_news":
                if news_count >= news_limit:
                    continue
                title = str(row.get("新闻标题") or "").strip()
                content = str(row.get("新闻内容") or "").strip()
                if not title:
                    continue
                key = _normalize_title_key(title)
                if key in seen_titles:
                    continue
                seen_titles.add(key)
                src = str(row.get("文章来源") or "东方财富资讯").strip()
                url = str(row.get("新闻链接") or f"https://so.eastmoney.com/news/s?keyword={code}").strip()
                body = f"# {title}\n\n{content}" if content else f"# {title}\n\n发布时间：{pub.date().isoformat()}。"
                items.append(AnnouncementSyncItem(title, pub, src, url, body, {"media":True}))
                news_count += 1
        return items


class AKShareMarketNews:
    """Fetch Cailianpress 7x24 wire (primary) or Eastmoney keyword financial news via AKShare."""

    def fetch(self, limit: int, *, query: str | None = None) -> dict[str, Any]:
        cleaned_query = query.strip() if isinstance(query, str) and query.strip() else None
        payload = akshare_request("market_news", 15, limit=limit, query=cleaned_query)
        source = payload.get("source") or ("eastmoney_news_search" if cleaned_query else "cailianpress_wire")
        rows = payload.get("rows") or []
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            title = str(row.get("新闻标题") or row.get("标题") or "").strip()
            body = str(row.get("新闻内容") or row.get("内容") or row.get("摘要") or "").strip()
            if not title and not body:
                continue
            dedup_key = _normalize_title_key(title or body[:40])
            if dedup_key in seen:
                continue
            if "发布日期" in row:
                pub_str = f"{row.get('发布日期') or ''} {row.get('发布时间') or ''}".strip()
            else:
                pub_str = str(row.get("发布时间") or "").strip()
            pub_dt = _parse_published_at(pub_str)
            if pub_dt is None:
                continue
            seen.add(dedup_key)
            if source == "eastmoney_news_search":
                src_name = str(row.get("文章来源") or "东方财富资讯").strip()
                url = str(row.get("新闻链接") or f"https://so.eastmoney.com/news/s?keyword={cleaned_query or ''}").strip()
            else:
                src_name = "财联社电报" if source == "cailianpress_wire" else "东方财富快讯"
                url = str(row.get("链接") or "https://www.cls.cn/telegraph").strip()
            items.append({
                "title": title or body[:36],
                "summary": body[:280],
                "published_at": pub_dt.isoformat(),
                "source_name": src_name,
                "source_url": url,
            })
        items.sort(key=lambda it: it["published_at"], reverse=True)
        items = items[:limit]
        as_of = items[0]["published_at"] if items else None
        return {"status": "OK" if items else "NO_EVIDENCE", "source": source, "as_of": as_of, "items": items}


class MarketNewsCache:
    """Short-TTL Redis cache for authoritative 7x24 market wires and keyword financial news search."""

    def __init__(self, cache_redis: Redis, lock_redis: Redis, source: MarketNewsSource | None):
        self.cache_redis = cache_redis
        self.lock_redis = lock_redis
        self.source = source

    def _read_cached(
        self,
        *,
        cache_key: str,
        retry_key: str,
        lock_key: str,
        ttl_env: str,
        default_ttl: int,
        fetch_fn: Any,
    ) -> dict[str, Any] | None:
        raw = self.cache_redis.get(cache_key)
        data: dict[str, Any] | None = json.loads(raw) if raw else None
        if data is not None or self.cache_redis.exists(retry_key):
            return data

        lock = self.lock_redis.lock(lock_key, timeout=20, blocking_timeout=12)
        if not lock.acquire():
            return None
        try:
            raw = self.cache_redis.get(cache_key)
            if raw:
                return json.loads(raw)
            try:
                data = fetch_fn()
                ttl = _env_int(ttl_env, default_ttl)
                if data and data.get("status") == "OK":
                    self.cache_redis.set(cache_key, json.dumps(data, ensure_ascii=False), ex=ttl)
                else:
                    self.cache_redis.set(retry_key, "1", ex=60)
                return data
            except Exception as exc:
                logger.debug("Provider failed",exc_info=True)
                logger.warning("Market news sync failed for %s (%s)", cache_key, type(exc).__name__)
                self.cache_redis.set(retry_key, "1", ex=60)
                return None
        finally:
            try:
                lock.release()
            except LockNotOwnedError:
                pass

    def _read_global_wire(self) -> dict[str, Any] | None:
        assert self.source is not None
        return self._read_cached(
            cache_key="news:global:cls",
            retry_key="news:global:retry",
            lock_key="lock:sync:news:global",
            ttl_env="COPILOT_MARKET_NEWS_TTL_SECONDS",
            default_ttl=DEFAULT_MARKET_NEWS_TTL_SECONDS,
            fetch_fn=lambda: self.source.fetch(25),
        )

    def _read_keyword_news(self, query: str) -> dict[str, Any] | None:
        assert self.source is not None
        if not _accepts_kwarg(self.source.fetch, "query"):
            return None
        digest = hashlib.sha1(query.lower().encode("utf-8")).hexdigest()[:16]
        return self._read_cached(
            cache_key=f"news:kw:{digest}",
            retry_key=f"news:kw:retry:{digest}",
            lock_key=f"lock:sync:news:kw:{digest}",
            ttl_env="COPILOT_KEYWORD_NEWS_TTL_SECONDS",
            default_ttl=DEFAULT_KEYWORD_NEWS_TTL_SECONDS,
            fetch_fn=lambda: self.source.fetch(25, query=query),
        )

    def read(self, *, query: str | None = None, limit: int = 10) -> dict[str, Any]:
        if self.source is None:
            return {"status": "NO_EVIDENCE", "source": "cailianpress_wire", "as_of": None, "matched_count": 0, "items": []}

        cleaned_query = query.strip() if isinstance(query, str) and query.strip() else None
        if not cleaned_query:
            data = self._read_global_wire()
            if not data or not data.get("items"):
                return {"status": "NO_EVIDENCE", "source": "cailianpress_wire", "as_of": None, "matched_count": 0, "items": []}
            items = sorted(data["items"], key=lambda it: str(it.get("published_at") or ""), reverse=True)
            sliced = items[:limit]
            return {
                "status": "OK" if sliced else "NO_EVIDENCE",
                "source": data.get("source") or "cailianpress_wire",
                "as_of": sliced[0].get("published_at") if sliced else data.get("as_of"),
                "matched_count": len(items),
                "items": sliced,
            }

        kw_data = self._read_keyword_news(cleaned_query)
        wire_data = self._read_global_wire()

        terms = [t for t in re.split(r"[\s,，、]+", cleaned_query.lower()) if t]
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _append_unique(candidates: list[dict[str, Any]]) -> None:
            for it in candidates:
                title = str(it.get("title") or "").strip()
                summary = str(it.get("summary") or "").strip()
                key = _normalize_title_key(title or summary[:40])
                if not key or key in seen:
                    continue
                seen.add(key)
                merged.append(it)

        if kw_data and kw_data.get("items"):
            _append_unique(list(kw_data["items"]))
        if wire_data and wire_data.get("items"):
            wire_matched = [
                it for it in wire_data["items"]
                if any(term in (str(it.get("title") or "") + " " + str(it.get("summary") or "")).lower() for term in terms)
            ]
            _append_unique(wire_matched)

        merged.sort(key=lambda it: str(it.get("published_at") or ""), reverse=True)
        sliced = merged[:limit]
        if kw_data and kw_data.get("items"):
            source = kw_data.get("source") or "eastmoney_news_search"
        else:
            source = (wire_data or {}).get("source") or "cailianpress_wire"
        return {
            "status": "OK" if sliced else "NO_EVIDENCE",
            "source": source,
            "query": cleaned_query,
            "matched_count": len(merged),
            "as_of": sliced[0].get("published_at") if sliced else None,
            "items": sliced,
        }


def resolve_asset_type(catalog: SymbolCatalog | None, symbol: str) -> str:
    if catalog is not None:
        listing = catalog.get(symbol)
        if listing is not None:
            return listing.asset_type
    return infer_asset_type(symbol)
