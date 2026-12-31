import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from urllib.parse import parse_qs
from uuid import UUID

import httpx
import pytest

from backend.copilot import disclosures, public_web
from backend.copilot.deadline import deadline_scope
from backend.copilot.financials import Financials
from backend.copilot.mcp_server import CopilotToolbox
from backend.copilot.research_sources import FINANCE, SH, WEB, collect
from backend.copilot.tool_registry import READ_ONLY_TOOLS, TOOL_LABELS

QUERY = "宁德时代海外产能"
END = datetime(2025, 4, 16, 15, tzinfo=SH)
PDF = "https://static.cninfo.com.cn/finalpage/report.pdf"
TAVILY = {"title": "宁德时代", "url": "https://example.org/a", "content": "海外产能"}
BOCHA = {
    "name": "宁德时代",
    "url": "https://example.org/b",
    "summary": "海外产能",
    "snippet": "短讯",
    "datePublished": "2025-04-16T01:00:00Z",
}


@pytest.fixture(autouse=True)
def transport(monkeypatch):
    for key in ("COPILOT_SEARCH_PROVIDER", "TAVILY_API_URL", "BOCHA_API_URL", "COPILOT_COMPANY_DOMAINS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "test-t")
    monkeypatch.setenv("BOCHA_API_KEY", "test-b")
    client = httpx.Client
    handler = Mock(side_effect=lambda _: pytest.fail("unexpected HTTP request"))
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    return handler


def tavily(*rows):
    return httpx.Response(200, json={"results": rows})


def bocha(*rows):
    return httpx.Response(200, json={"data": {"webPages": {"value": rows}}})


def test_tavily_default_sort_and_deduplicate(transport, monkeypatch):
    monkeypatch.setenv("COPILOT_COMPANY_DOMAINS", "issuer.cn")
    transport.side_effect = [
        tavily(
            TAVILY,
            dict(
                TAVILY, url="https://www.sse.com.cn/report", content="海外 产能", published_date="2025-04-14"
            ),
            dict(
                TAVILY,
                url="https://www.issuer.cn/news",
                content="公司发布",
                published_date="2025-04-14 10:30",
            ),
            dict(TAVILY, url="https://media.org/news", content="x" * 5000, published_date="invalid"),
            dict(TAVILY, url="https://media.org/news#part", content="另一段正文"),
            dict(TAVILY, url="javascript:alert(1)"),
        )
    ]
    result = public_web.search_web(QUERY)
    (request,) = transport.call_args.args
    assert request.method == "POST" and str(request.url) == "https://api.tavily.com/search"
    body = json.loads(request.content)
    assert body["api_key"] == "test-t" and body["query"] == QUERY and body["max_results"] == 5
    assert body["search_depth"] == "basic" and body["include_raw_content"] is False
    assert result["provider"] == "tavily" and result["query"] == QUERY and result["status"] == "OK"
    a, b, c = result["items"]
    assert [p["source_domain"] for p in (a, b, c)] == ["www.sse.com.cn", "www.issuer.cn", "media.org"]
    assert a["published_precision"] == "date_only" and b["published_precision"] == "timestamp"
    assert b["published_at"].endswith("+08:00")
    assert c["published_at"] is None and c["published_precision"] == "unknown" and len(c["excerpt"]) == 4000
    for item in result["items"]:
        assert UUID(item["document_id"]).version == 4 and item["retrieved_at"] == result["as_of"]
        assert item["requested_url"] == item["final_url"] == item["source_url"]
        assert item["source_category"] == "public_web" and item["content_kind"] == "web_page"
        assert item["source_name"] and item["provider"] == "tavily"


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(500),
        httpx.ReadTimeout("timeout"),
        TimeoutError(),
        tavily(),
        tavily({}, None, {"url": "bad"}),
        httpx.Response(200, content=b"invalid"),
        httpx.Response(200, json={"results": None}),
    ],
)
def test_auto_fallback(transport, failure):
    transport.side_effect = [failure, bocha(BOCHA)]
    data = public_web.search_web(QUERY, limit=3)
    first, second = [call.args[0] for call in transport.call_args_list]
    assert first.url.host == "api.tavily.com"
    assert str(second.url) == "https://api.bochaai.com/v1/web-search"
    assert second.headers["authorization"] == "Bearer test-b"
    assert json.loads(second.content) == {"query": QUERY, "summary": True, "count": 3}
    assert data["provider"] == "bocha" and data["items"][0]["excerpt"] == BOCHA["summary"]
    assert data["items"][0]["published_precision"] == "timestamp"
    assert "test-t" not in json.dumps(data) and "test-b" not in json.dumps(data)


