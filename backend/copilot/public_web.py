"""Search provider summaries only. Result URLs are citations, never fetch targets."""

import os
from datetime import datetime
from typing import Any
from uuid import uuid4

import httpx

from .deadline import deadline_scope, post_json, remaining, timeout_for
from .market import SHANGHAI

ENDPOINTS = {"tavily": "https://api.tavily.com/search", "bocha": "https://api.bochaai.com/v1/web-search"}
OFFICIAL = ("cninfo.com.cn", "szse.cn", "sse.com.cn", "csrc.gov.cn", "bse.cn")


def _published(value):
    try:
        ts = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None, "unknown"
    if not ts.tzinfo:
        ts = ts.replace(tzinfo=SHANGHAI)
    return ts.isoformat(), "date_only" if len(value) <= 10 else "timestamp"


def _items(rows, provider, now, limit):
    candidates = []
    company = os.getenv("COPILOT_COMPANY_DOMAINS", "").lower().split(",")
    domains = tuple("." + d.strip() for d in (*OFFICIAL, *company) if d.strip())
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        title = row.get("title") or row.get("name")
        parts = (row.get("content"), row.get("summary"), row.get("snippet"))
        text = next((v for v in parts if isinstance(v, str) and v.strip()), None)
        url = row.get("url")
        if not all(isinstance(v, str) and v.strip() for v in (title, text, url)):
            continue
        try:
            link = httpx.URL(url.strip())
        except httpx.InvalidURL:
            continue
        if link.scheme not in ("https", "http") or not link.host or link.userinfo:
            continue
        ts, precision = _published(row.get("published_date") or row.get("datePublished"))
        url = str(link)
        candidates.append({
            "document_id": str(uuid4()), "provider": provider, "title": title.strip(),
            "requested_url": url, "final_url": url, "source_url": url,
            "source_domain": link.host, "source_name": link.host, "excerpt": text.strip()[:4000],
            "published_at": ts, "published_precision": precision, "retrieved_at": now,
            "source_category": "public_web", "content_kind": "web_page",
        })
    candidates.sort(key=lambda x: not ("." + x["source_domain"]).endswith(domains))
    urls, texts, items = set(), set(), []
    for item in candidates:
        url = item["source_url"].partition("#")[0]
        text = "".join(item["excerpt"].split())
        if url not in urls and text not in texts:
            urls.add(url)
            texts.add(text)
            items.append(item)
            if len(items) == limit:
                break
    return items


def search_web(query: str, *, limit: int = 5, provider: str | None = None) -> dict[str, Any]:
    mode = (provider or os.getenv("COPILOT_SEARCH_PROVIDER", "auto")).strip().lower()
    if mode not in ("auto", *ENDPOINTS):
        raise ValueError("invalid_search_provider")
    result = None
    providers = ("tavily", "bocha") if mode == "auto" else (mode,)
    for name in providers:
        key = os.getenv(f"{name.upper()}_API_KEY", "").strip()
        if not key:
            continue
        url = os.getenv(f"{name.upper()}_API_URL") or ENDPOINTS[name]
        body = (
            {"api_key": key, "query": query, "max_results": limit, "search_depth": "basic",
             "include_raw_content": False, "include_published_date": True}
            if name == "tavily" else {"query": query, "summary": True, "count": limit}
        )
        cap = timeout_for("external")
        try:
            with deadline_scope(cap), httpx.Client() as client:
                data = post_json(client, url, cap=cap, json=body, headers={"Authorization": f"Bearer {key}"})
            rows = data["results"] if name == "tavily" else data["data"]["webPages"]["value"]
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, TimeoutError):
            remaining(cap)  # Never retry past the enclosing turn deadline.
            rows = []
        now = datetime.now(SHANGHAI).isoformat()
        items = _items(rows, name, now, limit)
        result = {
            "status": "OK" if items else "NO_EVIDENCE", "provider": name,
            "query": query, "as_of": now, "items": items,
        }
        if items:
            return result
    if result is None:
        raise ValueError("public_web_search_unconfigured")
    return result


def web_items(db, listing, fetch, end, *, query: str | None = None) -> list[dict[str, Any]]:
    from .research_sources import visible

    question = f"{listing.name} {query or ''}".strip()
    pages = fetch(lambda: search_web(question))["items"]
    return [
        page for page in pages
        if visible(page["published_at"], end, page["published_precision"])
        and any(k in page["title"] + page["excerpt"] for k in (listing.name, listing.symbol[:6]))
    ]
