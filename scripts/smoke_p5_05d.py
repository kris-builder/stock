"""Run real main-agent SSE and 05A worker in an isolated schema. No listening ports."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from uuid import uuid4

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.copilot.llm_provider import PROFILES
from backend.copilot.agent import _DeepSeekChatClient
from backend.copilot.market_intel import AKShareAnnouncementSync
from backend.copilot.research_budget import ResearchAutonomyPolicy
from backend.copilot.service import CopilotService


class Metered(_DeepSeekChatClient):
    calls = 0

    def chat_stream(self, *args, **kwargs):
        self.calls += 1
        yield from super().chat_stream(*args, **kwargs)


def chat(s, question, conv):
    start = monotonic()
    first = None
    text = ""
    tools = []
    card = {}
    calls = s.agent.chat_llm.calls
    for frame in s.agent.stream_chat(question, conversation_id=conv):
        event, raw = frame.strip().split("\ndata: ", 1)
        data = json.loads(raw)
        if event == "event: token":
            first = first or monotonic() - start
            text += data["delta"]
        if event == "event: tool_start":
            print("tool", data["tool_name"], data["args"])
        if event == "event: tool_end":
            tools.append([data["tool_name"], data["status"]])
        if event == "event: card":
            card = data
            print("latency_seconds", first, monotonic() - start)
    print(question, tools, text[:600], card.get("research"))
    with s.database.connect() as c:
        usage = c.execute(
            """select usage_json from chat_entry where conversation_id=%s and entry_type='assistant_final'
         and payload_json->>'kind' is distinct from 'research_callback' order by seq desc limit 1""",
            (conv,),
        ).fetchone()["usage_json"]
        rates = PROFILES["deepseek"]
        cost = (
            usage["prompt_tokens"] * float(rates.input_usd_per_million)
            + usage["completion_tokens"] * float(rates.output_usd_per_million)
        ) / 1e6
        print("chat", s.agent.chat_llm.calls - calls, usage, "estimated_usd", cost)
    if tools and any(t[1] == "error" for t in tools):
        with s.database.connect() as c:
            print(
                c.execute(
                    "select left(content,160) from chat_entry where entry_type='tool_result' and payload_json->>'status'='error'"
                ).fetchall()
            )
    return card, text


def inspect_task(s, tid):
    task = s.research.read("default", "tasks", tid)
    print(
        "task",
        tid,
        task["status"],
        task["as_of"],
        task["report_id"],
        task["stop_reason"],
        task["used"],
        task["remaining_questions"],
    )
    if task["report_id"]:
        report = s.research.read("default", "reports", task["report_id"])
        print(
            "report",
            report["delivery_status"],
            report["summary"][:500],
            report["gaps"],
            len(report["evidence_refs"]),
        )
    return task["report_id"]


def exercise(s, conv):
    card, _ = chat(
        s,
        "宁德时代（300750.SZ）海外竞争优势能持续吗？请调研，结合近期行情和重大披露核验。",
        conv,
    )
    tid = card["research"]["task_id"]
    started = monotonic()
    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(s.research.execute, s.tasks.claim())
        chat(s, "300750.SZ 最近交易日收盘价是多少？只查行情。", conv)
        assert len(s.research.list("default", "tasks", 10, 1)["items"]) == 1
        worker.result()
    print("elapsed", monotonic() - started)
    rid = inspect_task(s, tid)
    assert s.tasks.deliver()
    assert not s.tasks.deliver()
    if rid:
        card, _ = chat(
            s, "刚才那份报告的核心发现章节有什么已核实事实？请引用该章节。", conv
        )
        assert (
            card["research"]["report_id"] == str(rid)
            and card["research"]["section"] == "key_findings"
        )
    with s.database.connect() as c:
        for table in ("memory_document", "copilot_goal"):
            assert c.execute("select count(*) n from " + table).fetchone()["n"] == 0
        assert (
            c.execute(
                "select count(*) n from chat_entry where payload_json->>'kind'='research_callback'"
            ).fetchone()["n"]
            == 1
        )
        print(
            "chat bytes",
            c.execute(
                "select entry_type,max(octet_length(content)) n from chat_entry group by entry_type"
            ).fetchall(),
        )
        assert not c.execute("""select 1 from chat_entry e join research_report r
            on strpos(e.content,r.content::text)>0 or strpos(e.payload_json::text,r.content::text)>0""").fetchone()
        assert not c.execute("""select 1 from chat_entry where entry_type='tool_result' and payload_json->>'tool_name'='read_research_report'
            and (octet_length(content)>16000 or content::jsonb ? 'facts' or content::jsonb ? 'interpretations')""").fetchone()
        print(
            "bars",
            c.execute(
                "select max(trade_date),count(*) from market_bar_cache"
            ).fetchone(),
        )
    return rid


def cashflow(s, conv):
    p = s.research.write(
        "default",
        "create",
        None,
        {
            "symbol": "300750.SZ",
            "questions": ["2024年报里经营现金流在哪一页，原表是多少"],
            "as_of": "2025-04-16T15:00:00+08:00",
        },
        None,
    )
    tid = s.research.write(
        "default", "start", str(p["id"]), {"expected_version": 1}, "cashflow"
    )["task_id"]
    s.research.execute(s.tasks.claim())
    rid = inspect_task(s, tid)
    assert rid
    card, text = chat(
        s,
        f"请读报告 {rid} 的核心发现章节，2024年报经营现金流原表在哪一页、金额多少？",
        conv,
    )
    assert (
        "96,990,345" in text
        and "92,826,124" in text
        and "页" in text
        and card["citations"]
    )


def main():
    load_dotenv(Path(__file__).resolve().parents[2] / "stock" / ".env.local")
    db = int(os.getenv("COPILOT_SMOKE_REDIS_DB", "13"))
    assert db == 13
    os.environ["COPILOT_SYMBOL_NEWS_SYNC_LIMIT"] = "0"
    # Isolate chat and research costs from unrelated asynchronous personal-memory synthesis.
    os.environ["COPILOT_DREAMING_MIN_NEW_TURNS"] = "10"
    schema = "smoke05d_" + uuid4().hex
    url = os.environ["DATABASE_URL"]
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
        try:
            s = CopilotService(
                make_conninfo(url, options=f"-c search_path={schema},public"),
                f"redis://127.0.0.1:6379/{db}",
                f"redis://127.0.0.1:6380/{db}",
                chat_llm=Metered(),
                announcement_source=AKShareAnnouncementSync(),
            )
            s.ready()
            assert s.cache_redis.ping() and s.lock_redis.ping()
            s.research.default_policy = ResearchAutonomyPolicy(enabled=True)
            try:
                rid = exercise(s, schema)
            finally:
                cashflow(s, schema + "cash")
            assert rid
        finally:
            s.close()
            admin.execute(
                sql.SQL("drop schema {} cascade").format(sql.Identifier(schema))
            )


if __name__ == "__main__":
    main()
