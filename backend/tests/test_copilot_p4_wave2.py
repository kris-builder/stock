import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from importlib.resources import files
from threading import Barrier, Event
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.copilot.llm_provider import Completion
from backend.app import create_app
from backend.copilot.akshare_worker import financials as fetch_financials
from backend.copilot.announcement_chunks import chunk_markdown, split_parent_child
from backend.copilot.announcements import Announcements
from backend.copilot.db import CopilotDatabase
from backend.copilot.embeddings import OpenAIEmbeddings
from backend.copilot.financial_source import AKShareFinancials, FinancialReport
from backend.copilot.reranker import OpenAICompatibleReranker
from backend.copilot.service import CopilotService

PREFIX = "/api/copilot"
TABLE = "| 指标 | 金额 |\n| --- | ---: |\n| 营业收入 | 120 |\n| 净利润 | 30 |"
INITIAL = "001_copilot_p0_core.sql"
ADDITIVE = "002_copilot_p4_financials_rag.sql"
RAG_WINDOW = "003_copilot_p4_rag_window.sql"
PARENT_CHILD = "004_copilot_p4_parent_child.sql"
RUNTIME = "005_copilot_p5_runtime.sql"
MEMORY = "006_personal_memory.sql"


def report(period, revenue, profit, cost, equity, cash, pe=None, pb=None):
    numbers = [Decimal(value) if value is not None else None for value in (revenue, profit, cost, equity, cash, pe, pb)]
    return FinancialReport(
        date.fromisoformat(period), *numbers,
        "akshare_financial_abstract", f"{period} 财报", "https://example.test/financials",
        datetime.fromisoformat("2026-10-25T00:00:00+08:00") if period == "2026-09-30" else None,
        valuation_date=date(2026, 9, 30) if pe is not None else None,
    )


class Source:
    def __init__(self):
        self.calls = []
        self.entered = Event()
        self.release = None

    def reports(self, symbol):
        self.calls.append(symbol)
        self.entered.set()
        if self.release is not None:
            assert self.release.wait(5)
        if symbol != "600519.SH":
            return []
        return [
            report("2025-09-30", "100", "20", "62", "165", "18"),
            report("2025-12-31", "171", "40", "97", "180", "25"),
            report("2026-03-31", "29", "8", "18", "183", "5"),
            report("2026-06-30", "71", "17", "45", "192", "10"),
            report("2026-09-30", "120.123456", "30.000001", "79.123455", "220", "15.000001", "21.30", "7.85"),
        ]


class Embeddings:
    def embed(self, texts):
        # Non-lexical material matches the query semantically; the lexical match ranks in both lists.
        return [
            [1.0, 0.0] + [0.0] * 1022 if text == "annual profits" or "经营回顾" in text else
            [0.8, 0.6] + [0.0] * 1022 if "annual profits" in text else
            [0.0, 1.0] + [0.0] * 1022
            for text in texts
        ]


@pytest.fixture
def database_url():
    url = os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("Wave 2 integration needs DATABASE_URL and two local Redis instances")
    schema = "copilot_wave2_" + uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield make_conninfo(url, options=f"-c search_path={schema},public")
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture
def stack(tmp_path, database_url, monkeypatch):
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("RESEARCH_DEFAULT_MODEL_PROFILE", "deepseek")
    source = Source()
    service = CopilotService(
        database_url, "redis://127.0.0.1:6379/13", "redis://127.0.0.1:6380/13",
        financial_source=source,
    )
    cache_keys = ["financials:empty:300750.SZ"]
    lock_keys = ["lock:sync:financials:600519.SH", "lock:sync:financials:300750.SZ"]
    assert service.cache_redis.ping() and service.lock_redis.ping()
    service.cache_redis.delete(*cache_keys)
    service.lock_redis.delete(*lock_keys)
    try:
        with TestClient(create_app(tmp_path, copilot=service)) as client:
            yield client, service, source
    finally:
        service.cache_redis.delete(*cache_keys)
        service.lock_redis.delete(*lock_keys)
        service.close()


def ingest(client, title, markdown, *, symbol="600519", key=None):
    response = client.post(
        PREFIX + "/announcements/ingest",
        json={
            "symbol": symbol, "title": title, "content_markdown": markdown,
            "published_at": "2026-10-26T08:00:00+08:00", "source_name": "巨潮资讯",
            "source_url": "https://example.test/announcement",
        },
        headers={"Idempotency-Key": key} if key is not None else {},
    )
    return response


