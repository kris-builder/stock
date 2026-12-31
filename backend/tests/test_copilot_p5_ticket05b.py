from datetime import datetime
from pathlib import Path
from time import monotonic

import pytest
import test_copilot_p4_wave1 as wave

from backend.copilot.deadline import deadline_monotonic, remaining
from backend.copilot.disclosures import store
from backend.copilot.evidence import decimal_match, publish_text, session_window
from backend.copilot.pdf_worker import cash_cells, parse_pdf
from backend.copilot.public_web import parse_page, public_ip, search, web_items
from backend.copilot.research_sources import ANN, topic, visible
from backend.copilot.sources import Listing

END = datetime.fromisoformat("2025-04-16T15:00:00+08:00")


def test_original():
    assert topic("年报里经营现金流在哪一页，原表是多少") == ANN
    assert not visible(END, END, "date_only")
    assert session_window(END, END) == "intraday"
    assert not decimal_match("3700", "37", "万元", "亿元")
    assert decimal_match("37.005", "37.01", "元", "元")
    assert not decimal_match("37.005", "37.02", "元", "元")


@pytest.mark.parametrize(
    "ip", ["100.100.100.200", "127.0.0.1", "::ffff:192.168.0.1", "::1", "169.254.169.254", "224.0.0.1"]
)
def test_private(ip):
    assert not public_ip(ip)


def test_gaps(monkeypatch):
    monkeypatch.delenv("COPILOT_WEB_SEARCH_PROVIDER", raising=False)
    with pytest.raises(ValueError, match="unconfigured"):
        search("300750.SZ", "宁德时代")
    with pytest.raises(ValueError, match="dynamic_shell"):
        parse_page("<html><script>go()</script></html>")
    with pytest.raises(ValueError, match="empty_or_scanned"):
        parse_pdf(b"")


def test_table():
    rows = [["项目", None, "2023 年度", "2024 年度"], ["经营活动产生的现金流量净额", None, "20", "30"]]
    assert cash_cells(rows, "合并现金流量表 单位：千元", 2024)["current"] == "30"
    assert not cash_cells(rows, "母公司现金流量表 单位：千元", 2024)
    assert not cash_cells(rows, "合并现金流量表", 2024)


def test_deadline():
    token = deadline_monotonic.set(monotonic() + 0.09)
    try:
        assert 0 < remaining(20) < 0.1
        deadline_monotonic.set(monotonic() - 1)
        with pytest.raises(TimeoutError):
            remaining(2)
    finally:
        deadline_monotonic.reset(token)


@pytest.mark.parametrize("q,draft", [("那它呢", "营收增长37%"), ("你好", "建议买入"), ("收入", "已经投产")])
def test_reject(q, draft):
    assert draft not in publish_text(q, draft, [], None)[0]
    assert publish_text("你好", "你好呀！", [], None)[0] == "你好呀！"


stack = wave.stack


def test_upgrade_versions(stack, monkeypatch, tmp_path):
    monkeypatch.setenv("COPILOT_DISCLOSURES_DIR", str(tmp_path))
    db = stack[1].database
    paths = sorted(Path("backend/copilot/migrations").glob("*.sql"))
    with db.connect() as c:
        c.execute("create table copilot_schema_migration(version text primary key)")
        for p in paths[:-3]:
            c.execute(p.read_text(encoding="utf8"))
            c.execute("insert into copilot_schema_migration values(%s)", (p.name,))
        c.execute("""insert into announcement_chunk(symbol,title,source_url,published_at,content_markdown) values
          ('300750.SZ','2024年年度报告','https://www.cninfo.com.cn','2025-03-15 00:00+08','来源：巨潮资讯网法定信息披露')""")
        c.execute("""insert into announcement_chunk(symbol,title,source_url,published_at,content_markdown) values
          ('300750.SZ','临时公告','https://www.cninfo.com.cn','2025-03-15 10:00+08','来源：巨潮资讯网法定信息披露')""")
    assert db.migrate() == [
        "009_research_sources.sql", "010_proactive_notifications.sql", "011_wave2_storage_slimming.sql"
    ]
    assert db.migrate() == []
    with db.connect() as c:
        c.execute(paths[-1].read_text(encoding="utf8"))
        assert (
            c.execute(
                "select published_precision from announcement_directory where title='临时公告'"
            ).fetchone()["published_precision"]
            == "timestamp"
        )
        row = c.execute("select * from announcement_directory where title='2024年年度报告'").fetchone()
        assert row["published_precision"] == "date_only"
        assert (
            c.execute("select content_kind from announcement_chunk").fetchone()["content_kind"]
            == "directory_placeholder"
        )
        for n in (1, 1, 2, 1):
            c.execute(
                """insert into financial_metric_snapshot(symbol,report_period,revenue,source_title,source_url,published_at)
              values('300750.SZ','2024-12-31',%s,'年度报告','https://example.org','2025-03-15 00:00+08')
              on conflict(symbol,report_period) do update set revenue=excluded.revenue""",
                (n,),
            )
        assert c.execute("select revenue from financial_metric_snapshot").fetchall() == [{"revenue": 1}]
    for v in ("first", "second"):
        store(db, row, "url", "url", v.encode(), [{"text": v, "tables": []}])
    with db.connect() as c:
        assert [
            r["content_markdown"]
            for r in c.execute(
                "select content_markdown from announcement_chunk where document_id is not null order by content_version"
            )
        ] == ["first", "second"]
        assert not c.execute("select 1 from announcement_parent where document_id is not null").fetchone()
        docs = c.execute("select file_path from announcement_document order by content_version")
        assert [Path(d["file_path"]).read_bytes() for d in docs] == [b"first", b"second"]


