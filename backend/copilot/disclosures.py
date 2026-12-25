"""SQL disclosure directory and immutable PDF materialization."""

import hashlib
import re
from datetime import date, datetime, time
from urllib.parse import parse_qs, urlsplit

import httpx
from psycopg.types.json import Jsonb

from .market import SHANGHAI
from .pdf_worker import VERSION, extract
from .public_web import download


def cninfo(code, start, end, limit):
    import requests

    stocks = requests.get("https://www.cninfo.com.cn/new/data/szse_stock.json", timeout=6).json()["stockList"]
    org = next(s["orgId"] for s in stocks if s["code"] == code)

    def day(s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"

    rows = []
    for i in range(1, (limit + 29) // 30 + 1):
        r = requests.post(
            "https://www.cninfo.com.cn/new/hisAnnouncement/query",
            data={
                "pageNum": i,
                "pageSize": 30,
                "column": "szse",
                "tabName": "fulltext",
                "stock": f"{code},{org}",
                "seDate": day(start) + "~" + day(end),
                "isHLtitle": "false",
            },
            timeout=8,
        )
        data = r.json()
        for a in data.get("announcements") or []:
            if a["secCode"] != code:
                continue
            url = f"https://www.cninfo.com.cn/new/disclosure/detail?stockCode={code}&announcementId={a['announcementId']}&orgId={org}"
            rows.append(
                {
                    "kind": "cninfo_disclosure",
                    "row": {**a, "公告标题": a["announcementTitle"], "公告链接": url, "简称": a["secName"]},
                }
            )
        if not data.get("hasMore"):
            break
    return rows[:limit]


def record(c, sym, item):
    a = item.metadata or {}
    m = re.search(r"(20\d\d)\s*年年度报告", item.title)
    attachment = a.get("adjunctUrl")
    c.execute(
        """insert into announcement_directory(symbol,title,announcement_type,source_name,detail_url,attachment_url,attachment_format,published_at,published_precision,report_period,external_id,metadata_json)
    values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    on conflict(symbol,detail_url,title,published_at) do update set attachment_url=coalesce(excluded.attachment_url,announcement_directory.attachment_url),metadata_json=excluded.metadata_json""",
        (
            sym,
            item.title,
            a.get("announcementType"),
            item.source_name,
            item.source_url,
            "https://static.cninfo.com.cn/" + attachment.lstrip("/") if attachment else None,
            a.get("adjunctType"),
            item.published_at,
            "timestamp"
            if a.get("announcementTime")
            and item.published_at.astimezone(SHANGHAI).time() != time.min
            else "date_only",
            date(int(m[1]), 12, 31) if m else None,
            a.get("announcementId"),
            Jsonb(a),
        ),
    )


def attachment_url(row):
    if row["attachment_url"]:
        return row["attachment_url"]
    u = urlsplit(row["detail_url"])
    if u.hostname != "www.cninfo.com.cn":
        raise ValueError("missing_attachment")
    aid = parse_qs(u.query).get("announcementId", [""])[0]
    if not aid.isdigit():
        raise ValueError("missing_attachment")
    return (
        "https://static.cninfo.com.cn/finalpage/"
        + row["published_at"].astimezone(SHANGHAI).date().isoformat()
        + "/"
        + aid
        + ".PDF"
    )


def store(db, row, url, final, raw, pages, error=None):
    sha = hashlib.sha256(raw).hexdigest()
    with db.connect() as c:
        c.execute("select id from announcement_directory where id=%s for update", (row["id"],))
        existing = c.execute(
            "select id,content_version,content_sha256,retrieved_at from announcement_document where directory_id=%s and content_sha256=%s and parser_version=%s",
            (row["id"], sha, VERSION),
        ).fetchone()
        if existing:
            return existing
        doc = c.execute(
            """insert into announcement_document(directory_id,content_version,content_sha256,raw_bytes,requested_url,final_url,parse_status,parser_version,page_count,table_count,char_count,error_code)
        values(%s,(select count(*)+1 from announcement_document where directory_id=%s),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        returning id,content_version,content_sha256,retrieved_at""",
            (
                row["id"],
                row["id"],
                sha,
                raw,
                url,
                final,
                error or "parsed",
                VERSION,
                len(pages),
                sum(len(p["tables"]) for p in pages),
                sum(len(p["text"]) for p in pages),
                error,
            ),
        ).fetchone()
        for num, p in enumerate(pages, 1):
            if not p["text"].strip():
                continue
            fields = "symbol,title,source_url,published_at,source_name,content_markdown,has_table,document_id,page_number,paragraph_index,content_version,table_metadata_json,source_category,content_kind,published_precision"
            args = (
                row["symbol"],
                row["title"],
                final,
                row["published_at"],
                row["source_name"],
                p["text"],
                bool(p["tables"]),
                doc["id"],
                num,
                1,
                doc["content_version"],
                Jsonb({"tables": p["tables"], "cell": p["cell"]} if p.get("cell") else p["tables"]),
                "official_disclosure",
                "full_text",
                row["published_precision"],
            )
            sql = ",".join(["%s"] * len(args))
            parent = c.execute(
                f"insert into announcement_parent({fields},parent_index) values({sql},%s) returning id",
                (*args, num),
            ).fetchone()
            c.execute(
                f"insert into announcement_chunk({fields},parent_id,chunk_index) values({sql},%s,%s)",
                (*args, parent["id"], num),
            )
        return doc


def original(db, service, sym, q, end, fetch):
    match = re.search(r"20\d\d", q)
    year = int(match[0]) if match else None

    kind = next(
        (
            k
            for k in (
                "第一季度报告",
                "第三季度报告",
                "半年度报告",
                "年度报告",
                "分红",
                "回购",
                "增持",
                "减持",
            )
            if k in q
        ),
        None,
    )
    if not kind and re.search("年报|现金流|原表", q):
        kind = "年度报告"

    def lookup():
        with db.connect() as c:
            return c.execute(
                """select * from announcement_directory where symbol=%s and source_category='official_disclosure'
            and published_precision!='unknown' and published_at<=%s and (published_at<%s or (published_precision='timestamp' and published_at<>%s))
            and (title like %s or (announcement_type=%s and %s::text is null)) and title not like '%%摘要%%' and title not like '%%英文%%'
            order by published_at desc limit 1""",
                (
                    sym,
                    end,
                    end.replace(hour=0, minute=0, second=0, microsecond=0),
                    end.replace(hour=0, minute=0, second=0, microsecond=0),
                    "%" + str(year or "") + "%" + (kind or "") + "%",
                    kind,
                    year,
                ),
            ).fetchone()

    row = lookup()
    if not row and service.announcements.sync_source:
        results = fetch(
            lambda: service.announcements.sync_source.fetch(
                sym,
                "stock",
                120,
                start_date=f"{year + 1}-01-01" if year else None,
                end_date=min(end.date(), date(year + 1, 6, 30)).isoformat()
                if year
                else end.date().isoformat(),
            )
        )
        with db.connect() as c:
            for item in results:
                if item.source_name == "巨潮资讯":
                    record(c, sym, item)
        row = lookup()
    if not row:
        return []
    base = {
        "title": row["title"],
        "source_url": row["detail_url"],
        "published_at": row["published_at"],
        "published_precision": row["published_precision"],
        "report_period": row["report_period"],
        "source_category": "official_disclosure",
        "directory": True,
        "excerpt": row["title"],
    }
    if not re.search("现金流|原表|原文|正文|页码|哪一?页|营收|利润|增长", q):
        return [base]
    try:
        url = attachment_url(row)
        if urlsplit(url).hostname != "static.cninfo.com.cn" or not url.startswith("https://"):
            raise ValueError("unverified_attachment")
        with db.connect() as c:
            prior = c.execute(
                """select raw_bytes,final_url from announcement_document
                where directory_id=%s and parse_status='parsed' and (content_version=1 or retrieved_at<=%s)
                order by content_version desc limit 1""",
                (row["id"], end),
            ).fetchone()
        if prior and end < datetime.now(SHANGHAI):
            raw, final = bytes(prior["raw_bytes"]), prior["final_url"]
        else:
            raw, final = fetch(lambda: download(url))
        if urlsplit(final).hostname != "static.cninfo.com.cn" or not final.startswith("https://"):
            raise ValueError("unverified_attachment")
        try:
            pages = fetch(lambda: extract(raw, year or (row["report_period"] and row["report_period"].year)))
        except ValueError as e:
            store(db, row, url, final, raw, [], str(e))
            raise
        identity = "".join(p["text"] for p in pages[:20])
        if not re.search(r"(?:股票|证券)代码[：:\s]*" + sym[:6] + r"(?!\d)", identity):
            return [dict(base, gap="issuer_mismatch")]
        doc = store(db, row, url, final, raw, pages)
        if doc["content_version"] > 1 and doc["retrieved_at"] > end:
            return [dict(base, gap="revision_after_cutoff")]
    except (httpx.HTTPError, OSError, ValueError) as e:
        return [dict(base, gap=str(e) if isinstance(e, ValueError) else "fetch_failed")]
    for p in pages:
        cell = p["cell"]
        if cell and "现金流" in q and not re.search("母公司|投资活动|筹资活动|单季|环比", q):
            return [
                dict(
                    base,
                    **doc,
                    document_id=str(doc["id"]),
                    directory=False,
                    source_url=final,
                    cell=cell,
                    page_number=cell["page_number"],
                    paragraph_index=cell["paragraph_index"],
                    excerpt=" ".join([cell["row"], cell["current"], cell["prior"], cell["unit"]]),
                )
            ]
    gap = "empty_or_scanned" if any(not p["text"].strip() for p in pages) else "missing_cell"
    return [dict(base, gap=gap)]
