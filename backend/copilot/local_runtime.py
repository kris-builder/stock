"""Process-local hot data and leases. Services can explicitly share either store."""

from fnmatch import fnmatchcase
from functools import partial
from math import inf
from threading import Condition, RLock, local
from time import monotonic

_SWEEP_INTERVAL = 60


class LocalLockNotOwnedError(RuntimeError):
    pass


class LocalLockTimeoutError(TimeoutError):
    pass


class _Pipeline:
    """Queue a batch and run it under the store's reentrant lock."""

    def __init__(self, store):
        self._store = store
        self._commands = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._commands.clear()

    def __getattr__(self, name):
        if name not in {"get", "set", "hget", "hset", "expire", "exists", "delete"}:
            raise AttributeError(name)
        method = getattr(self._store, name)

        def enqueue(*args, **kwargs):
            self._commands.append(partial(method, *args, **kwargs))
            return self

        return enqueue

    def execute(self):
        with self._store._guard:
            commands, self._commands = self._commands, []
            return [command() for command in commands]


class _Store:
    def __init__(self):
        self._guard = RLock()
        self._entries = {}
        self._next_sweep = monotonic() + _SWEEP_INTERVAL

    # Internal helpers run only while holding _guard.
    def _live(self, key, now):
        entry = self._entries.get(key)
        if entry is not None and entry[1] <= now:
            del self._entries[key]
            return None
        return entry

    def _put(self, key, value, ex, now):
        # Also reclaim expired keys that are never read again, without a worker.
        if now >= self._next_sweep:
            for name in list(self._entries):
                self._live(name, now)
            self._next_sweep = now + _SWEEP_INTERVAL
        self._entries[key] = (value, inf if ex is None else now + ex)

    def exists(self, *keys):
        with self._guard:
            now = monotonic()
            return sum(self._live(key, now) is not None for key in keys)

    def pipeline(self, transaction=False):
        return _Pipeline(self)

    def close(self):
        """No external resources. Other services may still use this store."""


class LocalCache(_Store):
    def get(self, key):
        with self._guard:
            entry = self._live(key, monotonic())
            if entry is None:
                return None
            if isinstance(entry[0], dict):
                raise TypeError("Use hget for hash entries")
            return entry[0]

    def set(self, key, value, ex=None):
        with self._guard:
            self._put(key, value, ex, monotonic())
            return True

    def delete(self, *keys):
        with self._guard:
            now = monotonic()
            removed = 0
            for key in keys:
                if self._live(key, now) is not None:
                    del self._entries[key]
                    removed += 1
            return removed

    def expire(self, key, seconds, *, nx=False, gt=False):
        with self._guard:
            now = monotonic()
            entry = self._live(key, now)
            if entry is None:
                return False
            value, deadline = entry
            if (nx and deadline != inf) or (gt and now + seconds <= deadline):
                return False
            self._put(key, value, seconds, now)
            return True

    def ttl(self, key):
        with self._guard:
            now = monotonic()
            entry = self._live(key, now)
            if entry is None:
                return -2
            return -1 if entry[1] == inf else entry[1] - now

    def hget(self, name, key):
        with self._guard:
            entry = self._live(name, monotonic())
            return None if entry is None else entry[0].get(key)

    def hset(self, name, key, value):
        with self._guard:
            now = monotonic()
            entry = self._live(name, now)
            if entry is None:
                self._put(name, {key: value}, None, now)
                return 1
            fields = entry[0]
            added = key not in fields
            fields[key] = value
            return int(added)

    def scan_iter(self, match="*"):
        with self._guard:
            now = monotonic()
            keys = [
                key
                for key, (_, deadline) in self._entries.items()
                if deadline > now and fnmatchcase(key, match)
            ]
            return iter(keys)

    def flushdb(self):
        with self._guard:
            self._entries.clear()


class LocalLockManager(_Store):
    def __init__(self):
        super().__init__()
        self._condition = Condition(self._guard)

    def lock(self, name, timeout=None, blocking=True, blocking_timeout=None):
        return LocalLock(self, name, timeout, blocking, blocking_timeout)

    def _acquire(self, key, token, timeout, blocking, blocking_timeout):
        with self._condition:
            until = inf if blocking_timeout is None else monotonic() + blocking_timeout
            while True:
                now = monotonic()
                entry = self._live(key, now)
                if entry is None:
                    self._put(key, token, timeout, now)
                    return True
                if not blocking or now >= until:
                    return False
                wake = min(until, entry[1])
                self._condition.wait(None if wake == inf else wake - now)

    def set(self, key, value, nx=False, ex=None):
        with self._condition:
            now = monotonic()
            existing = self._live(key, now)
            if nx and existing is not None:
                return False
            self._put(key, value, ex, now)
            if existing is not None:
                self._condition.notify_all()
            return True

    def renew(self, key, token, ex):
        with self._condition:
            now = monotonic()
            entry = self._live(key, now)
            if entry is None or entry[0] != token:
                return False
            self._put(key, token, ex, now)
            if now + ex < entry[1]:
                self._condition.notify_all()
            return True

    def release_token(self, key, token):
        with self._condition:
            entry = self._live(key, monotonic())
            if entry is None or entry[0] != token:
                return False
            del self._entries[key]
            self._condition.notify_all()
            return True

    def flushdb(self):
        with self._condition:
            self._entries.clear()
            self._condition.notify_all()


class LocalLock:
    def __init__(self, manager, name, timeout, blocking, blocking_timeout):
        self._manager = manager
        self._name = name
        self._timeout = timeout
        self._blocking = blocking
        self._blocking_timeout = blocking_timeout
        self._owner = local()

    def acquire(self, blocking=None, blocking_timeout=None):
        token = object()
        if not self._manager._acquire(
            self._name,
            token,
            self._timeout,
            self._blocking if blocking is None else blocking,
            self._blocking_timeout if blocking_timeout is None else blocking_timeout,
        ):
            return False
        self._owner.token = token
        return True

    def release(self):
        token = getattr(self._owner, "token", None)
        self._owner.token = None
        if token is None or not self._manager.release_token(self._name, token):
            raise LocalLockNotOwnedError(self._name)

    def __enter__(self):
        if not self.acquire():
            raise LocalLockTimeoutError(self._name)
        return self

    def __exit__(self, *exc):
        self.release()