def test_repost_and_conflict(monkeypatch):
    from uuid import UUID

    from backend.copilot import public_web as web

    monkeypatch.setattr(web, "search", lambda *_: ["later", "first", "different"])

    def get(url):
        return {
            "title": "宁德时代",
            "excerpt": "下降" if url == "different" else "增长",
            "requested_url": url,
            "published_at": END.replace(hour=10 if url == "first" else 12),
            "published_precision": "timestamp",
            "fetch_status": "parsed",
            "escalation_signals": [],
        }

    monkeypatch.setattr(web, "fetch_page", get)
    items = web_items(None, Listing("300750.SZ", "宁德时代", "stock"), lambda f: f(), END)
    assert {r["requested_url"] for r in items} == {"first", "different"}
    ids = {UUID(r["document_id"]) for r in items}
    assert len(ids) == 2 and all(i.version == 4 for i in ids)


def test_chat_tool_draft_and_wrong_issuer(stack):
    client, s, *_ = stack

    class Model:
        calls = 0

        def chat_stream(self, messages, tools):
            self.calls += 1
            yield {"type": "delta", "delta": "营收增长37%"}
            if self.calls == 1:
                yield {
                    "type": "done",
                    "content": "营收增长37%",
                    "finish_reason": "tool_calls",
                    "tool_calls": [{"id": "bad", "name": "search_symbol", "arguments": {"query": "600519"}}],
                }
            else:
                yield {"type": "done", "content": "营收增长37%", "finish_reason": "stop"}

    s.agent.chat_llm = Model()
    stream = client.post(
        "/api/copilot/chat/stream", json={"message": "300750 营收同比？", "conversation_id": "guard"}
    ).text
    assert "event: done" in stream and "37%" not in stream and "暂未查到" in stream
    with s.database.connect() as db:
        rows = db.execute(
            "select content from chat_entry where entry_type in ('assistant_tool_call','assistant_final') order by seq"
        ).fetchall()
        assert len(rows) == 2 and rows[0]["content"] == "" and "37%" not in rows[-1]["content"]


def test_publication_time_not_report_period():
    raw = "<title>年报</title><article>报告期截至2024-12-31。" + "业绩" * 30 + "</article>"
    assert parse_page(raw)["published_precision"] == "unknown"


def test_verified_inputs():
    from backend.copilot.evidence import render_metrics

    data = {
        "report_period": "2024-12-31",
        "revenue": "37.00",
        "inputs": [
            {
                "period": "2024-12-31",
                "url": "https://example.org",
                "title": "年报",
                "observed_at": END.isoformat(),
                "published_at": END.isoformat(),
                "values": {"revenue": "12"},
            }
        ],
    }
    citation = {
        "source_url": "https://example.org",
        "title": "年报",
        "published_at": END,
        "published_precision": "timestamp",
    }
    assert not render_metrics("300750.SZ", data, citation, END)
    data["revenue"] = "12.00"
    assert "12.00元" in render_metrics("300750.SZ", data, citation, END)


def test_redirect_revalidates(monkeypatch):
    import httpx

    from backend.copilot import public_web as web

    real = httpx.Client

    def handle(request):
        assert request.url.host == "8.8.8.8" and request.headers["host"] == "example.org"
        assert request.extensions["sni_hostname"] == "example.org"
        return httpx.Response(302, headers={"location": "http://127.0.0.1/"})

    monkeypatch.setattr(web, "resolve", lambda host, _: ["8.8.8.8" if host == "example.org" else host])
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    with pytest.raises(ValueError, match="unsafe_address"):
        web.download("https://example.org/")