def test_only_bocha_and_endpoint_override(transport, monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY")
    monkeypatch.setenv("BOCHA_API_URL", "https://search.example.org/api")
    transport.side_effect = [bocha(dict(BOCHA, summary=" "))]
    (item,) = public_web.search_web(QUERY)["items"]
    assert item["excerpt"] == BOCHA["snippet"]
    assert str(transport.call_args.args[0].url) == "https://search.example.org/api"


def test_forced_provider_no_fallback(transport, monkeypatch):
    monkeypatch.setenv("COPILOT_SEARCH_PROVIDER", "bocha")
    transport.side_effect = [bocha(BOCHA), httpx.Response(503)]
    assert public_web.search_web(QUERY)["provider"] == "bocha"
    result = public_web.search_web(QUERY, provider="tavily")
    assert result["status"] == "NO_EVIDENCE" and result["items"] == []
    assert [c.args[0].url.host for c in transport.call_args_list] == ["api.bochaai.com", "api.tavily.com"]
    monkeypatch.delenv("BOCHA_API_KEY")
    with pytest.raises(ValueError, match="public_web_search_unconfigured"):
        public_web.search_web(QUERY)


def test_tool_with_and_without_keys(transport, monkeypatch):
    toolbox = CopilotToolbox(None)
    assert "web_search" in READ_ONLY_TOOLS and TOOL_LABELS["web_search"] == "正在联网检索公开资料..."
    transport.side_effect = [tavily(TAVILY)]
    result = toolbox.execute("web_search", {"query": QUERY})
    assert json.loads(result.text)["items"][0]["excerpt"] == "海外产能"
    assert result.source == "tavily" and result.as_of and result.data["items"][0]["published_at"] is None
    with pytest.raises(ValueError):
        toolbox.execute("web_search", {"query": " "})
    for key in ("TAVILY_API_KEY", "BOCHA_API_KEY"):
        monkeypatch.delenv(key)
    with pytest.raises(ValueError, match="public_web_search_unconfigured"):
        public_web.search_web(QUERY)
    result = toolbox.execute("web_search", {"query": QUERY})
    assert (
        result.data["status"] == "NO_EVIDENCE"
        and not result.data["items"]
        and "配置" in result.data["message"]
    )
    assert transport.call_count == 1


def test_response_limit_and_deadline(transport, monkeypatch):
    monkeypatch.setenv("COPILOT_TIMEOUT_EXTERNAL_SECONDS", "3")
    too_big = b" " * (8 * 1024 * 1024) + json.dumps({"results": [TAVILY]}).encode()
    transport.side_effect = [
        httpx.Response(200, stream=httpx.ByteStream(too_big)),
        bocha(BOCHA),
        tavily(TAVILY),
    ]
    assert public_web.search_web(QUERY)["provider"] == "bocha"
    assert 0 < transport.call_args.args[0].extensions["timeout"]["read"] <= 3
    with deadline_scope(1):
        assert public_web.search_web(QUERY)["provider"] == "tavily"
        assert 0 < transport.call_args.args[0].extensions["timeout"]["read"] <= 1
    with pytest.raises(TimeoutError), deadline_scope(0):
        public_web.search_web(QUERY)
    assert transport.call_count == 3


def collect_for(tool, query, **services):
    listing = SimpleNamespace(name="宁德时代", symbol="300750.SZ")
    service = SimpleNamespace(catalog=Mock(get=Mock(return_value=listing)), **services)
    engine = MagicMock(service=service, call=Mock(side_effect=lambda _, fn, **kw: fn()))
    run = {"symbol": listing.symbol, "as_of": END, "spec": {"scope": [tool]}}
    return collect(engine, None, run, tool, query, "gather")


def test_research_question_visibility_and_issuer(transport):
    transport.side_effect = [
        tavily(
            dict(TAVILY, published_date="2025-04-15"),
            dict(
                TAVILY,
                url="https://example.org/new",
                content="海外产能新消息",
                published_date="2025-04-16T16:00:00+08:00",
            ),
            dict(
                TAVILY,
                url="https://example.org/other",
                content="海外产能数据",
                title="其他企业",
                published_date="2025-04-14",
            ),
            dict(TAVILY, url="https://example.org/missing", content="海外产能未注明日期"),
        )
    ]
    question = "联网查询海外产能进展"
    (item,) = collect_for(WEB, question)
    assert item["title"] == "宁德时代" and item["source_url"] == TAVILY["url"]
    assert json.loads(transport.call_args.args[0].content)["query"] == f"宁德时代 {question}"


def test_financial_refresh_failure_and_timeout(monkeypatch):
    row = {
        "report_period": date(2024, 12, 31),
        "published_at": END - timedelta(days=1),
        "updated_at": datetime.now(SH) - timedelta(days=2),
        "revenue": Decimal(120),
        "net_profit": None,
        "operating_cash_flow": None,
        "equity": None,
        "operating_cost": None,
        "source_title": "年报",
        "source_url": "https://example.org/report",
    }
    monkeypatch.setattr(Financials, "_stored", lambda *_: [row])
    service = Mock(source=object(), _reports=Mock(side_effect=[OSError("offline"), TimeoutError()]))
    assert collect_for(FINANCE, "营收", financials=service)[0]["metric"]["revenue"] == "120.00"
    with pytest.raises(TimeoutError):
        collect_for(FINANCE, "营收", financials=service)


def test_cninfo_and_pdf_budgets(transport, monkeypatch):
    monkeypatch.setenv("COPILOT_TIMEOUT_EXTERNAL_SECONDS", "4")
    monkeypatch.setenv("COPILOT_TIMEOUT_PDF_SECONDS", "7")
    row = {"secCode": "300750", "secName": "宁德时代", "announcementTitle": "公告", "announcementId": "12"}
    transport.side_effect = [
        httpx.Response(200, json={"stockList": [{"orgId": "org", "code": "300750"}]}),
        httpx.Response(200, json={"announcements": [row], "hasMore": False}),
        httpx.Response(200, stream=httpx.ByteStream(b"%PDF")),
        httpx.Response(200, stream=httpx.ByteStream(b"%PDF")),
        httpx.Response(302, headers={"Location": "https://example.org/other"}),
    ]
    (hit,) = disclosures.cninfo("300750", "20250101", "20250401", 1)
    assert hit["row"]["公告标题"] == "公告" and "announcementId=12" in hit["row"]["公告链接"]
    assert disclosures.download(PDF) == (b"%PDF", PDF)
    with pytest.raises(ValueError, match="too_large"), deadline_scope(1):
        disclosures.download_pdf(PDF, max_bytes=3)
    with pytest.raises(httpx.HTTPStatusError):
        disclosures.download_pdf(PDF)
    get, post, pdf, capped, _ = [c.args[0] for c in transport.call_args_list]
    assert get.method == "GET" and post.method == "POST" and pdf.method == "GET"
    assert parse_qs(post.content.decode())["stock"] == ["300750,org"]
    assert parse_qs(post.content.decode())["seDate"] == ["2025-01-01~2025-04-01"]
    for req, seconds in ((get, 4), (post, 4), (pdf, 7), (capped, 1)):
        assert 0 < req.extensions["timeout"]["read"] <= seconds


@pytest.mark.parametrize(
    "url",
    [
        "https://static.cninfo.com.cn.example.org/x",
        "http://static.cninfo.com.cn/x",
        "https://user@static.cninfo.com.cn/x",
        "https://static.cninfo.com.cn:8080/x",
        "https://static.cninfo.com.cn:bad/x",
    ],
)
def test_reject_foreign_pdf_without_network(url, transport):
    with pytest.raises(ValueError, match="unverified_attachment"):
        disclosures.download_pdf(url)
    transport.assert_not_called()