def search(client, query, symbol="600519"):
    response = client.get(PREFIX + "/announcements/search", params={"symbol": symbol, "q": query, "top_k": 5})
    assert response.status_code == 200, response.text
    return response.json()


def test_chunks_preserve_large_table_and_prose_overlap():
    prose = "abcdefghijklmnopqrstuvwxyz" * 16
    table = TABLE + "\n" + "\n".join(f"| 第{index}行 | {index} |" for index in range(30))
    chunks = chunk_markdown(f"{prose}\n\n{table}\n\n附注。", chunk_size=50, chunk_overlap=12)
    assert [chunk.markdown for chunk in chunks if chunk.has_table] == [table]
    assert chunks[0].markdown[-12:] == chunks[1].markdown[:12]
    assert chunks[-1].markdown == "附注。"
    assert chunk_markdown(TABLE + "\n漏填金额\n\n正文")[0].markdown.endswith("\n漏填金额")
    assert not any(chunk.has_table for chunk in chunk_markdown(f"```md\n{table}\n```"))


def test_chunks_prefer_chinese_sentence_boundary_and_keep_decimals_intact():
    # LangChain RecursiveCharacterTextSplitter + _merge_splits: both start and end are complete sentences!
    chinese = (
        "报告期内公司主营业务收入稳步提升，核心渠道动销良好。"
        "第二句介绍产品结构升级与毛利率表现。"
        "预计 2026 年归母净利润继续保持稳健增长，分红比例维持高位。"
    )
    chunks = chunk_markdown(chinese, chunk_size=50, chunk_overlap=22)
    assert len(chunks) >= 2
    assert chunks[0].markdown.endswith("。")
    assert chunks[1].markdown.startswith("第二句介绍")  # Whole-sentence overlap, never mid-sentence!

    # MarkdownHeaderTextSplitter header_stack + Parent-Child child inheritance outside code fences.
    md_with_headers = (
        "# 一、经营回顾\n引言内容。\n"
        "## 现金流分析\n" + ("经营活动现金流充沛，渠道回款稳健。" * 30) + "\n```md\n## 假标题\n```\n正文继续。"
    )
    headed = chunk_markdown(md_with_headers, chunk_size=1500, chunk_overlap=100)
    assert headed[0].section_path == "一、经营回顾"
    assert headed[1].section_path == "一、经营回顾 > 现金流分析"

    groups = split_parent_child(md_with_headers, parent_size=1500, child_size=200, child_overlap=40)
    assert len(groups[1].children) >= 2
    assert all(child.section_path == "一、经营回顾 > 现金流分析" for child in groups[1].children)

    # English dots inside decimals (25.00%) and tickers (600519.SH) must never trigger sentence splits.
    numeric = "本期600519.SH实现净资产收益率25.00%且净利率达到49.22%持续领先同业表现稳健"
    num_chunks = chunk_markdown(numeric, chunk_size=36, chunk_overlap=6)
    assert not num_chunks[0].markdown.endswith(".")
    assert "25.00%" in num_chunks[0].markdown
    assert "600519.SH" in num_chunks[0].markdown


def test_akshare_successful_empty_envelope(monkeypatch):
    from akshare.utils import http

    class EmptySource:
        def stock_financial_report_sina(self, *, symbol, indicator):
            raise TypeError("attempted to index the empty report")

    def get(url, *, params):
        assert params["paperCode"] == "sh699999" and params["source"] == "lrb"
        return httpx.Response(
            200, request=httpx.Request("GET", url),
            json={"result": {"status": {"code": 0}, "data": None}},
        )

    monkeypatch.setattr(http, "get", get)
    assert fetch_financials(EmptySource(), "sh699999") == {"income": [], "balance": [], "cashflow": []}


