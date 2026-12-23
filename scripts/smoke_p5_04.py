"""Run from repo root with python -m scripts.smoke_p5_04. Isolated schema, Redis DB 14."""

import os
import subprocess
import sys
import time
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.copilot.service import CopilotService

url = os.environ["DATABASE_URL"]


def service(schema):
    return CopilotService(
        make_conninfo(url, options=f"-c search_path={schema},public"),
        "redis://127.0.0.1:6379/14",
        "redis://127.0.0.1:6380/14",
    )


def verify(schema, task_id):
    app = service(schema)
    try:
        app.ready()
        row = app.tasks.read("default", task_id)
        data = app.tasks.read("default", task_id, "artifact")
        assert row["status"] == "succeeded" and data["trade_date"] == row["payload_json"]["trade_date"]
        print(
            "new_process",
            os.getpid(),
            task_id,
            row["status"],
            data["trade_date"],
            data["watchlist_count"],
            len(data["items"]),
        )
    finally:
        app.close()


def smoke():
    schema = "smoke04_" + uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        app = service(schema)
        try:
            app.ready()
            with app.database.connect() as c:
                c.execute("INSERT INTO watchlist_item SELECT * FROM public.watchlist_item")
                for table in ("market_bar_sync", "market_bar_cache"):
                    c.execute(
                        sql.SQL(
                            "INSERT INTO {} SELECT * FROM public.{} WHERE symbol IN (SELECT symbol FROM watchlist_item)"
                        ).format(sql.Identifier(table), sql.Identifier(table))
                    )
                bars = c.execute("SELECT count(*) n,max(trade_date) AS day FROM market_bar_cache").fetchone()
                assert bars["n"]
            key = "brief:eod:v2:" + bars["day"].isoformat()
            assert not app.cache_redis.exists(key), "Use an empty test cache"
            started = time.perf_counter()
            t = app.tasks.dispatch("default", "eod_brief", {"trade_date": None})
            app.start_workers()
            while time.perf_counter() - started < 30:
                row = app.tasks.read("default", t["id"])
                if row["status"] == "succeeded":
                    break
                time.sleep(0.02)
            assert row["status"] == "succeeded", row
            elapsed = time.perf_counter() - started
            data = app.tasks.read("default", t["id"], "artifact")
            assert data["trade_date"] == bars["day"].isoformat() and data["watchlist_count"] > 0
            print(
                "pid",
                os.getpid(),
                "bars",
                bars,
                "watchlist",
                data["watchlist_count"],
                "anomalies",
                len(data["items"]),
                "elapsed_ms",
                round(elapsed * 1000, 1),
                flush=True,
            )
            app.cache_redis.delete(key)
            app.close()
            subprocess.run([sys.executable, "-m", "scripts.smoke_p5_04", schema, str(t["id"])], check=True)
        finally:
            app.close()
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        verify(*sys.argv[1:])
    else:
        smoke()
