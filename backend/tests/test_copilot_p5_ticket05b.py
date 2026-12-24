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


stack, redis_urls = wave.stack, wave.redis_urls


def test_upgrade_versions(stack):
    db = stack[1].database
    paths = sorted(Path("backend/copilot/migrations").glob("*.sql"))
    with db.connect() as c:
        c.execute("create table copilot_schema_migration(version text primary key)")
        for p in paths[:-1]:
            c.execute(p.read_text(encoding="utf8"))
            c.execute("insert into copilot_schema_migration values(%s)", (p.name,))
        c.execute("""insert into announcement_chunk(symbol,title,source_url,published_at,content_markdown) values
          ('300750.SZ','2024年年度报告','https://www.cninfo.com.cn','2025-03-15 00:00+08','来源：巨潮资讯网法定信息披露')""")
    assert db.migrate() == ["009_research_sources.sql"]
    with db.connect() as c:
        row = c.execute("select * from announcement_directory").fetchone()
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
        assert [
            r["v"]
            for r in c.execute(
                "select (payload->>'revenue')::numeric v from financial_metric_revision order by revision_seq"
            )
        ] == [1, 2, 1]
    for v in ("first", "second"):
        store(db, row, "url", "url", v.encode(), [{"text": v, "tables": []}])
    with db.connect() as c:
        assert [
            r["content_markdown"]
            for r in c.execute(
                "select content_markdown from announcement_chunk where document_id is not null order by content_version"
            )
        ] == ["first", "second"]
        assert (
            c.execute(
                "select count(*) n from financial_metric_revision where observed_at<=%s", (END,)
            ).fetchone()["n"]
            == 0
        )


def test_repost_and_conflict(stack, monkeypatch):
    from backend.copilot import public_web as web

    db = stack[1].database
    db.migrate()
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
    assert {
        r["requested_url"]
        for r in web_items(db, Listing("300750.SZ", "宁德时代", "stock"), lambda f: f(), END)
    } == {"first", "different"}


def test_eval():
    import json

    from backend.copilot.research_eval import evaluate

    dataset = json.loads(Path("backend/copilot/evals/golden_05b.json").read_text(encoding="utf8"))
    result = evaluate(dataset)
    assert len(dataset) == 40 and not result["failures"] and result["fact_recall"]["numerator"] > 0
    assert evaluate([])["fact_recall"]["rate"] == "N/A"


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