def test_akshare_maps_real_format_and_period_end_valuation(monkeypatch):
    def request(action, timeout, *, ticker):
        assert ticker == "sz300750"
        if action == "valuation":
            return [
                {"数据日期": "2026-09-29", "PE(TTM)": "20.000005", "市净率": "5.5"},
                {"数据日期": "2026-10-01", "PE(TTM)": "99", "市净率": "99"},
            ]
        return {
            "income": [{
                "报告日": "20260930", "公告日期": "20261026", "营业收入": "1234.123456",
                "营业成本": "NaN", "归属于母公司所有者的净利润": "300",
            }],
            "balance": [{"报告日": "20260930", "归属于母公司股东权益合计": "2000"}],
            "cashflow": [{"报告日": "20260930", "经营活动产生的现金流量净额": "100"}],
        }

    monkeypatch.setattr("backend.copilot.financial_source.akshare_request", request)
    row, = AKShareFinancials().reports("300750.SZ")
    assert row.report_period == date(2026, 9, 30)
    assert row.published_at.isoformat() == "2026-10-26T00:00:00+08:00"
    assert (row.revenue, row.operating_cost, row.equity, row.operating_cash_flow) == (
        Decimal("1234.123456"), None, Decimal("2000"), Decimal("100"),
    )
    assert row.pe_ttm == Decimal("20.000005") and row.pb == Decimal("5.50")


def test_embedding_http_configuration_and_order(monkeypatch):
    for name, value in {
        "API_KEY": "test-key", "BASE_URL": "https://embedding.test/v1/", "MODEL": "test-model", "DIMENSIONS": "1024",
    }.items():
        monkeypatch.setenv("EMBEDDING_" + name, value)

    def reply(request):
        assert request.url == httpx.URL("https://embedding.test/v1/embeddings")
        assert request.headers["Authorization"] == "Bearer test-key"
        assert json.loads(request.content) == {"model": "test-model", "dimensions": 1024, "input": ["a", "b"]}
        return httpx.Response(200, json={"data": [
            {"index": 1, "embedding": [2.0] * 1024}, {"index": 0, "embedding": [1.0] * 1024},
        ]})

    client = httpx.Client(transport=httpx.MockTransport(reply))
    monkeypatch.setattr("backend.copilot.embeddings.httpx.Client", lambda **kwargs: client)
    assert OpenAIEmbeddings.from_environment().embed(["a", "b"]) == [[1.0] * 1024, [2.0] * 1024]


def test_migration_blank_database_and_retry(database_url):
    database = CopilotDatabase(database_url)
    with ThreadPoolExecutor(max_workers=3) as pool:
        applied = list(pool.map(lambda _: database.migrate(), range(3)))
    assert applied.count([INITIAL, ADDITIVE, RAG_WINDOW, PARENT_CHILD, RUNTIME, MEMORY, "007_goals_and_tasks.sql", "007b_memory_amendment_candidates.sql", "008_research_reports.sql", "009_research_sources.sql", "010_proactive_notifications.sql"]) == 1
    assert applied.count([]) == 2


