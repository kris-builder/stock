
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from threading import Barrier, Event, Lock
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.app import create_app
from backend.copilot.catalog import canonical_symbol
from backend.copilot.market import SHANGHAI, expires_at
from backend.copilot.service import DEFAULT_REDIS_LOCK_URL, DEFAULT_REDIS_URL, CopilotService
from backend.copilot.sources import AKShareBars, BaostockBars, Listing, SourceFailure
from backend.copilot.models import Bar

PREFIX = "/api/copilot"
SYMBOLS = ("600519.SH", "300750.SZ", "510300.SH", "830799.BJ", "002594.SZ", "688981.SH", "159915.SZ", "601963.SH")


class CatalogFixture:
    def listings(self):
        return [
            Listing("002594.SZ", "比亚迪", "stock", "汽车"),
            Listing("159915.SZ", "创业板ETF", "etf"),
            Listing("601963.SH", "重庆银行", "stock"),
            Listing("300317.SZ", "珈伟新能", "stock"),
            Listing("300482.SZ", "万孚生物", "stock"),
            Listing("002245.SZ", "蔚蓝锂芯", "stock"),
        ]


class BarsFixture:
    def __init__(self):
        self.calls = []
        self.failure = None
        self.delay = 0
        self.date_lag = 0
        self.called = Event()
        self.release: Event | None = None
        self.lock = Lock()

    def bars(self, symbol, asset_type, start, end, adjust):
        with self.lock:
            self.calls.append((symbol, asset_type, adjust))
        self.called.set()
        if self.release is not None and not self.release.wait(10):
            raise TimeoutError("Test did not release the upstream request")
        time.sleep(self.delay)
        end -= timedelta(days=self.date_lag)
        if self.failure is not None:
            raise self.failure
        return [
            Bar(day, Decimal("10.123456"), Decimal("12.345678"), Decimal("10.000001"),
                Decimal("11.123456"), 2450100, Decimal("37241520.001122"), Decimal("3.123456"))
            for day in (end - timedelta(days=1), end)
        ]


def redis_test_url(url):
    parsed = urlsplit(url)
    db = int(os.getenv("COPILOT_TEST_REDIS_DB", "14"))
    if not 1 <= db <= 15:
        raise ValueError("Use an isolated Redis test database from 1 to 15")
    options = [(name, value) for name, value in parse_qsl(parsed.query) if name != "db"]
    return parsed._replace(path=f"/{db}", query=urlencode(options)).geturl()


@pytest.fixture
def redis_urls():
    return (
        redis_test_url(os.getenv("REDIS_URL") or DEFAULT_REDIS_URL),
        redis_test_url(os.getenv("REDIS_LOCK_URL") or DEFAULT_REDIS_LOCK_URL),
    )


@pytest.fixture
def stack(tmp_path, redis_urls):
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        pytest.skip("Wave 1 integration needs DATABASE_URL and two Redis instances")
    schema = "copilot_test_" + uuid4().hex
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        test_database = make_conninfo(database_url, options=f"-c search_path={schema},public")
        # The dedicated test Redis DB keeps production and live smoke caches isolated.
        primary, fallback = BarsFixture(), BarsFixture()
        service = CopilotService(test_database, *redis_urls, catalog_source=CatalogFixture(),
                                 bar_sources=(primary, fallback))
        keys = ["lock:sync:catalog", "catalog:refresh_ok", "catalog:refresh_failed"]
        for symbol in SYMBOLS:
            keys.extend([f"quote:snap:{symbol}", f"lock:sync:{symbol}"])
            keys.extend(f"quote:retry:{symbol}:{adjust}" for adjust in ("qfq", "raw"))
        try:
            service.cache_redis.delete(*keys)
            service.lock_redis.delete(*keys)
            with TestClient(create_app(tmp_path, copilot=service)) as client:
                yield client, service, primary, fallback
        finally:
            service.cache_redis.delete(*keys)
            service.lock_redis.delete(*keys)
            service.close()
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_postgres_migration_is_incremental_and_idempotent(stack):
    _, service, _, _ = stack
    with ThreadPoolExecutor(max_workers=3) as pool:
        applied = list(pool.map(lambda _: service.database.migrate(), range(3)))
    assert applied.count([
        "001_copilot_p0_core.sql",
        "002_copilot_p4_financials_rag.sql",
        "003_copilot_p4_rag_window.sql",
        "004_copilot_p4_parent_child.sql",
        "005_copilot_p5_runtime.sql",
        "006_personal_memory.sql",
        "007_goals_and_tasks.sql",
        "007b_memory_amendment_candidates.sql", "008_research_reports.sql", "009_research_sources.sql", "010_proactive_notifications.sql",
    ]) == 1
    assert applied.count([]) == 2
    with service.database.connect() as conn:
        rows = conn.execute("""
            SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod) AS type
            FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema() AND a.attnum > 0
        """).fetchall()
        columns = {(row["relname"], row["attname"]): row["type"] for row in rows}
        assert columns["announcement_chunk", "embedding"] == "vector(1024)"
        assert columns["announcement_chunk", "fts_tsv"] == "tsvector"
        assert columns["market_bar_cache", "close"] == "numeric(20,6)"
        assert columns["market_bar_cache", "trade_date"] == "date"
        assert columns["financial_metric_snapshot", "net_profit"] == "numeric(20,6)"
        assert columns["watchlist_item", "created_at"] == "timestamp with time zone"
        for table in ("watchlist_item", "financial_metric_snapshot", "announcement_chunk", "operation_receipt"):
            assert columns[table, "id"] == "uuid"
        indexes = conn.execute("SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema()").fetchall()
        assert any("USING hnsw (embedding vector_cosine_ops)" in row["indexdef"] for row in indexes)
        assert any("USING gin (fts_tsv)" in row["indexdef"] for row in indexes)


