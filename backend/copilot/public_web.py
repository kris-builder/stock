"""Search endpoints are operator-controlled. Every result hop is untrusted."""

import hashlib
import ipaddress
import os
import re
import socket
from datetime import datetime
from time import monotonic
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from psycopg.types.json import Jsonb

from .deadline import remaining
from .market import SHANGHAI


def public_ip(value):
    ip = ipaddress.ip_address(value)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local)


def resolve(host, timeout):
    if os.getenv("COPILOT_PUBLIC_DNS") == "google":
        try:
            return [str(ipaddress.ip_address(host))]
        except ValueError:
            pass
        resp = httpx.get(
            "https://dns.google/resolve", params={"name": host, "type": "A"}, timeout=timeout, trust_env=False
        )
        return [x["data"] for x in resp.json().get("Answer", []) if x["type"] == 1]
    return [i[4][0] for i in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]


def download(url, *, admin=False, limit=None):
    limit = limit or int(os.getenv("COPILOT_WEB_MAX_BYTES", "32000000"))
    stop = monotonic() + float(os.getenv("COPILOT_WEB_TIMEOUT", "20"))
    with httpx.Client(trust_env=False, follow_redirects=False) as client:
        for _ in range(int(os.getenv("COPILOT_WEB_REDIRECTS", "4")) + 1):
            u = httpx.URL(url)
            if u.scheme not in ("https", "http") or not u.host or u.userinfo or "%" in u.host:
                raise ValueError("unsafe_url")
            headers = {"Accept-Encoding": "identity", "User-Agent": "Mozilla/5.0 (compatible; Research/1.0)"}
            target = u
            if not admin:
                addresses = resolve(u.host, remaining(stop - monotonic()))
                if not addresses or not all(map(public_ip, addresses)):
                    raise ValueError("unsafe_address")
                target = u.copy_with(host=addresses[0])
                headers["Host"] = u.netloc.decode()
                headers["Connection"] = "close"
            with client.stream(
                "GET",
                target,
                headers=headers,
                extensions={"sni_hostname": u.raw_host.decode()},
                timeout=remaining(stop - monotonic()),
            ) as r:
                if r.is_redirect and not admin:
                    location = r.headers.get("location")
                    if not location:
                        raise ValueError("missing_location")
                    url = urljoin(str(u), location)
                    continue
                r.raise_for_status()
                if r.headers.get("content-encoding", "").strip().lower() not in ("", "identity"):
                    raise ValueError("unsupported_encoding")
                body = bytearray()
                for chunk in r.iter_raw():
                    remaining(stop - monotonic())
                    if len(body) + len(chunk) > limit:
                        raise ValueError("too_large")
                    body.extend(chunk)
                return bytes(body), str(u)
    raise ValueError("redirect_limit")


def rank(url):
    host = urlsplit(url).hostname or ""
    for i, domains in enumerate(
        [
            ("cninfo.com.cn", "szse.cn", "sse.com.cn", "csrc.gov.cn", "bse.cn"),
            tuple(os.getenv("COPILOT_COMPANY_DOMAINS", "").split(",")),
            ("eastmoney.com", "cls.cn", "cs.com.cn"),
        ]
    ):
        if any(d and (host == d or host.endswith("." + d)) for d in domains):
            return i
    return 3


def search(symbol, name):
    import json

    provider = os.getenv("COPILOT_WEB_SEARCH_PROVIDER")
    q = f"{symbol[:6]} {name} 年报"
    if provider == "searxng" and os.getenv("COPILOT_SEARXNG_URL"):
        endpoint = os.environ["COPILOT_SEARXNG_URL"].rstrip("/") + "/search"
        raw, _ = download(
            str(httpx.URL(endpoint, params={"q": q, "format": "json"})), admin=True, limit=2000000
        )
        urls = [x["url"] for x in json.loads(raw)["results"]]
    elif provider == "bing":
        raw, _ = download(
            str(httpx.URL("https://cn.bing.com/search", params={"q": q})), admin=True, limit=2000000
        )
        urls = [a["href"] for a in BeautifulSoup(raw, "lxml").select("li.b_algo h2 a[href]")]
    else:
        raise ValueError("public_web_search_unconfigured")
    if not urls:
        raise ValueError("snippet_only")
    return sorted(dict.fromkeys(urls), key=rank)