@pytest.mark.parametrize(
    "question",
    [
        "2025年一季度营收",
        "2025Q1营收",
        "2025年母公司利润",
        "2025年单季营收",
        "2025年营收同比",
        "2025年利润环比",
    ],
)
def test_basis_and_period(question):
    fact = "300750.SZ（宁德时代）2025-09-30 营收 12元，归母净利润 5元，归母净利润同比 1%"
    assert publish_text(question, "草稿", [fact], "300750.SZ")[1] == []
    assert publish_text("2025年三季报营收", "草稿", [fact], "300750.SZ")[1] == [fact]


def test_event_date_not_publication():
    html = (
        '<title>公司会议</title><article>活动日期<time datetime="2024-12-31">年底</time>'
        + "会议纪要" * 20
        + "</article>"
    )
    assert parse_page(html)["published_precision"] == "unknown"

    assert (
        parse_page("<title>论坛</title><article>论坛 2025-03-15 " + "学术活动" * 20 + "</article>")[
            "published_precision"
        ]
        == "unknown"
    )


@pytest.mark.parametrize("tool", ["search_announcements", "get_market_news", "get_watchlist_brief"])
def test_review_public_facts(tool):
    from backend.copilot.agent import CopilotAgent

    sym = "300750.SZ"
    cit = {
        "title": "宁德时代扩产",
        "source_url": "https://example.org",
        "source_name": "巨潮",
        "published_at": "2025-03-15T09:00:00+08:00",
    }
    item = {
        **cit,
        "symbol": sym,
        "name": "宁德时代",
        "content_kind": "full_text",
        "excerpt": "拟扩产",
        "summary": "拟扩产",
        "pct_chg": "4",
        "attribution": "同期扩产公告",
        "citations": [cit],
    }

    def answer(row):
        facts, refs = [], []
        CopilotAgent._collect_evidence(
            None,
            tool,
            {"status": "OK", "symbol": sym, "trade_date": "2025-03-15", "items": [row]},
            facts,
            refs,
        )
        return publish_text("300750 公告快讯异动", "营收增长37%", facts, sym, refs)[0]

    assert "扩产" in answer(item) and "37%" not in answer(item)
    assert "扩产" not in answer({**item, "symbol": "600519.SH"})
    if tool == "search_announcements":
        assert "扩产" not in answer({**item, "content_kind": "directory_placeholder"})


def test_review_finance_precision(stack):
    _, s, *_ = stack
    s.ready()
    with s.database.connect() as c:
        c.execute("""insert into financial_metric_snapshot(symbol,report_period,revenue,source_title,source_url,published_at)
        values('300750.SZ','2024-12-31',120,'年报','https://example.org',(date_trunc('day',now() at time zone 'Asia/Shanghai') at time zone 'Asia/Shanghai')+interval '1 second')""")
    data = s.toolbox.get_financial_metrics("300750.SZ")
    facts, refs = [], []
    s.agent._collect_evidence("get_financial_metrics", data, facts, refs)
    assert facts and refs[0]["published_precision"] == "timestamp" and "00:00:01" in refs[0]["published_at"]


@pytest.mark.parametrize(("hour", "allowed"), [(1, False), (14, False), (15, True)])
def test_review_close(hour, allowed, monkeypatch):
    from datetime import UTC, date
    from decimal import Decimal

    from backend.copilot.research_sources import financial

    row = {
        "report_period": date(2024, 12, 31),
        "source_url": "url",
        "source_title": "title",
        "published_at": END.replace(day=1),
        "updated_at": END.replace(day=1),
        "revenue": Decimal(1),
        "net_profit": None,
        "operating_cash_flow": None,
        "equity": None,
        "operating_cost": None,
        "valuation_date": END.date(),
        "pe_ttm": Decimal(10),
        "pb": Decimal(1),
    }
    m = financial([row], END.replace(hour=hour))[0]["metric"]
    assert (m["pe_ttm"] is not None) == allowed and (m["pb"] is not None) == allowed
    assert m == financial([row], END.replace(hour=hour).astimezone(UTC))[0]["metric"]
    from unittest.mock import Mock

    from backend.copilot import financials

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return END.replace(hour=hour).astimezone(tz)

    monkeypatch.setattr(financials, "datetime", Clock)
    service = Mock()
    service.catalog.get.return_value = Listing("300750.SZ", "宁德时代", "stock")
    service._reports.return_value = [dict(row, source_name="年报")]
    result, latest = financials.Financials.read(service, "300750.SZ", 1, verify=True)
    for item in (result["metrics"][0], result["verified_metric"], latest):
        assert (item["pe_ttm"] is not None) == allowed and (item["pb"] is not None) == allowed


