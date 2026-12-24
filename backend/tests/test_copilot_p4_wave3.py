from __future__ import annotations

import asyncio
import json
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.app import create_app
from backend.copilot.brief import DISCLAIMER
from backend.copilot.financial_source import FinancialReport
from backend.copilot.guardrails import (
    ToolCallGuardrail,
    truncate_middle_utf8,
)
from backend.copilot.mcp_server import create_mcp_server
from backend.copilot.service import CopilotService

PREFIX = "/api/copilot"


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if event_name and data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


class StubFinancialSource:
    def reports(self, symbol: str):
        if symbol != "600519.SH":
            return []
        pub = datetime.fromisoformat("2026-10-25T00:00:00+08:00")
        return [
            FinancialReport(
                date(2025, 9, 30), Decimal("1000"), Decimal("400"), Decimal("100"),
                Decimal("2000"), Decimal("350"), None, None,
                "akshare_financial_abstract", "2025Q3", "https://example.test/q3-25", None,
            ),
            FinancialReport(
                date(2025, 12, 31), Decimal("1400"), Decimal("550"), Decimal("140"),
                Decimal("2100"), Decimal("500"), None, None,
                "akshare_financial_abstract", "2025FY", "https://example.test/fy-25", None,
            ),
            FinancialReport(
                date(2026, 9, 30), Decimal("1200"), Decimal("500"), Decimal("100"),
                Decimal("2300"), Decimal("480"), Decimal("21.30"), Decimal("7.85"),
                "akshare_financial_abstract", "2026Q3", "https://example.test/q3-26", pub,
            ),
        ]


class StubBarSource:
    def daily_bars(self, listing, start, end, adjust):
        return []


@pytest.fixture
def database_url():
    url = os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("Wave 3 integration needs DATABASE_URL and two local Redis instances")
    schema = "copilot_wave3_" + uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield make_conninfo(url, options=f"-c search_path={schema},public")
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def _make_service(
    database_url: str,
    *,
    chat_llm=None,
    tool_policy_hook=None,
    etf_source=None,
    announcement_source=None,
    news_source=None,
):
    redis_url = os.getenv("REDIS_URL") or "redis://127.0.0.1:6379/13"
    lock_url = os.getenv("REDIS_LOCK_URL") or "redis://127.0.0.1:6380/13"
    service = CopilotService(
        database_url,
        redis_url,
        lock_url,
        bar_sources=(StubBarSource(),),
        financial_source=StubFinancialSource(),
        chat_llm=chat_llm,
        tool_policy_hook=tool_policy_hook,
        etf_source=etf_source,
        announcement_source=announcement_source,
        news_source=news_source,
    )
    assert service.cache_redis.ping() and service.lock_redis.ping()
    service.cache_redis.flushdb()
    service.lock_redis.flushdb()
    return service


@pytest.fixture
def stack(tmp_path, database_url, monkeypatch):
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)
    service = _make_service(database_url)
    try:
        with TestClient(create_app(tmp_path, copilot=service)) as client:
            yield client, service
    finally:
        service.cache_redis.flushdb()
        service.lock_redis.flushdb()
        service.close()


