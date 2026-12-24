"""Real PDF, public web, PostgreSQL, Redis and HTTP SSE. Controlled model fault."""

import hashlib
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.app import create_app
from backend.copilot.market_intel import AKShareAnnouncementSync
from backend.copilot.public_web import fetch_page, search
from backend.copilot.service import CopilotService
from backend.copilot.sources import Listing


class Catalog:
    def listings(self):
        return [Listing("300750.SZ", "宁德时代", "stock")]


class Model:
    def chat_stream(self, messages, tools):
        yield {"type": "delta", "delta": "营收增长"}
        yield {"type": "delta", "delta": "37%"}
        yield {"type": "done", "content": "营收增长37%", "finish_reason": "stop"}


def main():
    db = int(os.getenv("COPILOT_SMOKE_REDIS_DB", "13"))
    assert 1 <= db <= 15
    url = os.environ["DATABASE_URL"]
    schema = "smoke05b_" + uuid4().hex
    with psycopg.connect(url) as c:
        c.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
    s = CopilotService(
        make_conninfo(url, options=f"-c search_path={schema},public"),
        f"redis://127.0.0.1:6379/{db}",
        f"redis://127.0.0.1:6380/{db}",
        catalog_source=Catalog(),
    )
    assert s.cache_redis.ping() and s.lock_redis.ping()
    print(schema, s.database.migrate(), flush=True)
    with TemporaryDirectory(dir="logs") as tmp, TestClient(create_app(Path(tmp), copilot=s)) as c:
        s.catalog.refresh(force=True)
        os.environ["COPILOT_SYMBOL_NEWS_SYNC_LIMIT"] = "0"
        s.announcements.sync_source = AKShareAnnouncementSync()
        prefix = "/api/copilot/research"
        start = time.monotonic()
        plan = c.post(
            prefix + "/plans",
            json={
                "symbol": "300750.SZ",
                "questions": ["2024年报里经营现金流在哪一页，原表是多少"],
                "as_of": "2025-04-16T15:00:00+08:00",
            },
        ).json()
        task = c.post(
            prefix + "/plans/" + plan["id"] + "/start",
            json={"expected_version": 1},
            headers={"Idempotency-Key": schema},
        ).json()
        s.research.execute(s.tasks.claim())
        result = c.get(prefix + "/tasks/" + task["task_id"]).json()
        assert result.get("report_id"), result
        report = c.get(prefix + "/reports/" + result["report_id"]).json()
        print("pdf", time.monotonic() - start, report["summary"], report["evidence_refs"], flush=True)
        assert "96,990,345" in report["summary"] and "92,826,124" in report["summary"]
        with s.database.connect() as conn:
            print(
                "directory",
                conn.execute("select count(*) n from announcement_directory").fetchone(),
                conn.execute(
                    "select external_id,announcement_type,attachment_format,published_at from announcement_directory where external_id='1222806982'"
                ).fetchone(),
            )
            print(
                conn.execute(
                    "select page_count,table_count,length(raw_bytes) bytes from announcement_document"
                ).fetchall()
            )
        ref = report["evidence_refs"][0]
        path = prefix + "/reports/" + result["report_id"]
        archived = c.get(path + "/documents/" + ref["document_id"])
        assert (
            archived.status_code == 200
            and hashlib.sha256(archived.content).hexdigest() == ref["content_sha256"]
        )
        branch = c.post(path + "/continue", json={"questions": ["继续核对现金流"]}).json()
        assert branch["as_of"] == plan["as_of"]
        print("archive", len(archived.content), "inherited", branch["as_of"])
        s.agent.chat_llm = Model()
        start = time.monotonic()
        stream = c.post(
            "/api/copilot/chat/stream", json={"message": "300750 营收同比？", "conversation_id": "smoke"}
        ).text
        tokens = "".join(
            json.loads(x.split("data:", 1)[1])["delta"] for x in stream.split("\n\n") if "event: token" in x
        )
        replay = c.get("/api/copilot/conversations/smoke/messages").json()["items"][-1]["content"]
        with s.database.connect() as conn:
            content = conn.execute(
                "select content from chat_entry where entry_type='assistant_final'"
            ).fetchone()["content"]
        print("sse", time.monotonic() - start, stream.count("event:"), tokens, replay, flush=True)
        assert tokens and tokens == replay == content and "37%" not in stream and "event: done" in stream
        os.environ["COPILOT_WEB_SEARCH_PROVIDER"] = "bing"
        start = time.monotonic()
        links = search("300750.SZ", "宁德时代")
        print("bing", len(links), links[:2], time.monotonic() - start, flush=True)
        start = time.monotonic()
        page = fetch_page("https://www.catl.com/news/8319.html")
        print(
            "original",
            page["title"],
            page["published_at"],
            page["final_url"],
            len(page["excerpt"]),
            time.monotonic() - start,
        )
        assert "宁德时代" in page["title"] and str(page["published_at"].date()) == "2025-03-14"


if __name__ == "__main__":
    main()