def test_review_cold(stack, monkeypatch):
    from datetime import date
    from decimal import Decimal
    from unittest.mock import Mock

    from backend.copilot.financial_source import FinancialReport
    from backend.copilot.research_sources import FINANCE, collect

    s = stack[1]
    s.ready()
    report = FinancialReport(
        date(2024, 12, 31), Decimal(120), None, None, None, None, None, None,
        "test", "年报", "https://example.org", END.replace(day=1),
    )
    source = Mock()
    source.reports.return_value = [report]
    monkeypatch.setattr(s.financials, "source", source)
    call = Mock(side_effect=lambda _, fn, **usage: fn())
    monkeypatch.setattr(s.research, "call", call)
    run = {"as_of": END, "symbol": "300750.SZ", "spec": {"scope": [FINANCE]}}
    for _ in range(2):
        items = collect(s.research, None, run, FINANCE, "营收", "gather")
        assert items[0]["metric"]["revenue"] == "120.00"
    source.reports.assert_called_once_with(run["symbol"])
    assert call.call_count == 1 and call.call_args.kwargs["searches"] == 1
    with s.database.connect() as c:
        c.execute("update financial_metric_snapshot set updated_at=now()-interval '2 days'")
    assert collect(s.research, None, run, FINANCE, "营收", "gather")
    assert source.reports.call_count == call.call_count == 2


@pytest.mark.parametrize("encoding", [None, "IDENTITY", ""])
def test_review_http(monkeypatch, encoding):
    import httpx

    from backend.copilot.public_web import download

    real = httpx.Client

    def handler(request):
        if encoding is None:
            return httpx.Response(302)
        return httpx.Response(200, headers={"content-encoding": encoding}, stream=httpx.ByteStream(b"ok"))

    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    if encoding is None:
        with pytest.raises(ValueError, match="missing_location"):
            download("https://8.8.8.8", admin=False)
    else:
        assert download("https://example.org", admin=True)[0] == b"ok"


def test_review_date():
    assert (
        parse_page('<meta name="publishdate" content="2025年3月15日"><article>' + "材料" * 50 + "</article>")[
            "published_precision"
        ]
        == "unknown"
    )


def test_review_double_failure(monkeypatch):
    from unittest.mock import Mock

    from backend.copilot import disclosures
    from backend.copilot.akshare_worker import announcements

    monkeypatch.setattr(disclosures, "cninfo", Mock(side_effect=RuntimeError()))
    ak = Mock()
    ak.stock_zh_a_disclosure_report_cninfo.side_effect = RuntimeError()
    assert announcements(ak, "300750", "stock", news_limit=0) == []


def test_review_directory(stack):
    from datetime import UTC

    from backend.copilot.disclosures import record
    from backend.copilot.market_intel import AnnouncementSyncItem

    db = stack[1].database
    db.migrate()
    with db.connect() as c:
        record(
            c,
            "300750.SZ",
            AnnouncementSyncItem(
                "年报", END.replace(hour=0).astimezone(UTC), "巨潮", "url", "", {"announcementTime": 1}
            ),
        )
        assert (
            c.execute("select published_precision from announcement_directory").fetchone()[
                "published_precision"
            ]
            == "date_only"
        )


def test_review_intraday_reuse(stack, monkeypatch, tmp_path):
    from datetime import timedelta

    from backend.copilot import disclosures
    from backend.copilot.research_sources import SH

    s = stack[1]
    db = s.database
    db.migrate()
    url = "https://static.cninfo.com.cn/test.pdf"
    with db.connect() as c:
        row = c.execute(
            """insert into announcement_directory(symbol,title,source_name,detail_url,attachment_url,published_at,published_precision)
        values('300750.SZ','2024年年度报告','巨潮',%s,%s,'2025-03-15','date_only') returning *""",
            (url, url),
        ).fetchone()
    monkeypatch.setenv("COPILOT_DISCLOSURES_DIR", str(tmp_path))
    pages = [{"text": "股票代码：300750 经营现金流增加", "tables": []}]
    doc = store(db, row, url, url, b"old", pages)
    monkeypatch.setattr(disclosures, "download", lambda _: pytest.fail("refetched"))

    def parse(raw, year):
        assert raw == b"old" and year == 2024
        return pages

    monkeypatch.setattr(disclosures, "extract", parse)
    end = datetime.now(SH) + timedelta(minutes=1)
    (hit,) = disclosures.original(db, s, row["symbol"], "2024年报现金流", end, lambda f: f())
    assert hit["document_id"] == str(doc["id"]) and hit["page_number"] == 1
    assert "现金流增加" in hit["excerpt"]

    # Metadata from before the storage migration can be repaired in place.
    with db.connect() as c:
        c.execute("update announcement_document set file_path=null where id=%s", (doc["id"],))
    path = tmp_path / (doc["content_sha256"] + ".pdf")
    path.unlink()
    monkeypatch.setattr(disclosures, "download", lambda _: (b"old", url))
    (repaired,) = disclosures.original(db, s, row["symbol"], "2024年报现金流", end, lambda f: f())
    assert repaired["document_id"] == hit["document_id"]
    with db.connect() as c:
        restored = c.execute("select * from announcement_document").fetchone()
        assert disclosures.read_pdf(restored) == b"old"
        assert c.execute("select count(*) n from announcement_chunk").fetchone()["n"] == 1