def _seed_bars(service: CopilotService, symbol: str, trade_date_str: str, *, close: str, pct_chg: str, volume: int, preceding_vol: int = 1000):
    service.ready()
    target = date.fromisoformat(trade_date_str)
    expires = datetime.now(timezone.utc) + timedelta(hours=12)
    rows = []
    for offset in range(29, 0, -1):
        d = target - timedelta(days=offset)
        rows.append((symbol, d, "qfq", Decimal("100.00"), Decimal("101.00"), Decimal("99.00"), Decimal("100.00"), preceding_vol, Decimal("100000.00"), Decimal("0.10")))
    rows.append((symbol, target, "qfq", Decimal(close), Decimal(close), Decimal(close), Decimal(close), volume, Decimal("500000.00"), Decimal(pct_chg)))

    with service.database.connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO market_bar_cache (symbol, trade_date, adjust, open, high, low, close, volume, amount, pct_chg)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (symbol, trade_date, adjust) DO UPDATE SET
                    close = EXCLUDED.close, volume = EXCLUDED.volume, pct_chg = EXCLUDED.pct_chg
                """,
                rows,
            )
        conn.execute(
            """
            INSERT INTO market_bar_sync (symbol, adjust, covered_days, expires_at)
            VALUES (%s, 'qfq', %s, %s)
            ON CONFLICT (symbol, adjust) DO UPDATE SET
                covered_days = EXCLUDED.covered_days, expires_at = EXCLUDED.expires_at
            """,
            (symbol, len(rows), expires),
        )


def test_truncate_middle_utf8_preserves_head_tail_and_byte_budget():
    unit = "贵州茅台公告正文内容示例📊"
    long_text = "HEAD_MARKER_" + (unit * 1200) + "_TAIL_MARKER"
    assert len(long_text.encode("utf-8")) > 20_480

    truncated = truncate_middle_utf8(long_text, max_bytes=20_480)
    encoded = truncated.encode("utf-8")
    assert len(encoded) <= 20_480
    assert truncated.startswith("HEAD_MARKER_")
    assert truncated.endswith("_TAIL_MARKER")
    assert f"original {len(long_text.encode('utf-8'))} bytes" in truncated
    assert "tokens," in truncated and "lines;" in truncated and "refine your query" in truncated
    assert truncated.encode("utf-8").decode("utf-8") == truncated


def test_mcp_five_tools_discovery_execution_and_truncation(stack):
    client, service = stack
    service.ready()
    _seed_bars(service, "600519.SH", "2026-12-12", close="1520.00", pct_chg="1.82", volume=2450)
    big_body = "START_ANNOUNCEMENT " + ("核心业务收入与现金流稳步增长。" * 1500) + " END_ANNOUNCEMENT"
    client.post(
        PREFIX + "/announcements/ingest",
        json={
            "symbol": "600519.SH",
            "title": "贵州茅台2026年三季度超长公告",
            "published_at": "2026-10-26T08:00:00+08:00",
            "source_name": "巨潮资讯",
            "source_url": "https://example.test/big-ann",
            "content_markdown": big_body,
        },
    )

    mcp = create_mcp_server(service, max_output_bytes=20_480)
    tools = asyncio.run(mcp.list_tools())
    tool_names = {t.name for t in tools}
    assert tool_names == {
        "search_symbol",
        "get_market_snapshot",
        "get_financial_metrics",
        "search_announcements",
        "get_watchlist_brief",
        "get_market_news",
        "read_cached_output",
        "search_chat_history",
        "read_chat_history",
        "memory_search",
        "memory_write",
        "memory_update",
        "memory_forget",
        "goal_create",
        "goal_update",
        "goal_list",
        "task_dispatch",
        "start_stock_research",
        "continue_research",
        "cancel_research",
        "get_research_status",
        "list_research_reports",
        "read_research_report",
    }

    async def _call_all():
        sym_res = await mcp.call_tool("search_symbol", {"query": "600519", "limit": 5})
        mkt_res = await mcp.call_tool("get_market_snapshot", {"symbol": "600519.SH", "days": 30})
        fin_res = await mcp.call_tool("get_financial_metrics", {"symbol": "600519.SH", "periods": 4})
        ann_res = await mcp.call_tool("search_announcements", {"symbol": "600519.SH", "query": "业务收入", "top_k": 5})
        brief_res = await mcp.call_tool("get_watchlist_brief", {"trade_date": None})
        return sym_res, mkt_res, fin_res, ann_res, brief_res

    sym_res, mkt_res, fin_res, ann_res, brief_res = asyncio.run(_call_all())

    def _extract_text(res):
        blocks = res[0] if isinstance(res, tuple) else res
        return blocks[0].text

    sym_json = json.loads(_extract_text(sym_res))
    assert sym_json["items"][0]["symbol"] == "600519.SH"
    assert sym_json["source"]

    mkt_json = json.loads(_extract_text(mkt_res))
    assert mkt_json["symbol"] == "600519.SH"
    assert mkt_json["source"] in ("redis_cache", "postgres_cache")
    assert mkt_json["as_of"] == "2026-12-12"

    fin_json = json.loads(_extract_text(fin_res))
    assert fin_json["status"] == "OK"
    assert fin_json["as_of"] == "2026-09-30"
    assert fin_json["source"] == "akshare_financial_abstract"

    ann_text = _extract_text(ann_res)
    assert len(ann_text.encode("utf-8")) <= 20_480
    assert "truncated" in ann_text
    assert "original" in ann_text

    brief_json = json.loads(_extract_text(brief_res))
    assert brief_json["source"] == "eod_brief"
    assert brief_json["disclaimer"] == DISCLAIMER


def test_pre_tool_guardrail_fail_closed_and_paired_self_healing(tmp_path, database_url, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)

    # 1. Unit checks: invalid symbol, unknown tool, max_calls_per_turn
    g = ToolCallGuardrail(max_calls_per_turn=2, fail_closed=True)
    bad_sym = g.check("call_1", "get_market_snapshot", {"symbol": "INVALID"})
    assert bad_sym.allowed is False
    assert bad_sym.tool_message["tool_call_id"] == "call_1"
    assert json.loads(bad_sym.tool_message["content"])["status"] == "blocked"

    bad_tool = g.check("call_2", "drop_database", {})
    assert bad_tool.allowed is False
    assert bad_tool.tool_message["tool_call_id"] == "call_2"

    over_limit = g.check("call_3", "search_symbol", {"query": "600519"})
    assert over_limit.allowed is False
    assert "max_calls_per_turn" in over_limit.reason

    # 2. Integration: policy_hook raises RuntimeError -> fail_closed blocks, paired tool_call_id delivered to LLM to self-heal
    class SelfHealingStubLLM:
        def __init__(self):
            self.calls = 0
            self.seen_messages = []

        def chat(self, messages, tools):
            self.calls += 1
            self.seen_messages.append(list(messages))
            if self.calls == 1:
                return {
                    "content": "",
                    "finish_reason": "tool_calls", "tool_calls": [
                        {"id": "call_blocked_99", "name": "get_market_snapshot", "arguments": {"symbol": "600519.SH"}},
                    ],
                }
            if self.calls == 2:
                tool_msgs = [m for m in messages if m.get("role") == "tool" and m.get("tool_call_id") == "call_blocked_99"]
                assert len(tool_msgs) == 1
                assert json.loads(tool_msgs[0]["content"])["status"] == "blocked"
                return {
                    "content": "",
                    "finish_reason": "tool_calls", "tool_calls": [
                        {"id": "call_ok_100", "name": "search_symbol", "arguments": {"query": "600519", "limit": 5}},
                    ],
                }
            return {
                "content": "已通过证券检索工具确认 600519.SH（贵州茅台）在目录中可用。",
                "tool_calls": [],
            }

    def policy_hook(tool_name: str, args: dict):
        if tool_name == "get_market_snapshot":
            raise RuntimeError("policy service timeout")

    stub_llm = SelfHealingStubLLM()
    service = _make_service(database_url, chat_llm=stub_llm, tool_policy_hook=policy_hook)
    try:
        with TestClient(create_app(tmp_path, copilot=service)) as client:
            resp = client.post(
                PREFIX + "/chat/stream",
                json={"message": "查询 600519.SH 行情", "symbol": "600519.SH"},
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            tool_ends = [data for ev, data in events if ev == "tool_end"]
            assert len(tool_ends) == 2
            assert tool_ends[0]["tool_call_id"] == "call_blocked_99"
            assert tool_ends[0]["status"] == "blocked"
            assert tool_ends[1]["tool_call_id"] == "call_ok_100"
            assert tool_ends[1]["status"] == "ok"
            done = [data for ev, data in events if ev == "done"][0]
            assert done["compliance_triggered"] is False
    finally:
        service.cache_redis.flushdb()
        service.lock_redis.flushdb()
        service.close()


def test_sse_withholds_unsupported_financial_chunks(tmp_path, database_url, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)

    chunks = ["根据公开数据，", "贵州茅台近 4 期营收保持稳健，", "请结合最新年报与风险提示综合判断。"]

    class DirectStreamStubLLM:
        def chat(self, messages, tools):
            return {
                "content": "".join(chunks),
                "chunks": chunks,
                "tool_calls": [],
            }

    service = _make_service(database_url, chat_llm=DirectStreamStubLLM())
    try:
        with TestClient(create_app(tmp_path, copilot=service)) as client:
            resp = client.post(
                PREFIX + "/chat/stream",
                json={"message": "分析一下贵州茅台", "symbol": "600519.SH"},
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            token_chunks = [data["delta"] for ev, data in events if ev == "token"]
            assert '暂未查到' in ''.join(token_chunks) and '稳健' not in resp.text
            assert [ev for ev, _ in events if ev == "replace"] == []

            cards = [data for ev, data in events if ev == "card"]
            assert len(cards) == 1
            assert cards[0]["disclaimer"] == DISCLAIMER

            dones = [data for ev, data in events if ev == "done"]
            assert len(dones) == 1
            assert dones[0]["compliance_triggered"] is False
    finally:
        service.cache_redis.flushdb()
        service.lock_redis.flushdb()
        service.close()


def test_unknown_publication_time_is_not_assigned_fetch_time(monkeypatch):
    from backend.copilot.market_intel import AKShareAnnouncementSync, AKShareMarketNews

    def request(action, *args, **kwargs):
        if action == "announcements":
            return [{"kind": "cninfo_disclosure", "row": {"公告标题": "报告", "公告时间": "未知"}},
                    {"kind": "cninfo_disclosure", "row": {"公告标题": "报告", "公告时间": "2026-04-16"}}]
        return {"rows": [{"标题": "没有时间"}, {"标题": "有效时间", "发布时间": "2026-04-16T07:30:00Z"}]}

    monkeypatch.setattr("backend.copilot.market_intel.akshare_request", request)
    item, = AKShareAnnouncementSync().fetch("600519.SH", "stock", 5)
    assert item.published_at.date() == date(2026, 4, 16)
    news, = AKShareMarketNews().fetch(5)["items"]
    assert news["title"] == "有效时间" and news["published_at"] == "2026-04-16T15:30:00+08:00"


@pytest.mark.parametrize("fallback", [False, True])
def test_brief_only_uses_sources_known_before_close(stack, monkeypatch, fallback):
    client, service = stack
    for instant, title in [
        ("2026-04-16T14:59:00+08:00", "盘中新闻"),
        ("2026-04-16T15:00:00+08:00", "收盘披露"),
        ("2026-04-16T16:30:00+08:00", "盘后披露"),
        ("2026-04-17T08:00:00+08:00", "次日新闻"),
        ("2026-04-16T00:00:00+08:00", "仅有日期"),
    ]:
        client.post(PREFIX + "/announcements/ingest", json={
            "symbol": "300750.SZ", "title": title, "source_name": "媒体",
            "source_url": "https://example.test/report", "published_at": instant,
            "content_markdown": "宁德时代 订单 业绩",
        }).raise_for_status()
    if fallback:
        monkeypatch.setattr(service.announcements, "search", lambda *a, **kw: {"items": []})
    text, refs = service.brief._attribute_anomaly("300750.SZ", "宁德时代", date(2026, 4, 16))
    assert [r["title"] for r in refs] == ["盘中新闻"]
    assert datetime.fromisoformat(refs[0]["published_instant"]) == datetime.fromisoformat("2026-04-16T14:59:00+08:00")
    assert "媒体" in text and "公告" not in text


def test_undated_same_day_disclosures_do_not_crowd_out_prior_evidence(stack):
    client, service = stack
    for i in range(7):
        client.post(PREFIX + "/announcements/ingest", json={
            "symbol": "300750.SZ", "title": f"订单{i}", "source_name": "媒体",
            "source_url": "https://example.test/report",
            "published_at": "2026-04-16T00:00:00+08:00" if i else "2026-04-15T19:00:00+08:00",
            "content_markdown": "宁德时代 订单 业绩",
        }).raise_for_status()
    _, refs = service.brief._attribute_anomaly("300750.SZ", "宁德时代", date(2026, 4, 16))
    assert [r["title"] for r in refs] == ["订单0"]


def test_financial_tool_carries_publication_date_and_link(stack):
    _, service = stack
    service.ready()
    data = service.toolbox.get_financial_metrics("600519.SH")
    facts, citations = [], []
    service.agent._collect_evidence("get_financial_metrics", data, facts, citations)
    assert facts and citations == [{"title": "2026Q3", "source_name": "akshare_financial_abstract",
                                    "source_url": "https://example.test/q3-26", "published_at": "2026-10-25T00:00:00+08:00","published_precision":"date_only"}]
    data.pop("citation")
    facts, citations = [], []
    service.agent._collect_evidence("get_financial_metrics", data, facts, citations)
    assert not facts and not citations


def test_eod_brief_empty_anomaly_attribution_and_cache_invalidation(stack):
    client, service = stack

    # 1. Empty watchlist
    empty_resp = client.get(PREFIX + "/brief/eod")
    assert empty_resp.status_code == 200
    empty_data = empty_resp.json()
    assert empty_data["watchlist_count"] == 0
    assert empty_data["anomaly_count"] == 0
    assert len(empty_data["prompt_chips"]) >= 3
    assert empty_data["items"] == []
    assert empty_data["disclaimer"] == DISCLAIMER

    # 2. Seed 3 watchlist symbols + bars + announcement for 300750.SZ
    for sym in ("300750.SZ", "600519.SH", "510300.SH"):
        r = client.post(PREFIX + "/watchlist", json={"symbol": sym, "asset_type": "auto", "group_name": "核心观察"})
        assert r.status_code == 201

    _seed_bars(service, "300750.SZ", "2026-12-12", close="265.40", pct_chg="4.25", volume=2150, preceding_vol=1000)
    _seed_bars(service, "600519.SH", "2026-12-12", close="1480.00", pct_chg="-3.50", volume=1100, preceding_vol=1000)
    _seed_bars(service, "510300.SH", "2026-12-12", close="4.05", pct_chg="0.50", volume=1000, preceding_vol=1000)

    ing = client.post(
        PREFIX + "/announcements/ingest",
        json={
            "symbol": "300750.SZ",
            "title": "宁德时代签署海外储能大额订单公告",
            "published_at": "2026-12-11T18:00:00+08:00",
            "source_name": "巨潮资讯",
            "source_url": "https://example.test/300750-order",
            "content_markdown": "公司与海外客户签署储能电池长期供货协议，预计对未来经营业绩产生积极影响。",
        },
    )
    assert ing.status_code == 200

    brief_resp = client.get(PREFIX + "/brief/eod", params={"trade_date": "2026-12-12"})
    assert brief_resp.status_code == 200
    brief = brief_resp.json()
    assert brief["trade_date"] == "2026-12-12"
    assert brief["watchlist_count"] == 3
    assert brief["anomaly_count"] == 2
    assert 3 <= len(brief["prompt_chips"]) <= 5
    assert brief["disclaimer"] == DISCLAIMER

    items_by_sym = {it["symbol"]: it for it in brief["items"]}
    assert set(items_by_sym.keys()) == {"300750.SZ", "600519.SH"}

    catl = items_by_sym["300750.SZ"]
    assert catl["anomaly_tags"] == ["涨幅超3%", "放量异动"]
    assert catl["volume_ratio"] == "2.15"
    assert "宁德时代签署海外储能大额订单公告" in catl["attribution"]
    assert len(catl["citations"]) >= 1
    assert catl["citations"][0]["published_at"] == "2026-12-11"

    moutai = items_by_sym["600519.SH"]
    assert moutai["anomaly_tags"] == ["跌幅超3%"]
    assert moutai["attribution"] == "暂未查到直接公开公告催化"
    assert moutai["citations"] == []

    # Verify Redis cache populated & invalidated on watchlist mutation
    assert next(service.cache_redis.scan_iter("brief:eod:v3:2026-12-12:*"),None) is not None
    del_resp = client.delete(PREFIX + "/watchlist/510300.SH")
    assert del_resp.status_code == 200
    assert next(service.cache_redis.scan_iter("brief:eod:v3:2026-12-12:*"),None) is None


def test_e2e_sse_chat_stream_order_citations_and_no_evidence(stack):
    client, service = stack
    _seed_bars(service, "600519.SH", "2026-12-12", close="1520.00", pct_chg="1.82", volume=2450)
    client.post(
        PREFIX + "/announcements/ingest",
        json={
            "symbol": "600519.SH",
            "title": "贵州茅台2026年第三季度报告",
            "published_at": "2026-10-26T08:00:00+08:00",
            "source_name": "巨潮资讯",
            "source_url": "https://example.test/600519-q3",
            "content_markdown": "报告期内公司营业收入与归母净利润稳步增长，现金流充沛。",
        },
    )

    resp = client.post(
        PREFIX + "/chat/stream",
        json={"message": "帮我看看茅台三季报有没有雷", "symbol": "600519.SH", "session_id": "sess-1"},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")

    events = _parse_sse(resp.text)
    names = [ev for ev, _ in events]
    assert names[0] == "agent_start"
    assert names[-2] == "card"
    assert names[-1] == "done"
    assert "tool_start" in names and "tool_end" in names
    assert "token" in names

    agent_start = events[0][1]
    done = events[-1][1]
    card = events[-2][1]
    assert agent_start["run_id"] == done["run_id"]
    assert agent_start["session_id"] == "sess-1"
    assert done["evidence_count"] >= 1
    assert done["compliance_triggered"] is False
    assert card["disclaimer"] == DISCLAIMER
    assert len(card["citations"]) >= 1

    # NO_EVIDENCE case on symbol without bars/financials/announcements
    no_ev_resp = client.post(
        PREFIX + "/chat/stream",
        json={"message": "帮我看看 830799.BJ 财报怎么样", "symbol": "830799.BJ"},
    )
    assert no_ev_resp.status_code == 200
    no_ev_events = _parse_sse(no_ev_resp.text)
    no_ev_done = [data for ev, data in no_ev_events if ev == "done"][0]
    no_ev_tokens = "".join(data["delta"] for ev, data in no_ev_events if ev == "token")
    assert no_ev_done["evidence_count"] == 0
    assert "暂未查到" in no_ev_tokens


def test_deerflow_fingerprint_loop_detection_and_langgraph_retry_policy(tmp_path, database_url, monkeypatch):
    import httpx

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)

    # 1. DeerFlow loop_detection_middleware: 2nd identical call warns, 3rd hard-stops into tool-free wrap-up
    class LoopingStubLLM:
        def __init__(self):
            self.calls = 0
            self.saw_warning = False
            self.wrap_up_tools = None

        def chat(self, messages, tools):
            self.calls += 1
            if any("重复调用" in str(m.get("content", "")) for m in messages):
                self.saw_warning = True
            if not tools:
                self.wrap_up_tools = tools
                return {"content": "已停止重复查询，基于已有数据完成总结。", "tool_calls": []}
            return {
                "content": "",
                "finish_reason": "tool_calls", "tool_calls": [
                    {"id": f"loop_{self.calls}", "name": "search_symbol", "arguments": {"query": "600519", "limit": 5}},
                ],
            }

    loop_llm = LoopingStubLLM()
    svc_loop = _make_service(database_url, chat_llm=loop_llm)
    try:
        with TestClient(create_app(tmp_path, copilot=svc_loop)) as client:
            resp = client.post(PREFIX + "/chat/stream", json={"message": "查询茅台", "symbol": "600519.SH"})
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            tool_ends = [data for ev, data in events if ev == "tool_end"]
            tokens = "".join(data["delta"] for ev, data in events if ev == "token")
            assert [t["status"] for t in tool_ends] == ["ok", "ok", "blocked"]
            assert loop_llm.saw_warning is True
            assert loop_llm.wrap_up_tools == []
            assert loop_llm.calls == 4  # 3 tool attempts + 1 tool-free graceful wrap-up
            assert "暂未查到" in tokens and "完成总结" not in tokens
    finally:
        svc_loop.cache_redis.flushdb()
        svc_loop.lock_redis.flushdb()
        svc_loop.close()

    # 2. LangGraph RetryPolicy retries transient ConnectError AND HTTP 429, but fails fast on HTTP 401
    class Flaky429LLM:
        def __init__(self):
            self.attempts = 0

        def chat(self, messages, tools):
            self.attempts += 1
            if self.attempts == 1:
                req = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
                resp = httpx.Response(429, request=req)
                raise httpx.HTTPStatusError("rate limited", request=req, response=resp)
            return {"content": "遇到429限流后已自动重试并完成客观回答。", "tool_calls": []}

    flaky_llm = Flaky429LLM()
    svc_retry = _make_service(database_url, chat_llm=flaky_llm)
    try:
        with TestClient(create_app(tmp_path, copilot=svc_retry)) as client:
            resp = client.post(PREFIX + "/chat/stream", json={"message": "测试重试"})
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            tokens = "".join(data["delta"] for ev, data in events if ev == "token")
            assert flaky_llm.attempts == 2
            assert "429限流后已自动重试" in tokens
    finally:
        svc_retry.cache_redis.flushdb()
        svc_retry.lock_redis.flushdb()
        svc_retry.close()

    class Auth401LLM:
        def __init__(self):
            self.attempts = 0

        def chat(self, messages, tools):
            self.attempts += 1
            req = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
            resp = httpx.Response(401, request=req)
            raise httpx.HTTPStatusError("unauthorized", request=req, response=resp)

    auth_llm = Auth401LLM()
    svc_auth = _make_service(database_url, chat_llm=auth_llm)
    try:
        with TestClient(create_app(tmp_path, copilot=svc_auth)) as client:
            resp = client.post(PREFIX + "/chat/stream", json={"message": "测试401不重试", "symbol": "600519.SH"})
            assert resp.status_code == 200
            assert auth_llm.attempts == 1  # Non-retryable 401 fails fast without burning retries
    finally:
        svc_auth.cache_redis.flushdb()
        svc_auth.lock_redis.flushdb()
        svc_auth.close()


def test_anti_shortcut_single_schema_true_streaming_and_graceful_wrap_up(tmp_path, database_url, monkeypatch):
    import httpx
    from backend.copilot.agent import _DeepSeekChatClient

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("COPILOT_MAX_STEPS", "2")
    monkeypatch.setenv("COPILOT_MAX_TOOL_CALLS", "10")

    # 1. Single source of truth: agent tool schemas must match FastMCP list_tools() 1-to-1
    svc_schema = _make_service(database_url)
    try:
        assert svc_schema.agent.max_steps == 2
        assert svc_schema.agent.max_calls_per_turn == 10
        mcp_tools = asyncio.run(create_mcp_server(svc_schema).list_tools())
        exported = svc_schema.toolbox.openai_tool_schemas()
        assert [t["function"]["name"] for t in exported] == [t.name for t in mcp_tools]
        assert {t["function"]["name"]: t["function"]["parameters"] for t in exported} == {
            t.name: t.inputSchema for t in mcp_tools
        }
    finally:
        svc_schema.close()

    # 2. True live streaming via LangGraph get_stream_writer:
    # Chunk 2 is blocked on an Event until AFTER the caller receives the first SSE token frame.
    # A fake post-hoc slicer would deadlock/timeout here; only true live streaming passes.
    chunk2_gate = Event()
    stream_finished = False
    token_seen_before_finish = False

    class LiveStreamingLLM:
        def chat_stream(self, messages, tools):
            nonlocal stream_finished
            yield {"type": "delta", "delta": "你好！"}
            assert chunk2_gate.wait(timeout=5), "First token was not streamed live before chunk 2!"
            yield {"type": "delta", "delta": "很高兴见到你。"}
            stream_finished = True
            yield {
                "type": "done",
                "content": "你好！很高兴见到你。",
                "tool_calls": [],
            }

    svc_stream = _make_service(database_url, chat_llm=LiveStreamingLLM())
    try:
        for frame in svc_stream.agent.stream_chat("你好"):
            if frame.startswith("event: token\n") and not stream_finished:
                token_seen_before_finish = True
                chunk2_gate.set()
        assert stream_finished is True
        assert token_seen_before_finish is True
    finally:
        chunk2_gate.set()
        svc_stream.cache_redis.flushdb()
        svc_stream.lock_redis.flushdb()
        svc_stream.close()

    # 3. Graceful wrap-up when hitting COPILOT_MAX_STEPS=2: model gets a final tools=[] pass
    class StepLimitLLM:
        def __init__(self):
            self.calls = []

        def chat(self, messages, tools):
            step_idx = len(self.calls)
            self.calls.append({"tools_len": len(tools), "last_msg": messages[-1]["content"]})
            if step_idx == 0:
                return {
                    "content": "",
                    "finish_reason": "tool_calls", "tool_calls": [{"id": "c1", "name": "search_symbol", "arguments": {"query": "600519", "limit": 3}}],
                }
            if step_idx == 1:
                return {
                    "content": "",
                    "finish_reason": "tool_calls", "tool_calls": [{"id": "c2", "name": "search_symbol", "arguments": {"query": "300750", "limit": 3}}],
                }
            assert tools == []
            return {"content": "已达查询步数上限，综合两家公司检索结果完成优雅总结。", "tool_calls": []}

    step_llm = StepLimitLLM()
    svc_wrap = _make_service(database_url, chat_llm=step_llm)
    try:
        with TestClient(create_app(tmp_path, copilot=svc_wrap)) as client:
            resp = client.post(PREFIX + "/chat/stream", json={"message": "对比600519和300750"})
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            tokens = "".join(data["delta"] for ev, data in events if ev == "token")
            assert len(step_llm.calls) == 3
            assert step_llm.calls[0]["tools_len"] == 23
            assert step_llm.calls[1]["tools_len"] == 23
            assert step_llm.calls[2]["tools_len"] == 0
            assert "已达到本轮工具查询上限" in step_llm.calls[2]["last_msg"]
            assert "暂未查到" in tokens and "优雅总结" not in tokens
    finally:
        svc_wrap.cache_redis.flushdb()
        svc_wrap.lock_redis.flushdb()
        svc_wrap.close()

    # 4. _DeepSeekChatClient.chat_stream uses official openai.OpenAI SDK + omits empty tools=[]
    captured_payloads = []
    sse_body = (
        'data: {"id":"chatcmpl-1","object":"chat.completion.chunk","created":1,"model":"deepseek-chat","choices":[{"index":0,"delta":{"content":"第一段"},"finish_reason":null}]}\n\n'
        'data: {"id":"chatcmpl-1","object":"chat.completion.chunk","created":1,"model":"deepseek-chat","choices":[{"index":0,"delta":{"content":"第二段"},"finish_reason":null}]}\n\n'
        'data: {"id":"chatcmpl-1","object":"chat.completion.chunk","created":1,"model":"deepseek-chat","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
        'data: [DONE]\n\n'
    ).encode("utf-8")

    def mock_handler(request):
        captured_payloads.append(json.loads(request.content))
        return httpx.Response(200, content=sse_body, headers={"content-type": "text/event-stream"})

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://deepseek.test")
    mock_http = httpx.Client(transport=httpx.MockTransport(mock_handler))
    try:
        ds_client = _DeepSeekChatClient(http_client=mock_http)
        streamed = list(ds_client.chat_stream([{"role": "user", "content": "hi"}], []))
    finally:
        mock_http.close()
    assert [e["type"] for e in streamed] == ["delta", "delta", "done"]
    assert streamed[-1]["content"] == "第一段第二段"
    assert captured_payloads[0]["stream"] is True
    assert "tools" not in captured_payloads[0]


def test_etf_penetration_auto_announcement_sync_and_market_news_tool(database_url):
    from backend.copilot.market_intel import AnnouncementSyncItem

    etf_calls: list[str] = []
    ann_calls: list[tuple[str, str, str | None, str | None]] = []
    news_calls: list[int] = []
    embed_batches: list[int] = []

    class BatchCountingEmbeddings:
        def embed(self, texts: list[str]) -> list[list[float]]:
            embed_batches.append(len(texts))
            return [[0.01] * 1024 for _ in texts]

    class FakeEtfSource:
        def fetch(self, symbol: str):
            etf_calls.append(symbol)
            return {
                "status": "OK",
                "symbol": symbol,
                "asset_type": "etf",
                "holdings_period": "2026年3季度股票投资明细",
                "industry_as_of": "2026-09-30",
                "as_of": "2026-09-30",
                "source": "etf_profile",
                "computed_by": "deterministic_python",
                "top_holdings": [
                    {"code": "600919", "name": "江苏银行", "weight_pct": "2.85", "shares_wan": "100.00", "market_value_wan": "900.00"},
                ],
                "industry_allocation": [
                    {"industry": "金融业", "weight_pct": "36.70", "market_value_wan": "92776.48"},
                ],
                "dividends": [{"date": "2026-06-15", "cumulative_dividend": "0.12"}],
                "source_url": "https://fundf10.eastmoney.com/ccmx_512890.html",
            }

    class FakeAnnSource:
        def fetch(self, symbol: str, asset_type: str, limit: int, *, start_date=None, end_date=None):
            ann_calls.append((symbol, asset_type, start_date, end_date))
            if start_date == "2019-01-01":
                return [
                    AnnouncementSyncItem(
                        title="华泰柏瑞红利低波ETF2019年年报",
                        published_at=datetime(2020, 3, 28, 9, 0, tzinfo=timezone.utc),
                        source_name="东方财富基金公告",
                        source_url="https://example.test/etf-2019",
                        content_markdown="# 2019年年度报告\n\n2019年基金运作平稳，历史分红稳健。",
                    ),
                ]
            return [
                AnnouncementSyncItem(
                    title="华泰柏瑞红利低波ETF分红公告",
                    published_at=datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc),
                    source_name="东方财富基金公告",
                    source_url="https://example.test/etf-div",
                    content_markdown="# 华泰柏瑞红利低波ETF分红公告\n\n本次分红方案每10份派发0.25元。",
                ),
                AnnouncementSyncItem(
                    title="华泰柏瑞红利低波ETF2026年三季报",
                    published_at=datetime(2026, 10, 25, 9, 0, tzinfo=timezone.utc),
                    source_name="东方财富基金公告",
                    source_url="https://example.test/etf-q3",
                    content_markdown="# 2026年三季报\n\n三季度末基金规模持续增长。",
                ),
            ]

    class FakeNewsSource:
        def fetch(self, limit: int):
            news_calls.append(limit)
            return {
                "status": "OK",
                "source": "cailianpress_wire",
                "as_of": "2026-12-15T23:00:00+08:00",
                "items": [
                    {
                        "title": "高股息红利板块成交放量",
                        "summary": "财联社电报：银行与公用事业高股息标的获长线资金增配。",
                        "published_at": "2026-12-15T23:00:00+08:00",
                        "source_name": "财联社电报",
                        "source_url": "https://www.cls.cn/telegraph",
                    },
                ],
            }

    svc = _make_service(
        database_url,
        etf_source=FakeEtfSource(),
        announcement_source=FakeAnnSource(),
        news_source=FakeNewsSource(),
    )
    svc.announcements.embeddings = BatchCountingEmbeddings()
    svc.ready()
    try:
        # 1. ETF penetration via get_financial_metrics + Redis cache hit on 2nd call
        etf_res = svc.toolbox.execute("get_financial_metrics", {"symbol": "512890.SH", "periods": 4})
        assert etf_res.data["status"] == "OK" and etf_res.data["asset_type"] == "etf"
        assert etf_res.data["industry_allocation"][0]["industry"] == "金融业"
        assert etf_res.data["top_holdings"][0]["name"] == "江苏银行"
        svc.toolbox.execute("get_financial_metrics", {"symbol": "512890.SH", "periods": 4})
        assert etf_calls == ["512890.SH"]

        # 2. Batch embedding on lazy auto-sync (2 docs -> 1 batch call, NOT 2 serial calls) + cooldown
        ann_res = svc.toolbox.execute("search_announcements", {"symbol": "512890.SH", "query": "分红方案", "top_k": 5})
        assert ann_res.data["status"] == "OK"
        assert "分红公告" in ann_res.data["items"][0]["title"]
        assert embed_batches[0] == 2  # Both synced announcements embedded in a single batch HTTP call!
        svc.toolbox.execute("search_announcements", {"symbol": "512890.SH", "query": "分红方案", "top_k": 5})
        assert len(ann_calls) == 1

        # 3. Historical date-range freedom: LLM can query arbitrary older years (e.g. 2019-2020) on demand
        hist_res = svc.toolbox.execute(
            "search_announcements",
            {"symbol": "512890.SH", "query": "年度报告", "top_k": 5, "start_date": "2019-01-01", "end_date": "2020-12-31"},
        )
        assert hist_res.data["status"] == "OK"
        assert "2019年年报" in hist_res.data["items"][0]["title"]
        assert ann_calls[-1] == ("512890.SH", "etf", "2019-01-01", "2020-12-31")

        # 4. Cailianpress 7x24 wire tool + Redis cache hit on 2nd call
        news_res = svc.toolbox.execute("get_market_news", {"query": "红利", "limit": 5})
        assert news_res.data["status"] == "OK"
        assert news_res.data["source"] == "cailianpress_wire"
        assert "高股息" in news_res.data["items"][0]["title"]
        svc.toolbox.execute("get_market_news", {"query": "红利", "limit": 5})
        assert len(news_calls) == 1
    finally:
        svc.cache_redis.flushdb()
        svc.lock_redis.flushdb()
        svc.close()


def test_real_data_fixes_etf_year_news_order_keyword_search_and_ann_quota(database_url: str, monkeypatch):
    """Boundary tests for real-data smoke fixes:
    1) ETF year pass-through + cache isolation + newest as_of
    2) Global wire descending sort + keyword news search + honest NO_EVIDENCE on miss
    3) Independent disclosure vs symbol-news quotas in AKShareAnnouncementSync
    """
    from backend.copilot import market_intel
    from backend.copilot.guardrails import ToolCallGuardrail

    # Guardrail validation for optional year on get_financial_metrics
    guard = ToolCallGuardrail()
    ok_dec = guard.check("c1", "get_financial_metrics", {"symbol": "515880.SH", "year": 2024})
    assert ok_dec.allowed and ok_dec.args["year"] == 2024
    bad_dec = guard.check("c2", "get_financial_metrics", {"symbol": "515880.SH", "year": 1995})
    assert not bad_dec.allowed

    # AKShareEtfProfile as_of must pick newest date across holdings/industry/dividends
    def fake_etf_req(action, timeout, **kwargs):
        assert action == "etf_profile"
        assert kwargs["year"] == 2026
        return {
            "holdings": [{"季度": "2026年3季度股票投资明细", "股票代码": "300502", "股票名称": "新易盛", "占净值比例": "14.35"}],
            "industries": [
                {"截止时间": "515880", "行业类别": "异常行", "占净值比例": "0.00"},
                {"截止时间": "2026-09-30", "行业类别": "制造业", "占净值比例": "99.12"},
            ],
            "dividends": [{"日期": "2026-12-01", "累计分红": "0.00"}],
        }

    monkeypatch.setattr(market_intel, "akshare_request", fake_etf_req)
    prof = market_intel.AKShareEtfProfile().fetch("515880.SH", year=2026)
    assert prof["industry_as_of"] == "2026-09-30"
    assert prof["as_of"] == "2026-09-30"
    assert prof["industry_allocation"][0]["industry"] == "制造业"
    assert prof["requested_year"] == 2026

    # Explicit historical year with empty holdings/industry + all-time dividends must return NO_EVIDENCE
    def fake_empty_year_etf(action, timeout, **kwargs):
        return {"holdings": [], "industries": [], "dividends": [{"日期": "2026-07-06", "累计分红": "0.00"}]}

    monkeypatch.setattr(market_intel, "akshare_request", fake_empty_year_etf)
    empty_prof = market_intel.AKShareEtfProfile().fetch("515880.SH", year=2015)
    assert empty_prof["status"] == "NO_EVIDENCE"
    assert empty_prof["as_of"] is None

    # Independent disclosure vs symbol-news quota: 15 disclosures must NOT truncate trailing eastmoney_news
    def fake_ann_req(action, timeout, **kwargs):
        assert action == "announcements"
        rows = [
            {"kind": "fund_announcement", "row": {"公告标题": f"定期报告{i}", "基金名称": "通信ETF", "公告日期": f"2026-10-{10+i:02d}"}}
            for i in range(15)
        ]
        rows.extend(
            {"kind": "eastmoney_news", "row": {"新闻标题": f"今日快讯{j}", "新闻内容": "通信板块活跃", "发布时间": f"2026-12-16 14:0{j}:00"}}
            for j in range(3)
        )
        return rows

    monkeypatch.setattr(market_intel, "akshare_request", fake_ann_req)
    synced = market_intel.AKShareAnnouncementSync().fetch("515880.SH", "etf", limit=15)
    assert len(synced) == 18
    assert sum(1 for item in synced if item.source_name == "东方财富基金公告") == 15
    assert sum(1 for item in synced if item.title.startswith("今日快讯")) == 3

    # Cache isolation for ETF year + wire descending order + keyword search + honest NO_EVIDENCE
    etf_calls: list[tuple[str, int | None]] = []
    news_calls: list[tuple[int, str | None]] = []

    class YearAwareEtfSource:
        def fetch(self, symbol: str, *, year: int | None = None):
            etf_calls.append((symbol, year))
            period = f"{year or 2026}年3季度股票投资明细"
            iso = f"{year or 2026}-09-30"
            return {
                "status": "OK",
                "symbol": symbol,
                "asset_type": "etf",
                "holdings_period": period,
                "industry_as_of": iso,
                "as_of": iso,
                "source": "etf_profile",
                "computed_by": "deterministic_python",
                "top_holdings": [{"code": "300502", "name": "新易盛", "weight_pct": "14.35"}],
                "industry_allocation": [{"industry": "制造业", "weight_pct": "98.00"}],
                "dividends": [],
                "source_url": "https://fundf10.eastmoney.com/ccmx_515880.html",
            }

    class KeywordAwareNewsSource:
        def fetch(self, limit: int, *, query: str | None = None):
            news_calls.append((limit, query))
            if query is None:
                # Deliberately return ascending (oldest first) to verify descending sort!
                return {
                    "status": "OK",
                    "source": "cailianpress_wire",
                    "as_of": "2026-12-16T15:24:00+08:00",
                    "items": [
                        {"title": "旧电报-生猪", "summary": "生猪行情", "published_at": "2026-12-16T15:24:00+08:00", "source_name": "财联社电报", "source_url": "https://www.cls.cn/telegraph"},
                        {"title": "新电报-连板股", "summary": "大盘连板股分析", "published_at": "2026-12-16T15:52:00+08:00", "source_name": "财联社电报", "source_url": "https://www.cls.cn/telegraph"},
                    ],
                }
            if query == "光模块":
                return {
                    "status": "OK",
                    "source": "eastmoney_news_search",
                    "as_of": "2026-12-16T14:15:00+08:00",
                    "items": [
                        {"title": "光模块产业链订单饱满", "summary": "新易盛、中际旭创等头部厂商景气延续", "published_at": "2026-12-16T14:15:00+08:00", "source_name": "财联社", "source_url": "http://finance.eastmoney.com/a/1.html"},
                    ],
                }
            return {"status": "NO_EVIDENCE", "source": "eastmoney_news_search", "as_of": None, "items": []}

    svc = _make_service(database_url, etf_source=YearAwareEtfSource(), news_source=KeywordAwareNewsSource())
    svc.ready()
    try:
        latest_etf = svc.toolbox.execute("get_financial_metrics", {"symbol": "515880.SH"})
        hist_etf = svc.toolbox.execute("get_financial_metrics", {"symbol": "515880.SH", "year": 2023})
        assert latest_etf.data["as_of"] == "2026-09-30"
        assert hist_etf.data["as_of"] == "2023-09-30"
        assert etf_calls == [("515880.SH", None), ("515880.SH", 2023)]

        # Wire sorted newest-first, as_of == newest timestamp
        wire_res = svc.toolbox.execute("get_market_news", {"limit": 1})
        assert wire_res.data["status"] == "OK"
        assert wire_res.data["items"][0]["title"] == "新电报-连板股"
        assert wire_res.data["as_of"] == "2026-12-16T15:52:00+08:00"

        # Keyword search hits Eastmoney keyword endpoint & caches on 2nd call
        kw_res = svc.toolbox.execute("get_market_news", {"query": "光模块", "limit": 5})
        assert kw_res.data["status"] == "OK"
        assert kw_res.data["source"] == "eastmoney_news_search"
        assert kw_res.data["matched_count"] == 1
        assert "光模块" in kw_res.data["items"][0]["title"]
        calls_before = len(news_calls)
        kw_res_2 = svc.toolbox.execute("get_market_news", {"query": "光模块", "limit": 5})
        assert kw_res_2.data["status"] == "OK"
        assert len(news_calls) == calls_before

        # Unmatched keyword MUST return NO_EVIDENCE, never silently fall back to unrelated wire
        miss_res = svc.toolbox.execute("get_market_news", {"query": "不存在的冷门词XYZ", "limit": 5})
        assert miss_res.data["status"] == "NO_EVIDENCE"
        assert miss_res.data["matched_count"] == 0
        assert miss_res.data["items"] == []
    finally:
        svc.cache_redis.flushdb()
        svc.lock_redis.flushdb()
        svc.close()
