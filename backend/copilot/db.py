
from importlib.resources import files

import psycopg
from psycopg.rows import dict_row


class CopilotDatabase:
    def __init__(self, url: str):
        self.url = url

    def connect(self, *, autocommit: bool = False):
        return psycopg.connect(self.url, connect_timeout=5, row_factory=dict_row, autocommit=autocommit)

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
