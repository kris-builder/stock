from __future__ import annotations

import asyncio
import json
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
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
    StreamingComplianceGuardrail,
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
                    "tool_calls": [
                        {"id": "call_blocked_99", "name": "get_market_snapshot", "arguments": {"symbol": "600519.SH"}},
                    ],
                }
            if self.calls == 2:
                tool_msgs = [m for m in messages if m.get("role") == "tool" and m.get("tool_call_id") == "call_blocked_99"]
                assert len(tool_msgs) == 1
                assert json.loads(tool_msgs[0]["content"])["status"] == "blocked"
                return {
                    "content": "",
                    "tool_calls": [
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


def test_streaming_compliance_guardrail_blocks_split_red_lines_without_leak(tmp_path, database_url, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("RESEARCH_DEEPSEEK_API_KEY", raising=False)

    # Direct unit test of StreamingComplianceGuardrail across split boundaries
    guard = StreamingComplianceGuardrail(tail_size=24)
    chunks = ["根据公开数据，贵州茅台基本面稳健，预计明", "天必涨并且目标", "价 2000 元，建议满", "仓抄底。"]
    emitted = []
    triggered = False
    for ch in chunks:
        safe, hit = guard.feed(ch)
        if safe:
            emitted.append(safe)
        if hit:
            triggered = True
            break
    if not triggered:
        rem, hit = guard.flush()
        if rem:
            emitted.append(rem)
        triggered = hit
    assert triggered is True
    joined_emitted = "".join(emitted)
    for forbidden in ("必涨", "目标价", "满仓", "抄底"):
        assert forbidden not in joined_emitted

    # End-to-end SSE test with stub LLM emitting split forbidden chunks
    class ViolatingStubLLM:
        def chat(self, messages, tools):
            return {
                "content": "".join(chunks),
                "chunks": chunks,
                "tool_calls": [],
            }

    service = _make_service(database_url, chat_llm=ViolatingStubLLM())
    try:
        with TestClient(create_app(tmp_path, copilot=service)) as client:
            resp = client.post(
                PREFIX + "/chat/stream",
                json={"message": "分析一下贵州茅台", "symbol": "600519.SH"},
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            tokens = "".join(data["delta"] for ev, data in events if ev == "token")
            for forbidden in ("必涨", "目标价", "满仓", "抄底"):
                assert forbidden not in tokens

            replaces = [data for ev, data in events if ev == "replace"]
            assert len(replaces) == 1
            assert replaces[0]["reason"] == "compliance_guardrail"
            for forbidden in ("必涨", "目标价", "满仓", "抄底"):
                assert forbidden not in replaces[0]["content"]

            cards = [data for ev, data in events if ev == "card"]
            assert len(cards) == 1
            assert cards[0]["disclaimer"] == DISCLAIMER

            dones = [data for ev, data in events if ev == "done"]
            assert len(dones) == 1
            assert dones[0]["compliance_triggered"] is True
    finally:
        service.cache_redis.flushdb()
        service.lock_redis.flushdb()
        service.close()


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
    assert service.cache_redis.get("brief:eod:2026-12-12") is not None
    del_resp = client.delete(PREFIX + "/watchlist/510300.SH")
    assert del_resp.status_code == 200
    assert service.cache_redis.get("brief:eod:2026-12-12") is None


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