def test_watchlist_search_bars_and_receipts(stack):
    client, service, primary, fallback = stack
    for query, expected in (("60051", "600519.SH"), ("宁德", "300750.SZ"), ("HS300", "510300.SH"),
                            ("830799", "830799.BJ"), ("BYD", "002594.SZ"), ("创业板", "159915.SZ"),
                            ("CQYH", "601963.SH"), ("JWXN", "300317.SZ"),
                            ("WFSW", "300482.SZ"), ("WLLX", "002245.SZ")):
        response = client.get(PREFIX + "/symbols/search", params={"q": query})
        assert response.status_code == 200
        assert response.json()["items"][0]["symbol"] == expected
        assert response.json()["source"] == "catalog_cache"
        assert response.json()["as_of"].endswith("Z")

    for symbol in SYMBOLS[:3]:
        code = symbol.split(".")[0]
        body = {"symbol": code, "group_name": "核心观察"}
        headers = {"Idempotency-Key": f"add-{symbol}"}
        response = client.post(PREFIX + "/watchlist", json=body, headers=headers)
        assert response.status_code == 201
        item = response.json()
        assert item["symbol"] == symbol
        assert item["cache_status"] == "empty"
        assert client.post(PREFIX + "/watchlist", json={**body, "symbol": symbol.lower()},
                           headers=headers).json() == item
        duplicate = client.post(PREFIX + "/watchlist", json=body, headers={"Idempotency-Key": "duplicate"})
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "DUPLICATE_WATCHLIST_ITEM"
        conflict = client.delete(PREFIX + f"/watchlist/{symbol}", headers=headers)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        bars = client.get(PREFIX + f"/market/bars/{code}", params={"days": 1}).json()
        assert bars["source"] == "redis_cache"
        assert bars["asset_type"] == ("etf" if code == "510300" else "stock")
        assert len(bars["bars"]) == 1
        assert bars["bars"][0]["close"] == "11.123"

    listing = client.get(PREFIX + "/watchlist").json()["items"]
    assert {item["symbol"] for item in listing} == set(SYMBOLS[:3])
    assert all(item["cache_status"] == "fresh" and item["is_anomaly"] for item in listing)
    for symbol in SYMBOLS[:3]:
        headers = {"Idempotency-Key": f"delete-{symbol}"}
        for _ in range(2):
            response = client.delete(PREFIX + f"/watchlist/{symbol}", headers=headers)
            assert response.status_code == 200
            assert response.json() == {"deleted": True, "symbol": symbol}
        assert client.delete(PREFIX + f"/watchlist/{symbol}").status_code == 404

    with service.database.connect() as conn:
        receipts = conn.execute("SELECT idempotency_key, response_body FROM operation_receipt").fetchall()
        amount = conn.execute("SELECT amount FROM market_bar_cache LIMIT 1").fetchone()["amount"]
    assert len(receipts) == 6 and all(row["response_body"] for row in receipts)
    assert amount == Decimal("37241520.001122")
    assert primary.calls == [(symbol, "etf" if symbol.startswith("5") else "stock", "qfq") for symbol in SYMBOLS[:3]]
    assert not fallback.calls