def test_review_timeout():
    import httpx

    from backend.copilot.deadline import post_json

    def handler(req):
        assert req.extensions["timeout"]["read"] <= 0.25
        return httpx.Response(200, json={"ok": True})

    token = deadline_monotonic.set(monotonic() + 5)
    try:
        with httpx.Client(transport=httpx.MockTransport(handler)) as c:
            assert post_json(c, "https://example.org", cap=0.25)["ok"]
    finally:
        deadline_monotonic.reset(token)


def test_review_greeting(stack):
    import json

    s = stack[1]

    class Model:
        def chat_stream(self, *_):
            yield {"type": "delta", "delta": "你好！"}
            yield {"type": "done", "content": "你好！", "finish_reason": "stop"}

    s.agent.chat_llm = Model()
    frames = list(s.agent.stream_chat("你好", conversation_id="hello"))
    assert json.loads(frames[-1].split("data:")[1])["usage"]["visible_ttft_ms"] >= 0


def test_review_volume(stack):
    from backend.copilot.research_sources import MARKET, collect

    s = stack[1]
    s.ready()
    with s.database.connect() as c:
        c.execute(
            "insert into market_bar_cache(symbol,trade_date,adjust,open,high,low,close) values('300750.SZ','2025-04-15','raw',1,1,1,1)"
        )
    assert (
        collect(
            s.research,
            None,
            {"as_of": END, "symbol": "300750.SZ", "spec": {"scope": [MARKET]}},
            MARKET,
            "行情",
            "gather",
        )[0]["mean_volume"]
        is None
    )


def test_review_real_news_shape():
    from backend.copilot.evidence import public_facts

    item = {
        "title": "宁德时代拟扩产",
        "summary": "材料",
        "source_name": "财联社",
        "source_url": "https://example.org/news",
        "published_at": END.isoformat(),
    }
    facts, refs = next(public_facts("get_market_news", {"items": [item]}))
    assert "拟扩产" in publish_text("最新快讯", "草稿", [facts], "300750.SZ", refs, "宁德时代")[0]
    assert "拟扩产" not in publish_text("最新快讯", "草稿", [facts], "600519.SH", refs, "贵州茅台")[0]
    assert "草稿" not in publish_text("最新快讯", "草稿", [], None)[0]


def test_review_brief_placeholder():
    from backend.copilot.evidence import public_facts

    row = {
        "symbol": "300750.SZ",
        "name": "宁德时代",
        "pct_chg": "4",
        "attribution": "来源：巨潮资讯网法定信息披露",
        "citations": [
            {"published_at": END.isoformat(), "title": "年报", "source_url": "https://example.org"}
        ],
    }
    result = list(public_facts("get_watchlist_brief", {"items": [row], "trade_date": "2025-04-17"}))
    assert all("法定信息披露" not in f for f, _ in result)


def test_review_public_facts_malformed_shapes():
    from backend.copilot.evidence import public_facts

    assert list(public_facts("get_market_news", "not-a-dict")) == []
    assert list(public_facts("get_market_news", {"items": "not-a-list"})) == []
    assert list(public_facts("get_market_news", {"items": ["str-item", {}]})) == []
    assert list(public_facts("search_announcements", {"symbol": "300750.SZ", "items": ["raw", {}]})) == []
    assert (
        list(
            public_facts(
                "get_watchlist_brief",
                {
                    "items": [
                        "raw",
                        {"symbol": "300750.SZ", "citations": "not-a-list"},
                        {"symbol": "300750.SZ", "citations": ["not-a-dict"]},
                    ]
                },
            )
        )
        == []
    )
