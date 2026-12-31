import hashlib
import json
import logging
import os
import re
from datetime import datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from backend.copilot.models import MarketError

from .announcement_chunks import chunk_markdown, split_parent_child
from .catalog import SymbolCatalog
from .db import CopilotDatabase
from .embeddings import Embeddings, embed_literals
from .local_runtime import LocalCache, LocalLockManager, LocalLockNotOwnedError
from .market_intel import AnnouncementSyncSource, resolve_asset_type
from .reranker import Reranker, rerank_safely
from .watchlist import instant

logger = logging.getLogger(__name__)
CJK = re.compile(r"[\u3400-\u9fff]+")
INGEST_SCOPE = "personal-copilot:announcement-ingest"
DEFAULT_ANNOUNCEMENT_SYNC_TTL_SECONDS = 3600
DEFAULT_ANNOUNCEMENT_SYNC_LIMIT = 15

SEARCH = """
WITH query AS (
    SELECT websearch_to_tsquery('simple', %(query)s) AS terms
), lexical AS (
    SELECT a.id, ts_rank_cd(a.fts_tsv, query.terms) +
        CASE WHEN EXISTS (
            SELECT 1 FROM unnest(%(cjk)s::text[]) AS token
            WHERE strpos(a.title || ' ' || a.section_path || ' ' || a.content_markdown, token) > 0
        ) THEN 1 ELSE 0 END AS relevance, a.published_at
    FROM announcement_chunk a CROSS JOIN query
    WHERE a.symbol = %(symbol)s
      AND visible_document(a.document_id,%(until)s::timestamptz)
      AND (%(since)s::timestamptz IS NULL OR a.published_at >= %(since)s)
      AND (%(until)s::timestamptz IS NULL OR a.published_at < %(until)s)
      AND (%(exclude_instant)s::timestamptz IS NULL OR (a.published_precision <> 'unknown'
       AND (a.published_precision <> 'date_only' OR a.published_at < %(exclude_instant)s)))
      AND a.published_at IS DISTINCT FROM %(exclude_instant)s::timestamptz
      AND (cardinality(%(titles)s::text[]) = 0 OR EXISTS (
          SELECT 1 FROM unnest(%(titles)s::text[]) AS term WHERE strpos(a.title, term) > 0
      ))
      AND (a.fts_tsv @@ query.terms OR EXISTS (
          SELECT 1 FROM unnest(%(cjk)s::text[]) AS token
          WHERE strpos(a.title || ' ' || a.section_path || ' ' || a.content_markdown, token) > 0
      ))
    ORDER BY relevance DESC, a.published_at DESC, a.id
    LIMIT %(pool)s
), semantic AS (
    SELECT a.id, a.embedding <=> %(vector)s::vector AS distance, a.published_at
    FROM announcement_chunk a
    WHERE a.symbol = %(symbol)s AND a.embedding IS NOT NULL AND %(vector)s::vector IS NOT NULL
      AND visible_document(a.document_id,%(until)s::timestamptz)
      AND (%(since)s::timestamptz IS NULL OR a.published_at >= %(since)s)
      AND (%(until)s::timestamptz IS NULL OR a.published_at < %(until)s)
      AND (%(exclude_instant)s::timestamptz IS NULL OR (a.published_precision <> 'unknown'
       AND (a.published_precision <> 'date_only' OR a.published_at < %(exclude_instant)s)))
      AND a.published_at IS DISTINCT FROM %(exclude_instant)s::timestamptz
      AND (cardinality(%(titles)s::text[]) = 0 OR EXISTS (
          SELECT 1 FROM unnest(%(titles)s::text[]) AS term WHERE strpos(a.title, term) > 0
      ))
    ORDER BY distance, a.published_at DESC, a.id
    LIMIT %(pool)s
), ranked AS (
    SELECT id, 1.0 / (60 + row_number() OVER (ORDER BY relevance DESC, published_at DESC, id)) AS score
    FROM lexical
    UNION ALL
    SELECT id, 1.0 / (60 + row_number() OVER (ORDER BY distance, published_at DESC, id))
    FROM semantic
), fused AS (
    SELECT id, sum(score) AS score FROM ranked GROUP BY id
)
SELECT a.*, fused.score
FROM fused JOIN announcement_chunk a USING (id)
ORDER BY fused.score DESC, a.published_at DESC, a.id
LIMIT %(limit)s
"""

FETCH_PARENTS = """
SELECT id, content_markdown, has_table
FROM announcement_parent
WHERE id = ANY(%(parent_ids)s::uuid[])
"""


