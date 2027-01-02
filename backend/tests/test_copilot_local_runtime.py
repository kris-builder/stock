from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import monotonic

import pytest

from backend.copilot import local_runtime
from backend.copilot.local_runtime import (
    LocalCache,
    LocalLockManager,
    LocalLockNotOwnedError,
)


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(local_runtime, "monotonic", lambda: now[0])

    def advance(seconds):
        now[0] += seconds

    return advance


def test_cache_expiry_snapshot_and_delete(clock):
    cache = LocalCache()
    cache.set("brief:1", "old", ex=2)
    cache.set("brief:2", "live", ex=3)
    cache.set("quote", "stable", ex=1)
    cache.set("quote", "new")
    clock(2)
    assert cache.get("brief:1") is None
    assert not cache.expire("brief:1", 5)
    assert cache.exists("brief:1", "brief:2", "quote") == 2
    snapshot = cache.scan_iter(match="brief:*")
    cache.set("brief:3", "later")
    assert list(snapshot) == ["brief:2"]
    assert cache.delete("brief:1", "brief:2", "brief:2") == 1
    assert cache.get("quote") == "new"
    cache.flushdb()
    assert not list(cache.scan_iter())


def test_hash_pipeline_keeps_longest_expiry(clock):
    cache = LocalCache()
    with cache.pipeline(transaction=False) as pipe:
        pipe.hset("bars", "raw", "one")
        pipe.expire("bars", 10, nx=True)
        assert cache.hget("bars", "raw") is None
        assert pipe.execute() == [1, True]
        pipe.hset("bars", "qfq", "two")
        pipe.expire("bars", 1, nx=True)
        pipe.expire("bars", 1, gt=True)
        assert pipe.execute() == [1, False, False]
    assert cache.ttl("bars") == 10
    assert cache.expire("bars", 12, gt=True)
    clock(10)
    assert cache.hget("bars", "raw") == "one"
    assert cache.hget("bars", "qfq") == "two"
    clock(2)
    assert cache.hget("bars", "qfq") is None
    cache.hset("bars", "raw", "new")
    assert cache.hget("bars", "qfq") is None


def test_concurrent_hash_writes_preserve_fields_and_longest_ttl(clock):
    cache = LocalCache()
    start = Barrier(8)

    def write(field):
        start.wait(timeout=3)
        with cache.pipeline() as pipe:
            pipe.hset("bars", field, f"bar-{field}")
            pipe.expire("bars", int(field), nx=True)
            pipe.expire("bars", int(field), gt=True)
            pipe.execute()

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(write, "12345678"))
    assert cache.ttl("bars") == 8
    assert all(cache.hget("bars", field) == f"bar-{field}" for field in "12345678")


def test_waiter_wakes_on_release_and_cannot_release_another_threads_lock(monkeypatch):
    locks = LocalLockManager()
    lock = locks.lock("sync", blocking_timeout=3)
    waiting = Event()
    wait = locks._condition.wait

    def signal_wait(timeout):
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(locks._condition, "wait", signal_wait)

    def contender():
        with pytest.raises(LocalLockNotOwnedError):
            lock.release()
        with lock:
            assert locks.exists("sync")

    with ThreadPoolExecutor(1) as pool:
        with lock:
            future = pool.submit(contender)
            assert waiting.wait(1)
            assert not future.done()
        future.result(timeout=1)
    assert not locks.exists("sync")


def test_blocking_timeout_and_nonblocking():
    locks = LocalLockManager()
    with locks.lock("sync"):
        contender = locks.lock("sync", blocking=False)
        assert not contender.acquire()
        with pytest.raises(TimeoutError), contender:
            pytest.fail("busy lock was entered")
        start = monotonic()
        assert not contender.acquire(blocking=True, blocking_timeout=0.02)
        assert monotonic() - start >= 0.019


def test_waiter_takes_over_expired_lease_without_notification():
    locks = LocalLockManager()
    old = locks.lock("sync", timeout=0.03)
    assert old.acquire()
    with locks.lock("sync", blocking_timeout=1):
        with pytest.raises(LocalLockNotOwnedError):
            old.release()
        with locks.pipeline(transaction=False) as pipe:
            pipe.exists("sync")
            pipe.exists("other")
            assert pipe.execute() == [1, 0]
        assert not locks.set("sync", "replacement", nx=True)


def test_expired_owner_cannot_release_or_renew(clock):
    locks = LocalLockManager()
    old = locks.lock("sync", timeout=2)
    assert old.acquire()
    clock(2)
    with pytest.raises(LocalLockNotOwnedError):
        old.release()
    assert locks.set("chat", "old", nx=True, ex=2)
    assert not locks.renew("chat", "wrong", 9)
    assert not locks.release_token("chat", "wrong")
    clock(2)
    assert not locks.renew("chat", "old", 1)
    assert not locks.release_token("chat", "old")
    assert locks.set("chat", "new", nx=True, ex=2)
    assert not locks.renew("chat", "old", 1)
    assert not locks.release_token("chat", "old")
    assert locks.renew("chat", "new", 5)
    clock(3)
    assert locks.exists("chat")
    assert locks.release_token("chat", "new")
    assert not locks.exists("chat")


def test_set_nx_has_one_winner():
    locks = LocalLockManager()
    start = Barrier(8)

    def claim(token):
        start.wait(timeout=3)
        return locks.set("chat", token, nx=True, ex=10)

    tokens = list("abcdefgh")
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(claim, tokens))
    assert sum(results) == 1
    assert locks.release_token("chat", tokens[results.index(True)])


def test_services_share_runtime_across_close():
    from backend.copilot.service import CopilotService

    url = "postgresql://127.0.0.1/copilot"
    cache, locks = LocalCache(), LocalLockManager()
    first = CopilotService(url, cache=cache, locks=locks)
    try:
        first.market.cache.hset("quote", "raw", "snapshot")
        assert first.runs.locks.set("lock:chat:main", "worker:current", nx=True, ex=30)
    finally:
        first.close()
    second = CopilotService(url, cache=cache, locks=locks)
    try:
        assert second.market.cache.hget("quote", "raw") == "snapshot"
        assert not second.locks.release_token("lock:chat:main", "worker:stale")
        assert second.locks.exists("lock:chat:main")
        assert second.locks.release_token("lock:chat:main", "worker:current")
        assert not locks.exists("lock:chat:main")
    finally:
        second.close()