def test_migration_upgrades_existing_rows(database_url):
    database = CopilotDatabase(database_url)
    with database.connect() as conn:
        conn.execute(files("backend.copilot").joinpath("migrations", INITIAL).read_text(encoding="utf-8"))
        conn.execute("""
            CREATE TABLE copilot_schema_migration (
                version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)
        conn.execute("INSERT INTO copilot_schema_migration (version) VALUES (%s)", (INITIAL,))
        conn.execute("""
            INSERT INTO announcement_chunk (symbol, title, source_url, published_at, content_markdown)
            VALUES ('600519.SH', 'legacy', 'https://example.test/legacy', now(), %s)
        """, (TABLE,))
        conn.execute("""
            INSERT INTO financial_metric_snapshot (symbol, report_period, revenue, roe, source_title, source_url)
            VALUES ('600519.SH', '2026-09-30', 120.123456, 99, 'legacy', 'https://example.test/legacy')
        """)
    assert database.migrate() == [ADDITIVE, RAG_WINDOW, PARENT_CHILD, RUNTIME, MEMORY, "007_goals_and_tasks.sql", "007b_memory_amendment_candidates.sql", "008_research_reports.sql", "009_research_sources.sql", "010_proactive_notifications.sql"]
    assert Announcements(database, None).search("600519.SH", "净利润", 1)["items"][0]["has_table"]
    with database.connect() as conn:
        row = conn.execute("SELECT revenue, operating_cost FROM financial_metric_snapshot").fetchone()
        assert row == {"revenue": Decimal("120.123456"), "operating_cost": None}


def test_financial_metrics_breakdown_and_missing_evidence(stack):
    client, service, source = stack
    result = client.get(PREFIX + "/financials/600519", params={"periods": 1}).json()
    assert result == {
        "status": "OK", "symbol": "600519.SH", "name": "贵州茅台",
        "as_of": "2026-09-30", "source": "akshare_financial_abstract", "computed_by": "deterministic_python",
        "metrics": [{
            "report_period": "2026-09-30", "report_type": "Q3",
            "revenue": "120.12", "revenue_yoy_pct": "20.12", "net_profit": "30.00", "net_profit_yoy_pct": "50.00",
            "roe_pct": "15.00", "gross_margin_pct": "34.13", "operating_cashflow": "15.00",
            "pe_ttm": "21.30", "pb": "7.85",
        }],
    }
    with service.database.connect() as conn:
        row = conn.execute("SELECT revenue FROM financial_metric_snapshot WHERE report_period = '2026-09-30'").fetchone()
        assert row["revenue"] == Decimal("120.123456")
    assert ingest(client, "贵州茅台第三季度报告", TABLE).status_code == 200
    assert ingest(client, "与财报无关的产品公告", "季报分析提及净利润").status_code == 200
    service.announcements.embeddings = Embeddings()
    result = client.get(PREFIX + "/financials/600519.SH/breakdown").json()
    assert set(result) == {"status", "symbol", "name", "summary", "beats", "risks", "metrics", "citations", "disclaimer"}
    assert result["status"] == "OK" and result["summary"].endswith(result["beats"][0])
    assert "归母净利率为 24.97%" in result["summary"]
    assert "单季归母净利润环比增长 44.44%" in result["beats"][2]
    assert "归母净利润同比增长 50.00%" in result["beats"][1]
    assert "现金流相当于归母净利润的 50.00%" in result["risks"][0]
    assert result["disclaimer"] == "仅供个人投研辅助，不构成任何买卖建议或收益承诺。"
    assert len(result["citations"]) == 2
    assert result["citations"][1] == {
        "title": "贵州茅台第三季度报告", "published_at": "2026-10-26",
        "source_name": "巨潮资讯", "source_url": "https://example.test/announcement",
    }

    class CandidateSelector:
        def complete(self, model_profile, *, system, user):
            assert json.loads(user)[3] == result["risks"][0]
            return Completion("3", 0, 0, 0, Decimal(0))

    service.breakdown.llm = CandidateSelector()
    assert client.get(PREFIX + "/financials/600519/breakdown").json()["summary"].endswith(result["risks"][0])
    assert source.calls == ["600519.SH"]
    for _ in range(2):
        absent = client.get(PREFIX + "/financials/300750").json()
        assert absent["status"] == "NO_EVIDENCE" and absent["metrics"] == [] and absent["as_of"] is None
    assert service.cache_redis.get("financials:empty:300750.SZ") == "1"
    assert source.calls == ["600519.SH", "300750.SZ"]
    assert client.get(PREFIX + "/financials/510300/breakdown").json()["status"] == "NO_EVIDENCE"

    with service.database.connect() as conn:
        conn.execute("DELETE FROM announcement_chunk")
        conn.execute("UPDATE financial_metric_snapshot SET published_at = NULL")
    uncited = client.get(PREFIX + "/financials/600519/breakdown").json()
    assert uncited["status"] == "NO_EVIDENCE" and uncited["metrics"]
    assert uncited["beats"] == uncited["risks"] == uncited["citations"] == []


def test_financial_sync_single_flight(stack):
    client, service, source = stack
    source.release = Event()
    start = Barrier(2)

    def request():
        start.wait(5)
        return client.get(PREFIX + "/financials/600519").json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = (pool.submit(request) for _ in range(2))
        try:
            assert source.entered.wait(5)
            assert service.lock_redis.exists("lock:sync:financials:600519.SH")
        finally:
            source.release.set()
        assert first.result() == second.result()
        assert first.result()["status"] == "OK"
    assert source.calls == ["600519.SH"]


def test_keyword_search_preserves_table_and_idempotent_ingest(stack):
    client, service, _ = stack
    response = ingest(client, "财报", TABLE, key="report-1")
    assert response.status_code == 200
    result = search(client, "净利润")
    assert result["status"] == "OK" and result["retrieval_mode"] == "fts_only"
    assert result["reranked"] is False
    item, = result["items"]
    assert set(item) == {
        "source_category","published_precision","content_version","page_number","content_kind","document_id",
        "chunk_id", "chunk_index", "title", "published_at", "source_name",
        "source_url", "has_table", "excerpt", "context_excerpt", "score",
    }
    assert item["chunk_index"] == 0 and item["context_excerpt"] == TABLE
    assert item["has_table"] is True and item["excerpt"] == TABLE
    assert item["published_at"] == "2026-10-26T00:00:00Z"
    assert item["title"] == "财报" and item["source_name"] == "巨潮资讯"
    assert item["source_url"] == "https://example.test/announcement" and item["score"] > 0
    assert ingest(client, "财报", TABLE, key="report-1").json() == response.json()
    assert search(client, "净利润")["items"] == [item]
    rejected = ingest(client, "财报", "不同内容", key="report-1")
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert ingest(client, "财报", "更新后的营收公告").status_code == 200
    assert search(client, "净利润")["status"] == "NO_EVIDENCE"
    assert search(client, "营收")["items"][0]["excerpt"] == "更新后的营收公告"
    assert search(client, "营收", symbol="300750")["items"] == []


def test_hybrid_cosine_rrf_and_gateway_failure(stack):
    client, service, _ = stack
    service.announcements.embeddings = Embeddings()
    assert ingest(client, "财报摘要", "annual profits grew").status_code == 200
    assert ingest(client, "经营回顾", "经营活动盈利改善").status_code == 200
    assert ingest(client, "经营回顾", "另一家公司", symbol="300750").status_code == 200
    result = search(client, "annual profits")
    assert result["retrieval_mode"] == "hybrid" and result["status"] == "OK"
    fused, vector_only = result["items"]
    assert fused["title"] == "财报摘要"
    assert fused["score"] == pytest.approx(1 / 61 + 1 / 62)
    assert vector_only["title"] == "经营回顾" and vector_only["score"] == pytest.approx(1 / 61)

    class GatewayFailure:
        def embed(self, texts):
            raise httpx.ConnectError("offline")

    service.announcements.embeddings = GatewayFailure()
    result = search(client, "annual profits")
    assert result["retrieval_mode"] == "fts_only"
    assert [item["title"] for item in result["items"]] == ["财报摘要"]
    assert ingest(client, "经营回顾", "经营活动盈利改善").status_code == 200
    service.announcements.embeddings = Embeddings()
    assert [item["title"] for item in search(client, "annual profits")["items"]] == ["财报摘要", "经营回顾"]


def test_parent_child_retrieval_eliminates_fragmentation(stack):
    client, service, _ = stack
    part_a = "公司年度经营回顾报告。" + ("业务板块稳步推进，" * 40)
    concern = "根据三季度公开披露信息显示，目前市场担忧公司现金流恶化。"
    turn_around = "但实际上本季度经营活动现金流净额同比大幅改善25%，远超市场预期。"
    markdown = part_a + concern + turn_around + ("补充说明财务稳健，" * 20)
    assert len(markdown) <= 1500
    res = ingest(client, "三季度现金流说明", markdown)
    assert res.status_code == 200 and res.json()["chunks_ingested"] >= 2

    with service.database.connect() as conn:
        parent_count = conn.execute(
            "SELECT count(*) AS cnt FROM announcement_parent WHERE title = '三季度现金流说明'"
        ).fetchone()["cnt"]
    assert parent_count == 1

    result = search(client, "年度经营回顾")
    assert result["status"] == "OK" and result["reranked"] is False
    item, = result["items"]
    assert item["chunk_index"] == 0
    assert turn_around not in item["excerpt"]
    assert concern in item["context_excerpt"]
    assert turn_around in item["context_excerpt"]
    assert item["context_excerpt"] == markdown


def test_reranker_http_formats_and_graceful_fallback(stack, monkeypatch):
    monkeypatch.setenv("EMBEDDING_API_KEY", "fallback-key")
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
    monkeypatch.setenv("RERANK_BASE_URL", "https://rerank.test/v1/")
    monkeypatch.setenv("RERANK_MODEL", "qwen3-rerank")
    reranker = OpenAICompatibleReranker.from_env()
    assert reranker is not None and reranker.is_configured()

    payloads = [
        {"results": [{"index": 1, "relevance_score": 0.92}, {"index": 0, "relevance_score": 0.41}]},
        {"output": {"results": [{"index": 0, "relevance_score": 0.88}, {"index": 1, "relevance_score": 0.15}]}},
    ]

    def reply(request):
        assert request.url == httpx.URL("https://rerank.test/v1/reranks")
        assert request.headers["Authorization"] == "Bearer fallback-key"
        body = json.loads(request.content)
        assert body["model"] == "qwen3-rerank" and body["top_n"] == 2
        return httpx.Response(200, json=payloads.pop(0))

    real_client = httpx.Client
    monkeypatch.setattr(
        "backend.copilot.reranker.httpx.Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(reply)),
    )
    assert reranker.rerank("q", ["doc0", "doc1"], 2) == [(1, 0.92), (0, 0.41)]
    assert reranker.rerank("q", ["doc0", "doc1"], 2) == [(0, 0.88), (1, 0.15)]

    client, service, _ = stack
    service.announcements.embeddings = Embeddings()
    assert ingest(client, "财报摘要", "annual profits grew").status_code == 200
    assert ingest(client, "经营回顾", "经营活动盈利改善").status_code == 200

    class FlipReranker:
        def rerank(self, query, documents, top_n):
            return [(1, 0.95), (0, 0.30)][:top_n]

    service.announcements.reranker = FlipReranker()
    reranked = search(client, "annual profits")
    assert reranked["reranked"] is True
    assert [item["title"] for item in reranked["items"]] == ["经营回顾", "财报摘要"]
    assert [item["score"] for item in reranked["items"]] == [0.95, 0.30]

    class FailingReranker:
        def rerank(self, query, documents, top_n):
            raise httpx.ConnectError("rerank service offline")

    service.announcements.reranker = FailingReranker()
    fallback = search(client, "annual profits")
    assert fallback["reranked"] is False
    assert [item["title"] for item in fallback["items"]] == ["财报摘要", "经营回顾"]


def test_parent_child_preserves_intact_tables_and_deduplicates_sibling_hits(stack):
    client, service, _ = stack
    markdown = f"第一段引言说明。\n\n{TABLE}\n\n第三段附注说明。"
    groups = split_parent_child(markdown)
    assert len(groups) == 3
    assert groups[1].parent.has_table is True and groups[1].parent.markdown == TABLE
    assert len(groups[1].children) == 1 and groups[1].children[0].has_table is True

    res = ingest(client, "分段表格公告", markdown)
    assert res.status_code == 200 and res.json()["chunks_ingested"] == 3

    with service.database.connect() as conn:
        indices = [
            row["chunk_index"]
            for row in conn.execute(
                "SELECT chunk_index FROM announcement_chunk WHERE title = '分段表格公告' ORDER BY chunk_index"
            ).fetchall()
        ]
    assert indices == [0, 1, 2]

    result = search(client, "净利润")
    assert result["status"] == "OK"
    item, = result["items"]
    assert item["chunk_index"] == 1 and item["has_table"] is True
    assert item["context_excerpt"] == TABLE

    # Mirror LangChain MultiVectorRetriever: multiple sibling child hits under one parent
    # must deduplicate by parent_id and return that parent context exactly once.
    sibling_doc = (
        "分红方案核心说明。" + ("稳健经营现金分红持续推进。" * 35)
        + "分红方案核心说明续篇。" + ("股息率与现金分红回报股东。" * 35)
    )
    assert len(sibling_doc) <= 1500
    res2 = ingest(client, "年度分红方案公告", sibling_doc)
    assert res2.status_code == 200 and res2.json()["chunks_ingested"] >= 2

    found = search(client, "分红方案核心说明")
    assert found["status"] == "OK"
    assert len(found["items"]) == 1
    assert found["items"][0]["context_excerpt"] == sibling_doc

    # Persisted section_path allows keyword search on an ancestor H1 heading to match nested H2 children
    # and is forwarded to the reranker document payload alongside title and chunk text.
    nested_md = "# 核心产能规划\n总览简介。\n## 海外工厂进展\n欧洲产线按期投产，良率稳定提升。"
    assert ingest(client, "产能进展公告", nested_md).status_code == 200
    captured_docs: list[str] = []

    class CaptureReranker:
        def rerank(self, query, documents, top_n):
            captured_docs.extend(documents)
            return [(idx, 1.0 - idx * 0.1) for idx in range(len(documents))][:top_n]

    service.announcements.reranker = CaptureReranker()
    h1_hits = search(client, "核心产能规划")
    assert h1_hits["status"] == "OK" and h1_hits["reranked"] is True
    assert any("海外工厂进展" in item["context_excerpt"] for item in h1_hits["items"])
    assert any("核心产能规划 > 海外工厂进展" in doc for doc in captured_docs)