def test_five_concurrent_cache_misses_use_one_upstream_call(stack, tmp_path, redis_urls):
    client, service, primary, fallback = stack
    other = CopilotService(service.database.url, *redis_urls,
                           catalog_source=CatalogFixture(), bar_sources=(primary, fallback))
    symbol = "688981.SH"
    path = PREFIX + f"/market/bars/{symbol}"
    primary.delay = 0.4
    barrier = Barrier(5)

    def get(worker_client):
        barrier.wait(timeout=5)
        return worker_client.get(path, params={"days": 2})

    with TestClient(create_app(tmp_path / "other", copilot=other)) as second_client:
        with ThreadPoolExecutor(max_workers=5) as pool:
            responses = list(pool.map(get, [client, second_client, client, second_client, client]))

    assert all(response.status_code == 200 for response in responses)
    payloads = [response.json() for response in responses]
    assert all(item["bars"] == payloads[0]["bars"] for item in payloads)
    assert primary.calls == [(symbol, "stock", "qfq")] and not fallback.calls
    assert 0 < service.cache_redis.ttl(f"quote:snap:{symbol}")
    assert not service.lock_redis.exists(f"lock:sync:{symbol}")
    assert client.get(path, params={"days": 2}).json()["source"] == "redis_cache"
    service.cache_redis.delete(f"quote:snap:{symbol}")
    assert client.get(path, params={"days": 2}).json()["source"] == "postgres_cache"
    assert len(primary.calls) == 1
    assert client.get(path, params={"days": 2, "adjust": "raw"}).json()["adjust"] == "raw"
    assert primary.calls[-1] == (symbol, "stock", "raw")
    assert client.get(path, params={"days": 2}).json()["source"] == "redis_cache"


def test_concurrent_idempotency_claim_is_atomic(stack):
    client, service, _, _ = stack
    barrier = Barrier(4)

    def post(_):
        barrier.wait(timeout=5)
        return client.post(PREFIX + "/watchlist", json={"symbol": "002594"},
                           headers={"Idempotency-Key": "shared-write"})

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(post, range(4)))
    assert all(response.status_code == 201 and response.json() == responses[0].json() for response in responses)
    with service.database.connect() as conn:
        assert conn.execute("SELECT count(*) FROM operation_receipt").fetchone()["count"] == 1
        assert conn.execute("SELECT count(*) FROM watchlist_item").fetchone()["count"] == 1


def test_fallback_rate_limit_and_empty_watchlist(stack):
    client, service, primary, fallback = stack
    primary.failure = SourceFailure("AKShare", "limited", limited=True)
    etf = PREFIX + "/market/bars/510300.SH"
    assert client.get(etf).status_code == 200
    assert fallback.calls == [("510300.SH", "etf", "qfq")]

    fallback.failure = RuntimeError("unavailable")
    item = client.post(PREFIX + "/watchlist", json={"symbol": "300750"}).json()
    assert item["cache_status"] == "empty"
    assert client.get(PREFIX + "/watchlist").json()["items"][0]["cache_status"] == "empty"
    path = PREFIX + "/market/bars/300750.SZ"
    for _ in range(2):
        limited = client.get(path)
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "UPSTREAM_RATE_LIMITED"
    assert primary.calls.count(("300750.SZ", "stock", "qfq")) == 1
    primary.failure = RuntimeError("unavailable")
    unavailable = client.get(PREFIX + "/market/bars/830799.BJ")
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "DATA_SOURCE_UNAVAILABLE"


def test_validation_uses_wave_one_envelope(stack):
    client, _, primary, _ = stack
    assert canonical_symbol(" 920001.bj ") == "920001.BJ"
    invalid = client.get(PREFIX + "/market/bars/600519.SZ")
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "INVALID_SYMBOL"
    invalid_query = client.get(PREFIX + "/market/bars/600519", params={"days": 0, "adjust": "hfq"})
    assert invalid_query.status_code == 400 and invalid_query.json()["error"]["code"] == "INVALID_REQUEST"
    invalid_body = client.post(PREFIX + "/watchlist", json={"symbol": 600519})
    assert invalid_body.status_code == 400 and invalid_body.json()["error"]["code"] == "INVALID_SYMBOL"
    invalid_key = client.post(PREFIX + "/watchlist", json={"symbol": "600519"},
                              headers={"Idempotency-Key": " "})
    assert invalid_key.status_code == 400
    corrupted = client.post(PREFIX + "/watchlist", json={"symbol": "600519", "name": "a" + chr(0)})
    assert corrupted.status_code == 400 and corrupted.json()["error"]["code"] == "INVALID_REQUEST"
    assert not primary.calls


