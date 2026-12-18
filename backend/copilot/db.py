
from importlib.resources import files
from threading import Lock

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class CopilotDatabase:
    def __init__(self, url: str):
        self.url = url
        self.pool = ConnectionPool(
            url, kwargs={"row_factory": dict_row, "connect_timeout": 5},
            min_size=0, max_size=12, timeout=5, open=False,
        )
        self._pool_lock = Lock()
        self._closed = False

    def connect(self, *, autocommit: bool = False):
        with self._pool_lock:
            if self._closed:
                raise psycopg.OperationalError("Copilot database is closed")
            if not autocommit:
                self.pool.open()
                return self.pool.connection()
        # The legacy sync paths hold session-level locks until disconnect and
        # may borrow a pooled transaction while the lock is held.
        return psycopg.connect(self.url, connect_timeout=5, row_factory=dict_row, autocommit=True)

    def close(self):
        with self._pool_lock:
            self._closed = True
            self.pool.close()

    def migrate(self) -> list[str]:
        migrations = sorted(
            (file for file in files("backend.copilot").joinpath("migrations").iterdir()
             if file.name.endswith(".sql")),
            key=lambda file: file.name,
        )
        applied = []
        with self.connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('copilot:migrations', 0))")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS copilot_schema_migration (
                    version TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
            """)
            versions = {row["version"] for row in conn.execute("SELECT version FROM copilot_schema_migration")}
            for migration in migrations:
                if migration.name not in versions:
                    conn.execute(migration.read_text(encoding="utf-8"))
                    conn.execute("INSERT INTO copilot_schema_migration VALUES (%s)", (migration.name,))
                    applied.append(migration.name)
        return applied