def _embedding_inputs(title, children):
    return [
        f"{title}\n{child.section_path}\n{child.markdown}" if child.section_path else f"{title}\n{child.markdown}"
        for child in children
    ]


class Announcements:
    def __init__(
        self,
        database: CopilotDatabase,
        embeddings: Embeddings | None,
        reranker: Reranker | None = None,
        *,
        sync_source: AnnouncementSyncSource | None = None,
        cache: LocalCache | None = None,
        locks: LocalLockManager | None = None,
        catalog: SymbolCatalog | None = None,
    ):
        self.database = database
        self.embeddings = embeddings
        self.reranker = reranker
        self.sync_source = sync_source
        self.cache = cache
        self.locks = locks
        self.catalog = catalog

    def _sync_if_stale(
        self,
        symbol: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> None:
        if self.sync_source is None or self.cache is None or self.locks is None:
            return
        start_str = since.date().isoformat() if since is not None else None
        end_str = (until - timedelta(seconds=1)).date().isoformat() if until is not None else None
        scope = f"{start_str or ''}:{end_str or ''}" if (start_str or end_str) else "latest"
        sync_key = f"ann:sync:{symbol}:{scope}"
        if self.cache.exists(sync_key):
            return
        lock = self.locks.lock(f"lock:sync:ann:{symbol}:{scope}", timeout=40, blocking_timeout=20)
        if not lock.acquire():
            return
        try:
            if self.cache.exists(sync_key):
                return
            asset_type = resolve_asset_type(self.catalog, symbol)
            raw_limit = os.getenv("COPILOT_ANNOUNCEMENT_SYNC_LIMIT", str(DEFAULT_ANNOUNCEMENT_SYNC_LIMIT))
            try:
                limit = max(1, min(30, int(raw_limit)))
            except ValueError:
                limit = DEFAULT_ANNOUNCEMENT_SYNC_LIMIT
            raw_ttl = os.getenv("COPILOT_ANNOUNCEMENT_SYNC_TTL_SECONDS", str(DEFAULT_ANNOUNCEMENT_SYNC_TTL_SECONDS))
            try:
                ttl = max(60, int(raw_ttl))
            except ValueError:
                ttl = DEFAULT_ANNOUNCEMENT_SYNC_TTL_SECONDS
            try:
                items = self.sync_source.fetch(
                    symbol, asset_type, limit, start_date=start_str, end_date=end_str,
                )
            except Exception as exc:
                logger.debug("Provider failed",exc_info=True)
                logger.warning("Announcement auto-sync failed for %s (%s)", symbol, type(exc).__name__)
                self.cache.set(sync_key, "retry", ex=120)
                return
            if items:
                self.ingest_batch(symbol, items)
            self.cache.set(sync_key, "1", ex=ttl if items else 300)
        finally:
            try:
                lock.release()
            except LocalLockNotOwnedError:
                pass

    def ingest_batch(self, symbol: str, items: list) -> int:
        """Batch-embed and ingest multiple synced announcements in minimal HTTP round-trips."""
        prepared: list[tuple[Any, list, int]] = []
        all_embed_inputs: list[str] = []
        for item in items:
            parent_groups = split_parent_child(item.content_markdown)
            flat_children = [child for group in parent_groups for child in group.children]
            if not flat_children:
                continue
            prepared.append((item, parent_groups, len(flat_children)))
            if self.embeddings is not None:
                all_embed_inputs.extend(_embedding_inputs(item.title, flat_children))

        if not prepared:
            return 0

        # Batch embedding calls (10 texts per HTTP request to match DashScope text-embedding-v3 batch limit).
        all_vectors: list[str | None] = []
        batch_size = 10
        for offset in range(0, len(all_embed_inputs), batch_size):
            all_vectors.extend(embed_literals(self.embeddings, all_embed_inputs[offset : offset + batch_size]))

        total_chunks = 0
        vec_offset = 0
        with self.database.connect() as conn:
            for item, parent_groups, count in prepared:
                if item.source_name=="巨潮资讯":
                    from .disclosures import record
                    record(conn,symbol,item)
                doc_vectors = all_vectors[vec_offset : vec_offset + count] if all_vectors else [None] * count
                vec_offset += count
                document = (symbol, item.title, item.source_url, item.published_at)
                identity = json.dumps([symbol, item.title, item.source_url, instant(item.published_at)], ensure_ascii=False)
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("copilot:announcement:" + identity,))
                saved_vectors = {}
                if any(v is None for v in doc_vectors):
                    saved_vectors = {
                        row["content_markdown"]: row["vector"] for row in conn.execute("""
                            SELECT content_markdown, embedding::text AS vector FROM announcement_chunk
                            WHERE document_id IS NULL AND symbol = %s AND title = %s AND source_url = %s AND published_at = %s
                              AND embedding IS NOT NULL
                        """, document)
                    }
                conn.execute("""
                    DELETE FROM announcement_chunk
                    WHERE document_id IS NULL AND symbol = %s AND title = %s AND source_url = %s AND published_at = %s
                """, document)
                conn.execute("""
                    DELETE FROM announcement_parent
                    WHERE document_id IS NULL AND symbol = %s AND title = %s AND source_url = %s AND published_at = %s
                """, document)
                child_rows = []
                vec_cursor = 0
                for parent_idx, group in enumerate(parent_groups):
                    parent_row = conn.execute("""
                        INSERT INTO announcement_parent
                            (symbol, title, source_url, published_at, source_name, parent_index, section_path, content_markdown, has_table)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING id
                    """, (*document, item.source_name, parent_idx, group.parent.section_path, group.parent.markdown, group.parent.has_table)).fetchone()
                    parent_id = parent_row["id"]
                    for child in group.children:
                        vector = doc_vectors[vec_cursor]
                        child_rows.append((
                            *document, item.source_name, vec_cursor, parent_id, child.section_path,
                            child.markdown, child.has_table, vector or saved_vectors.get(child.markdown),
                        ))
                        vec_cursor += 1
                with conn.cursor() as cursor:
                    cursor.executemany("""
                        INSERT INTO announcement_chunk
                            (symbol, title, source_url, published_at, source_name, chunk_index, parent_id, section_path, content_markdown, has_table, embedding)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
                    """, child_rows)
                total_chunks += len(child_rows)
        return total_chunks

    def ingest(
        self, symbol: str, title: str, published_at: datetime, source_name: str, source_url: str,
        content_markdown: str, key: str | None,
    ) -> dict:
        document = (symbol, title, source_url, published_at)
        identity = json.dumps([symbol, title, source_url, instant(published_at)], ensure_ascii=False)
        fingerprint = hashlib.sha256(json.dumps([identity, source_name, content_markdown]).encode()).hexdigest()
        if key is not None:
            with self.database.connect() as conn:
                receipt = self._receipt(conn, key, fingerprint)
            if receipt is not None:
                return receipt

        # Mirror LangChain ParentDocumentRetriever._split_docs_for_adding:
        # split into broad parent docs (stored in announcement_parent) and focused child chunks
        # (embedded and indexed in announcement_chunk with parent_id FK).
        parent_groups = split_parent_child(content_markdown)
        flat_children = [child for group in parent_groups for child in group.children]
        vectors = (
            embed_literals(self.embeddings, _embedding_inputs(title, flat_children))
            if self.embeddings is not None else [None] * len(flat_children)
        )
        result = {"status": "OK", "symbol": symbol, "chunks_ingested": len(flat_children)}

        with self.database.connect() as conn:
            if key is not None:
                new_receipt = conn.execute("""
                    INSERT INTO operation_receipt (actor_scope, idempotency_key, request_hash, response_body)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (actor_scope, idempotency_key) DO NOTHING RETURNING id
                """, (INGEST_SCOPE, key, fingerprint, Jsonb(result))).fetchone()
                if new_receipt is None:
                    return self._receipt(conn, key, fingerprint)

            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("copilot:announcement:" + identity,))
            # Keep usable vectors for unchanged child chunks when the embedding gateway is unavailable.
            saved_vectors = {}
            if any(vector is None for vector in vectors):
                saved_vectors = {
                    row["content_markdown"]: row["vector"] for row in conn.execute("""
                        SELECT content_markdown, embedding::text AS vector FROM announcement_chunk
                        WHERE document_id IS NULL AND symbol = %s AND title = %s AND source_url = %s AND published_at = %s
                          AND embedding IS NOT NULL
                    """, document)
                }
            conn.execute("""
                DELETE FROM announcement_chunk
                WHERE document_id IS NULL AND symbol = %s AND title = %s AND source_url = %s AND published_at = %s
            """, document)
            conn.execute("""
                DELETE FROM announcement_parent
                WHERE document_id IS NULL AND symbol = %s AND title = %s AND source_url = %s AND published_at = %s
            """, document)

            child_rows = []
            vec_cursor = 0
            for parent_idx, group in enumerate(parent_groups):
                parent_row = conn.execute("""
                    INSERT INTO announcement_parent
                        (symbol, title, source_url, published_at, source_name, parent_index, section_path, content_markdown, has_table)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                """, (*document, source_name, parent_idx, group.parent.section_path, group.parent.markdown, group.parent.has_table)).fetchone()
                parent_id = parent_row["id"]
                for child in group.children:
                    vector = vectors[vec_cursor]
                    child_rows.append((
                        *document, source_name, vec_cursor, parent_id, child.section_path,
                        child.markdown, child.has_table, vector or saved_vectors.get(child.markdown),
                    ))
                    vec_cursor += 1

            with conn.cursor() as cursor:
                cursor.executemany("""
                    INSERT INTO announcement_chunk
                        (symbol, title, source_url, published_at, source_name, chunk_index, parent_id, section_path, content_markdown, has_table, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
                """, child_rows)
        return result

    @staticmethod
    def _receipt(conn, key, fingerprint):
        receipt = conn.execute("""
            SELECT request_hash, response_body FROM operation_receipt
            WHERE actor_scope = %s AND idempotency_key = %s
        """, (INGEST_SCOPE, key)).fetchone()
        if receipt is None:
            return None
        if receipt["request_hash"] != fingerprint:
            raise MarketError(409, "IDEMPOTENCY_CONFLICT", "Idempotency-Key was used for a different request")
        return receipt["response_body"]

    def search(
        self, symbol: str, query: str, top_k: int, *, since: datetime | None = None,
        until: datetime | None = None, title_terms: tuple[str, ...] = (),
        exclude_instant: datetime | None = None,
    ) -> dict:
        self._sync_if_stale(symbol, since=since, until=until)
        vector = embed_literals(self.embeddings, [query])[0] if self.embeddings is not None else None
        # Fetch enough child candidates so deduplicating sibling children by parent_id
        # can still return up to top_k distinct parent contexts.
        candidate_limit = max(top_k * 4, 20)
        with self.database.connect() as conn:
            rows = conn.execute(SEARCH, {
                "symbol": symbol, "query": query, "cjk": CJK.findall(query), "vector": vector,
                "pool": max(50, 4 * top_k), "limit": candidate_limit, "since": since, "until": until,
                "titles": list(title_terms), "exclude_instant": exclude_instant,
            }).fetchall()

        reranked = False
        if self.reranker is not None and len(rows) > 1:
            documents = [
                f"{row['title']}\n{row['section_path']}\n{row['content_markdown']}"
                if row.get("section_path")
                else f"{row['title']}\n{row['content_markdown']}"
                for row in rows
            ]
            rerank_results = rerank_safely(self.reranker, query, documents, len(rows))
            if rerank_results is not None:
                ranked_children = [(rows[idx], score) for idx, score in rerank_results]
                reranked = True
            else:
                ranked_children = [(row, float(row["score"])) for row in rows]
        else:
            ranked_children = [(row, float(row["score"])) for row in rows]

        # Mirror LangChain MultiVectorRetriever._get_relevant_documents:
        # deduplicate child hits by parent_id in ranked order, then batch-fetch parent docs (mget).
        seen_parents: set = set()
        selected: list[tuple[dict, float]] = []
        parent_ids: list = []
        for row, score in ranked_children:
            pid = row.get("parent_id")
            if pid is not None:
                if pid in seen_parents:
                    continue
                seen_parents.add(pid)
                parent_ids.append(pid)
            selected.append((row, score))
            if len(selected) >= top_k:
                break

        parents_by_id: dict = {}
        if parent_ids:
            with self.database.connect() as conn:
                for prow in conn.execute(FETCH_PARENTS, {"parent_ids": parent_ids}).fetchall():
                    parents_by_id[prow["id"]] = prow

        items = []
        for row, score in selected:
            markdown = row["content_markdown"]
            has_table = row["has_table"]
            if has_table is None:
                has_table = any(chunk.has_table for chunk in chunk_markdown(markdown))
            pid = row.get("parent_id")
            parent_row = parents_by_id.get(pid) if pid is not None else None
            context_excerpt = parent_row["content_markdown"] if parent_row is not None else markdown
            items.append({
                "chunk_id": str(row["id"]),
                "chunk_index": row.get("chunk_index"),
                **{k:row.get(k) for k in ("source_category","content_kind","published_precision","page_number","content_version")},
                "document_id":str(row["document_id"]) if row.get("document_id") else None,
                "title": row["title"],
                "published_at": instant(row["published_at"]),
                "source_name": row["source_name"],
                "source_url": row["source_url"],
                "has_table": has_table,
                "excerpt": markdown,
                "context_excerpt": context_excerpt,
                "score": score,
            })
        return {
            "status": "OK" if items else "NO_EVIDENCE",
            "symbol": symbol,
            "retrieval_mode": "hybrid" if vector is not None else "fts_only",
            "reranked": reranked,
            "items": items,
        }
