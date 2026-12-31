"""Isolated real provider acceptance. Simulated disclosures never enter the live schema."""

import json
import os
from datetime import datetime, timedelta
from math import ceil
from pathlib import Path
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.copilot.llm_provider import PROFILES
from backend.copilot.agent import _DeepSeekChatClient
from backend.copilot.disclosures import store
from backend.copilot.market import SHANGHAI
from backend.copilot.market_intel import AKShareAnnouncementSync
from backend.copilot.pdf_worker import ROW, cash_cells
from backend.copilot.research_budget import ResearchAutonomyPolicy
from backend.copilot.service import CopilotService

SYMBOL = "300750.SZ"
OWNER = "default"


class Meter(_DeepSeekChatClient):
    calls = 0

    def chat_stream(self, *args, **kwargs):
        self.calls += 1
        yield from super().chat_stream(*args, **kwargs)


def metrics(name, usage, calls):
    profile = PROFILES["deepseek"]
    cost = (
        sum(
            u["prompt_tokens"] * float(profile.input_usd_per_million)
            + u["completion_tokens"] * float(profile.output_usd_per_million)
            for u in usage
        )
        / 1e6
    )
    print(
        name,
        "calls",
        calls,
        "estimated_usd",
        cost,
        "cache_miss",
        sum(u["prompt_cache_miss_tokens"] for u in usage),
    )