def parse_page(raw, host=""):
    soup = BeautifulSoup(raw, "lxml")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for t in soup.select("script,style,nav,footer,noscript"):
        t.decompose()
    text = (soup.article or soup.body or soup).get_text(" ", strip=True)
    if len(text) < 40 or "enable javascript" in text.lower():
        raise ValueError("dynamic_shell")
    tag = soup.select_one(
        'meta[property="article:published_time"],meta[name="publishdate"],time[itemprop="datePublished"][datetime],meta[name="PubDate"]'
    )
    value = tag.get("content", tag.get("datetime", "")) if tag else ""
    if not value and host in ("catl.com", "www.catl.com"):
        # The issuer's news template keeps the release date beside the article heading.
        date_node = soup.select_one(".mc_e3s1_hd .mc_e3s1_date")
        value = date_node.get_text(strip=True) if date_node else ""
    if not value:
        m = re.search(
            r"发布(?:时间|日期)[：:]?\s*(20\d\d[-/年]\d{2}[-/月]\d{2}日?(?:\s+\d\d:\d\d)?)", text[:500]
        )
        value = m[1] if m else ""
    ts = None
    if value:
        try:
            ts = datetime.fromisoformat(value)
        except ValueError:
            ts = None
        if ts and not ts.tzinfo:
            ts = ts.replace(tzinfo=SHANGHAI)
    return {
        "title": title,
        "excerpt": text[:4000],
        "published_at": ts,
        "published_precision": ("timestamp" if ":" in value else "date_only") if ts else "unknown",
    }


def fetch_page(url):
    raw, final = download(url, limit=4000000)
    host = urlsplit(final).hostname
    return dict(
        parse_page(raw, host),
        requested_url=url,
        final_url=final,
        source_url=final,
        source_domain=host,
        source_name=host,
        fetch_status="parsed",
        retrieved_at=datetime.now(SHANGHAI),
        content_sha256=hashlib.sha256(raw).hexdigest(),
        escalation_signals=[],
    )


def web_items(db, listing, fetch, end):
    from .research_sources import visible

    results = {}
    errors = []
    for url in fetch(lambda: search(listing.symbol, listing.name))[
        : int(os.getenv("COPILOT_WEB_PAGES", "3"))
    ]:
        try:
            page = fetch(lambda url=url: fetch_page(url))
        except (ValueError, httpx.HTTPError, OSError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else "fetch_failed"
            errors.append(reason)
            page = {
                "requested_url": url,
                "published_precision": "unknown",
                "fetch_status": "fetch_failed",
                "escalation_signals": [reason],
            }
        keys = [
            "requested_url",
            "final_url",
            "source_domain",
            "source_name",
            "title",
            "published_at",
            "published_precision",
            "fetch_status",
            "content_sha256",
            "excerpt",
        ]
        with db.connect() as c:
            row = c.execute(
                "insert into public_web_document(symbol,"
                + ",".join(keys)
                + ",escalation_signals) values(%s,"
                + ",".join(["%s"] * len(keys))
                + ",%s) returning id",
                (listing.symbol, *(page.get(k) for k in keys), Jsonb(page["escalation_signals"])),
            ).fetchone()
        if not visible(page.get("published_at"), end, page["published_precision"]) or not page.get("title"):
            continue
        if not any(k in page["title"] + page["excerpt"] for k in (listing.name, listing.symbol[:6])):
            continue
        page.update(
            document_id=str(row["id"]),
            source_category="public_web",
            content_kind="web_page",
            paragraph_index=1,
        )
        key = re.sub(r"\s", "", page["excerpt"])
        if key not in results or results[key]["published_at"] > page["published_at"]:
            results[key] = page
    if not results:
        raise ValueError(errors[0] if errors else "snippet_only")
    return list(results.values())