def test_older_upstream_bars_cannot_replace_cached_trade_date(stack):
    client, service, primary, fallback = stack
    symbol = "688981.SH"
    path = PREFIX + f"/market/bars/{symbol}"
    initial = client.get(path).json()
    with service.database.connect() as conn:
        conn.execute("UPDATE market_bar_sync SET expires_at = now() - interval '1 second'")
    service.cache_redis.delete(f"quote:snap:{symbol}")
    primary.date_lag = fallback.date_lag = 1

    response = client.get(path)
    assert response.status_code == 200
    assert response.json()["as_of"] == initial["as_of"]
    assert response.json()["bars"] == initial["bars"]
    assert not service.cache_redis.exists(f"quote:snap:{symbol}")
    assert len(primary.calls) == 2 and len(fallback.calls) == 1


def test_post_close_cache_retries_while_todays_bar_is_missing():
    now = datetime(2026, 12, 11, 15, 1, tzinfo=SHANGHAI)
    assert expires_at(now, now.date() - timedelta(days=1)) == now + timedelta(minutes=5)
    assert expires_at(now, now.date()) == datetime(2026, 12, 14, 9, 30, tzinfo=SHANGHAI)


def test_lost_redis_lock_does_not_repeat_upstream_call(stack):
    client, service, primary, fallback = stack
    symbol = "688981.SH"
    path = PREFIX + f"/market/bars/{symbol}"
    primary.delay = 0.7
    with ThreadPoolExecutor(max_workers=2) as pool:
        original = pool.submit(client.get, path)
        assert primary.called.wait(5)
        assert service.lock_redis.delete(f"lock:sync:{symbol}")
        duplicate = pool.submit(client.get, path)
        assert original.result(10).status_code == 200
        assert duplicate.result(10).status_code == 200
    assert len(primary.calls) == 1 and not fallback.calls


def test_quote_cache_and_sync_lock_use_different_redis_instances(stack):
    client, service, primary, _ = stack
    cache, locks = service.cache_redis, service.lock_redis
    assert cache.info("server")["run_id"] != locks.info("server")["run_id"]
    assert cache.config_get("maxmemory", "maxmemory-policy") == {
        "maxmemory": str(256 * 1024**2), "maxmemory-policy": "allkeys-lru",
    }
    assert locks.config_get("maxmemory", "maxmemory-policy") == {
        "maxmemory": str(64 * 1024**2), "maxmemory-policy": "noeviction",
    }

    symbol = "600519.SH"
    lock_key = f"lock:sync:{symbol}"
    quote_key = f"quote:snap:{symbol}"
    path = PREFIX + "/watchlist"
    primary.release = Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, path, json={"symbol": symbol})
        try:
            assert primary.called.wait(5)
            assert locks.exists(lock_key)
            assert not cache.exists(lock_key)
            assert client.get(path).json()["items"][0]["cache_status"] == "syncing"
        finally:
            primary.release.set()
        assert pending.result(10).status_code == 201

    assert cache.exists(quote_key)
    assert not locks.exists(quote_key, lock_key)
    with cache.lock(lock_key, timeout=10):
        assert client.get(path).json()["items"][0]["cache_status"] == "fresh"

    assert client.get(PREFIX + "/symbols/search", params={"q": "600519"}).status_code == 200
    assert cache.exists("catalog:refresh_ok")
    assert not locks.exists("catalog:refresh_ok")


def test_default_bar_source_order_and_redis_endpoints(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://127.0.0.1/copilot")
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("REDIS_LOCK_URL", raising=False)
    service = CopilotService.from_environment()
    try:
        assert tuple(map(type, service.market.sources)) == (BaostockBars, AKShareBars)
        assert service.cache_redis.connection_pool.connection_kwargs["port"] == 6379
        assert service.lock_redis.connection_pool.connection_kwargs["port"] == 6380
    finally:
        service.close()
