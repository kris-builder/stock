"""SQL disclosure directory and content-addressed local PDFs."""

import hashlib
import os
import re
from datetime import date, time
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs, urlsplit

import httpx
from psycopg.types.json import Jsonb

from .deadline import deadline_scope, remaining, timeout_for
from .market import SHANGHAI
from .pdf_worker import VERSION, extract


def download_pdf(url: str, *, max_bytes: int = 32_000_000) -> tuple[bytes, str]:
    try:
        target = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise ValueError("unverified_attachment") from exc
    if target.scheme != "https" or target.netloc != b"static.cninfo.com.cn" or target.userinfo:
        raise ValueError("unverified_attachment")
    cap = timeout_for("pdf")
    with (
        deadline_scope(cap),
        httpx.Client(follow_redirects=False) as client,
        client.stream("GET", target, timeout=remaining(cap)) as response,
    ):
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            remaining(cap)
            if len(body) + len(chunk) > max_bytes:
                raise ValueError("too_large")
            body.extend(chunk)
        return bytes(body), str(response.url)


def download(url: str):
    """Shared entry point for proactive refresh and on-demand disclosures."""
    return download_pdf(url)


def cninfo(code, start, end, limit):
    cap = timeout_for("external")
    with httpx.Client() as client:
        response = client.get("https://www.cninfo.com.cn/new/data/szse_stock.json", timeout=remaining(cap))
        response.raise_for_status()
        stocks = response.json()["stockList"]
        org = next(s["orgId"] for s in stocks if s["code"] == code)

        def day(s):
            return f"{s[:4]}-{s[4:6]}-{s[6:]}"

        rows = []
        for i in range(1, (limit + 29) // 30 + 1):
            r = client.post(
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
                timeout=remaining(cap),
            )
            r.raise_for_status()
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


def pdf_dir():
    return Path(os.getenv("COPILOT_DISCLOSURES_DIR") or ".data/disclosures").resolve()


def read_pdf(doc):
    if not doc or not doc.get("file_path"):
        return None
    try:
        path = Path(doc["file_path"]).resolve(strict=True)
        if path.parent != pdf_dir() or path.name != doc["content_sha256"] + ".pdf":
            return None
        raw = path.read_bytes()
    except (OSError, RuntimeError, ValueError):
        return None
    return raw if hashlib.sha256(raw).hexdigest() == doc["content_sha256"] else None


def save_pdf(raw, sha):
    root = pdf_dir()
    root.mkdir(parents=True, exist_ok=True)
    path = root / (sha + ".pdf")
    tmp_path = None
    try:
        with NamedTemporaryFile(dir=root, delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(raw)
        os.replace(tmp_path, path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return str(path)


def store(db, row, url, final, raw, pages, error=None):
    sha = hashlib.sha256(raw).hexdigest()
    path = save_pdf(raw, sha)
    with db.connect() as c:
        c.execute("select id from announcement_directory where id=%s for update", (row["id"],))
        existing = c.execute(
            "select id,content_version,content_sha256,retrieved_at,file_path from announcement_document where directory_id=%s and content_sha256=%s and parser_version=%s",
            (row["id"], sha, VERSION),
        ).fetchone()
        if existing:
            if existing.pop("file_path") != path:
                c.execute("update announcement_document set file_path=%s where id=%s", (path, existing["id"]))
            return existing
        doc = c.execute(
            """insert into announcement_document(directory_id,content_version,content_sha256,file_path,requested_url,final_url,parse_status,parser_version,page_count,table_count,char_count,error_code)
        values(%s,(select count(*)+1 from announcement_document where directory_id=%s),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        returning id,content_version,content_sha256,retrieved_at""",
            (
                row["id"],
                row["id"],
                sha,
                path,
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
            c.execute(
                f"insert into announcement_chunk({fields},parent_id,chunk_index) values({sql},NULL,%s)",
                (*args, num),
            )
        return doc


def page_excerpt(pages, terms):
    best = None
    score = 0
    terms = [term.lower() for term in terms]
    for number, page in enumerate(pages, 1):
        text = page["text"]
        lower = text.lower()
        for term in terms:
            match = SequenceMatcher(None, lower, term, autojunk=False).find_longest_match()
            # Keep short keywords intact. Longer questions can include surrounding prose.
            if match.size <= score or match.size < max(min(len(term), 3), (len(term) + 1) // 2):
                continue
            score = match.size
            best = {
                "page_number": number,
                "paragraph_index": text.count("\n", 0, match.a) + 1,
                "excerpt": text[max(0, match.a - 100) : match.a + match.size + 100].strip(),
            }
    return best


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
    keywords = re.sub(
        r"20\d\d|年度报告|年报|重大披露|公告|披露|原表|原文|正文|页码|在哪一?页|哪一?页|是多少|的|里",
        " ",
        q,
    )
    terms = re.findall(r"\w{2,}", keywords)
    if not terms and not re.search("原表|原文|正文|页码|哪一?页", q):
        return [base]
    try:
        with db.connect() as c:
            prior = c.execute(
                """select id,content_version,content_sha256,retrieved_at,file_path,requested_url,final_url,parser_version
                from announcement_document
                where directory_id=%s and parse_status='parsed' and (content_version=1 or retrieved_at<=%s)
                order by content_version desc limit 1""",
                (row["id"], end),
            ).fetchone()
        raw = read_pdf(prior)
        if raw is None:
            url = attachment_url(row)
            if urlsplit(url).hostname != "static.cninfo.com.cn" or not url.startswith("https://"):
                raise ValueError("unverified_attachment")
            raw, final = fetch(lambda: download(url))
            prior = None
        else:
            url, final = prior["requested_url"], prior["final_url"]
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
        if prior and prior["parser_version"] == VERSION:
            doc = {k: prior[k] for k in ("id", "content_version", "content_sha256", "retrieved_at")}
        else:
            doc = store(db, row, url, final, raw, pages)
        if doc["content_version"] > 1 and doc["retrieved_at"] > end:
            return [dict(base, gap="revision_after_cutoff")]
    except (httpx.HTTPError, OSError, ValueError) as e:
        return [dict(base, gap=str(e) if isinstance(e, ValueError) else "fetch_failed")]
    evidence = dict(base, **doc, document_id=str(doc["id"]), directory=False, source_url=final)
    for p in pages:
        cell = p.get("cell")
        if cell and "现金流" in q and not re.search("母公司|投资活动|筹资活动|单季|环比", q):
            return [
                dict(
                    evidence,
                    cell=cell,
                    page_number=cell["page_number"],
                    paragraph_index=cell["paragraph_index"],
                    excerpt=" ".join([cell["row"], cell["current"], cell["prior"], cell["unit"]]),
                )
            ]
    hit = page_excerpt(pages, terms)
    if hit:
        return [dict(evidence, **hit)]
    gap = "missing_keyword" if any(p["text"].strip() for p in pages) else "empty_or_scanned"
    return [dict(base, gap=gap)]
