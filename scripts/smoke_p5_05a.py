"""Run with python -m scripts.smoke_p5_05a. Retain a dedicated schema for report inspection."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.app import create_app
from backend.copilot.service import CopilotService


def main():
    schema = "smoke_05a_" + uuid4().hex
    url = os.environ["DATABASE_URL"]
    with psycopg.connect(url) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    os.environ["DATABASE_URL"] = make_conninfo(url, options=f"-c search_path={schema},public")
    db_index = int(os.getenv("COPILOT_SMOKE_REDIS_DB", "14"))
    if not 1 <= db_index <= 15:
        raise ValueError("Dedicated Redis DB required")
    for key in ["REDIS_URL", "REDIS_LOCK_URL"]:
        os.environ[key] = urlsplit(os.environ[key])._replace(path=f"/{db_index}").geturl()
    s = CopilotService.from_environment()
    print(schema, flush=True)
    assert s.cache_redis.ping() and s.lock_redis.ping()
    with TemporaryDirectory(dir="logs") as tmp, TestClient(create_app(Path(tmp), copilot=s)) as c:
        prefix = "/api/copilot/research"

        def post(path, **body):
            res = c.post(prefix + path, json=body)
            res.raise_for_status()
            return res.json()

        start = time.monotonic()
        p = post(
            "/plans",
            symbol="300750.SZ",
            objective="海外业务竞争力",
            questions=["海外业务竞争力", "财务表现", "行情"],
            depth="deep",
        )
        print(json.dumps(p, ensure_ascii=False), flush=True)
        tid = post("/plans/" + p["id"] + "/start", expected_version=1)["task_id"]
        path = "/tasks/" + tid
        token = s.tasks.claim()
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(s.tasks.execute, token)
            while not job.done() and c.get(prefix + path).json()["stage"] == "started":
                time.sleep(0.02)
            post(path + "/supplements", question="海外产能风险")
            job.result()
        task = c.get(prefix + path).json()
        print(
            json.dumps(
                {k: task[k] for k in ("status", "stop_reason", "steps", "used", "report_id")},
                ensure_ascii=False,
            )
        )
        print("seconds", round(time.monotonic() - start, 2))
        assert task["status"] == "succeeded"
        report = c.get(prefix + "/reports/" + task["report_id"]).json()
        print(
            json.dumps(
                {
                    k: report[k]
                    for k in (
                        "delivery_status",
                        "summary",
                        "key_findings",
                        "evidence_refs",
                        "questions",
                        "gaps",
                        "unavailable_sources",
                    )
                },
                ensure_ascii=False,
            )
        )
        assert "海外产能风险" in [q["question"] for q in report["questions"]]


if __name__ == "__main__":
    main()
