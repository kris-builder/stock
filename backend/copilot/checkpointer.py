"""Use synchronous psycopg connections on both Windows and Unix event loops."""

import asyncio
import hashlib
import os
from threading import Lock

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class AsyncCompatiblePostgresSaver(PostgresSaver):
    def __init__(self, url: str):
        self.url = url
        self.schema = None
        self._setup_lock = Lock()
        self._ready = False
        self.pool = ConnectionPool(
            url, open=False, min_size=0, max_size=4, timeout=10,
            kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
            configure=self._configure,
        )
        super().__init__(self.pool)

    def _configure(self, conn):
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self.schema)))

    def setup(self):
        with self._setup_lock:
            if self._ready:
                return
            with psycopg.connect(self.url, autocommit=True, connect_timeout=5) as conn:
                business = conn.execute("SELECT current_schema()").fetchone()[0]
                if not business:
                    raise ValueError("Missing business schema")
                # A custom business search_path always owns its own sibling schema.
                schema = (os.getenv("COPILOT_CHECKPOINT_SCHEMA") or "langgraph_ckpt"
                          if business == "public" else business + "_ckpt")
                if len(schema.encode()) > 63:
                    schema = hashlib.sha256(schema.encode()).hexdigest()[:48] + "_ckpt"
                if schema in (business, "public") or not schema.endswith("_ckpt"):
                    raise ValueError("Checkpoint schema must be separate and end in _ckpt")
                self.schema = schema
                # Official migrations include concurrent indexes and require autocommit.
                conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", ("checkpoint:" + schema,))
                conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
                self.pool.open()
                super().setup()
                self._ready = True

    async def aget_tuple(self, config):
        return await asyncio.to_thread(self.get_tuple, config)

    async def alist(self, config, *, filter=None, before=None, limit=None):
        def read():
            return list(self.list(config, filter=filter, before=before, limit=limit))

        for item in await asyncio.to_thread(read):
            yield item

    @staticmethod
    async def _write(fn, *args):
        # Cancelling to_thread cannot stop a running SQL write. Drain it before
        # the caller deletes a cancelled turn, or the write could resurrect it.
        task = asyncio.create_task(asyncio.to_thread(fn, *args))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise

    async def aput(self, config, checkpoint, metadata, new_versions):
        return await self._write(self.put, config, checkpoint, metadata, new_versions)

    async def aput_writes(self, config, writes, task_id, task_path=""):
        await self._write(self.put_writes, config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id):
        await asyncio.to_thread(self.delete_thread, thread_id)

    def close(self):
        self.pool.close()