def acceptance(s, conv):
    # Charge a single explicit consolidation instead of racing the automatic post-turn job.
    s._dreaming_enabled = False
    s.cache_redis.delete(s.market.cache_key(SYMBOL))
    samples = []

    def chat(question):
        card = {}
        text = ""
        start = monotonic()
        first = None
        for frame in s.agent.stream_chat(question, conversation_id=conv):
            event, raw = frame.strip().split("\ndata: ", 1)
            data = json.loads(raw)
            if event == "event: token" and data["delta"]:
                first = first or monotonic() - start
                text += data["delta"]
            if event == "event: card":
                card = data
            if event == "event: tool_end":
                print("tool", data["tool_name"], data["status"])
        if first:
            samples.append(first)
        print("visible", first, text[:180], card.get("research", {}).get("status"))
        return card.get("research", {}), text

    def finish(tid):
        t = s.tasks.claim()
        assert str(t["id"]) == str(tid)
        s.research.execute(t)
        detail = s.research.read(OWNER, "tasks", tid)
        print(
            "research",
            detail["as_of"],
            detail["status"],
            detail["used"],
            detail["stop_reason"],
        )
        assert detail["report_id"]
        while s.tasks.deliver():
            pass
        return detail["report_id"]

    p = s.research.write(
        OWNER, "create", None, {"symbol": SYMBOL, "questions": ["近期行情"]}, None
    )
    origin = finish(
        s.research.write(OWNER, "start", str(p["id"]), {"expected_version": 1}, "ui")[
            "task_id"
        ]
    )
    with s.database.connect() as c:
        print(
            "real bars",
            c.execute(
                "select max(trade_date),count(*) from market_bar_cache where symbol=%s",
                (SYMBOL,),
            ).fetchone(),
        )
    result, _ = chat(
        "请调研宁德时代（300750.SZ）海外竞争优势能持续吗？结合近期行情和重大披露核验。"
    )
    rid = finish(result["task_id"])
    os.environ["COPILOT_EPOCH_MAX_TOKENS"] = "1"
    result, _ = chat("刚才那份研究报告的核心发现章节有何已核实事实？请引用该章节。")
    with s.database.connect() as c:
        count = c.execute(
            "select count(*) n from chat_entry where conversation_id=%s and entry_type='handoff'",
            (conv,),
        ).fetchone()["n"]
    ok = count > 0 and result.get("report_id") == str(rid)
    print("handoff", count, "continuity", int(ok), "/1")
    assert ok
    os.environ.pop("COPILOT_EPOCH_MAX_TOKENS")
    memory = []
    original = s._dreaming_client.chat

    def metered(*args):
        answer = original(*args)
        memory.append(answer["usage"])
        return answer

    with patch.object(s._dreaming_client, "chat", metered):
        print("dreaming", s.memory_store.dreaming(conv, force=True)["status"])
    assert memory
    metrics("memory", memory, len(memory))
    print("watch: real directory refresh before controlled event")
    g = s.proactive.watch(
        OWNER,
        str(origin),
        {
            "authorized": True,
            "event_types": ["announcement"],
            "questions": ["本次公告披露"],
            "hypotheses": [
                {
                    "hypothesis": "达到观察线",
                    "metric": "operating_cashflow",
                    "unit": "千元",
                    "support_gte": 90,
                },
                {
                    "hypothesis": "高位延续",
                    "metric": "operating_cashflow",
                    "unit": "千元",
                    "counter_lte": 120,
                },
                {"hypothesis": "后续仍可持续"},
            ],
        },
        "watch",
    )
    started = monotonic()
    s.proactive.refresh()
    with s.database.connect() as c:
        print(
            "real directory",
            c.execute(
                "select count(*) n,max(published_at) latest from announcement_directory where symbol=%s",
                (SYMBOL,),
            ).fetchone(),
            "seconds",
            monotonic() - started,
        )
        assert c.execute(
            "select last_sync_at, sync_error from copilot_goal where id=%s", (g["id"],)
        ).fetchone()["last_sync_at"]
    s.proactive.scan()
    assert not s.tasks.claim()
    print("controlled event: synthetic table, timestamps and quiet release")
    with s.database.connect() as c:
        d = c.execute(
            """insert into announcement_directory(symbol,title,source_name,detail_url,published_at,published_precision,external_id)
          values(%s,'模拟现金流披露','受控样本','https://example.org/sim',clock_timestamp(),'timestamp','sim') returning *""",
            (SYMBOL,),
        ).fetchone()
    cell = cash_cells(
        [["项目", "2025年度", "2024年度"], [ROW, "100", "95"]],
        "合并现金流量表 单位：千元",
        2025,
    )
    cell.update(page_number=1, paragraph_index=1)
    store(
        s.database,
        d,
        d["detail_url"],
        d["detail_url"],
        b"simulated disclosure",
        [{"text": ROW, "tables": [], "cell": cell}],
    )
    night = datetime.now(SHANGHAI).replace(hour=23, minute=10, second=0, microsecond=0)
    start = monotonic()
    s.proactive.scan(night)
    with s.database.connect() as c:
        tid = c.execute(
            "select task_id from proactive_event_log where goal_id=%s", (g["id"],)
        ).fetchone()["task_id"]
    with patch("backend.copilot.notifications.now", return_value=night):
        child = finish(tid)
    with s.database.connect() as c:
        n = c.execute("select * from proactive_notification").fetchone()
        assert n["status"] == "deferred"
        print("states", [x["status"] for x in n["payload_json"]["hypothesis_updates"]])
        assert {x["status"] for x in n["payload_json"]["hypothesis_updates"]} == {
            "supported",
            "weakened",
            "uncertain",
        }
    s.proactive.release_deferred(now=night + timedelta(hours=8, minutes=50))
    with s.database.connect() as c:
        delivered = c.execute("""select delivered_at-first_observed_at delta from proactive_notification n join proactive_event_log e
          on n.event_log_id=e.id where n.status='delivered'""").fetchone()
        print(
            "simulated observed-to-delivered",
            delivered["delta"],
            "wall_seconds",
            monotonic() - start,
        )
    result, _ = chat(
        f"请回读报告 {child} 的 hypothesis_updates 章节，为什么被削弱？仅核对这份模拟报告，不要重启研究。"
    )
    print("section", result.get("section"))
    with s.database.connect() as c:
        usage = [
            r["usage_json"]
            for r in c.execute(
                """select usage_json from chat_entry where entry_type='assistant_final'
          and conversation_id=%s and payload_json->>'kind' is distinct from 'research_callback'""",
                (conv,),
            )
        ]
        metrics("chat", usage, s.agent.chat_llm.calls)
        print(
            "research ledger",
            c.execute(
                "select sum(model_calls),sum(cost_usd) cost from research_budget_ledger where status!='released'"
            ).fetchone(),
        )
        assert c.execute("select count(*) n from research_run").fetchone()["n"] == 3
    print("TTFT P95", sorted(samples)[ceil(0.95 * len(samples)) - 1], "N", len(samples))
    assert result.get("section") == "hypothesis_updates"


def main():
    load_dotenv(Path(__file__).resolve().parents[2] / "stock" / ".env.local")
    os.environ["COPILOT_SYMBOL_NEWS_SYNC_LIMIT"] = "0"
    os.environ["COPILOT_DREAMING_MIN_NEW_TURNS"] = "20"
    db = int(os.environ["COPILOT_SMOKE_REDIS_DB"])
    assert db == 13
    schema = "smoke06_" + uuid4().hex
    url = os.environ["DATABASE_URL"]
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
        try:
            s = CopilotService(
                make_conninfo(url, options=f"-c search_path={schema},public"),
                f"redis://127.0.0.1:6379/{db}",
                f"redis://127.0.0.1:6380/{db}",
                chat_llm=Meter(),
                announcement_source=AKShareAnnouncementSync(),
            )
            try:
                s.ready()
                assert s.cache_redis.ping() and s.lock_redis.ping()
                s.research.default_policy = ResearchAutonomyPolicy(enabled=True)
                acceptance(s, schema)
            finally:
                s.close()
        finally:
            admin.execute(
                sql.SQL("drop schema {} cascade").format(sql.Identifier(schema))
            )


if __name__ == "__main__":
    main()
