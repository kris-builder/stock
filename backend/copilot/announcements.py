import hashlib
import json
import re
from datetime import datetime

from psycopg.types.json import Jsonb

from backend.market.models import MarketError
from .announcement_chunks import chunk_markdown, stitch_chunks
from .db import CopilotDatabase
from .embeddings import Embeddings, embed_literals
from .reranker import Reranker, rerank_safely
from .watchlist import instant

CJK = re.compile(r"[\u3400-\u9fff]+")
INGEST_SCOPE = "personal-copilot:announcement-ingest"

SEARCH = """
WITH query AS (
    SELECT websearch_to_tsquery('simple', %(query)s) AS terms
), lexical AS (
    SELECT a.id, ts_rank_cd(a.fts_tsv, query.terms) +
        CASE WHEN EXISTS (
            SELECT 1 FROM unnest(%(cjk)s::text[]) AS token
            WHERE strpos(a.title || ' ' || a.content_markdown, token) > 0
        ) THEN 1 ELSE 0 END AS relevance, a.published_at
    FROM announcement_chunk a CROSS JOIN query
    WHERE a.symbol = %(symbol)s
      AND (%(since)s::timestamptz IS NULL OR a.published_at >= %(since)s)
      AND (%(until)s::timestamptz IS NULL OR a.published_at < %(until)s)
      AND (cardinality(%(titles)s::text[]) = 0 OR EXISTS (
          SELECT 1 FROM unnest(%(titles)s::text[]) AS term WHERE strpos(a.title, term) > 0
      ))
      AND (a.fts_tsv @@ query.terms OR EXISTS (
          SELECT 1 FROM unnest(%(cjk)s::text[]) AS token
          WHERE strpos(a.title || ' ' || a.content_markdown, token) > 0
      ))
    ORDER BY relevance DESC, a.published_at DESC, a.id
    LIMIT %(pool)s
), semantic AS (
    SELECT a.id, a.embedding <=> %(vector)s::vector AS distance, a.published_at
    FROM announcement_chunk a
    WHERE a.symbol = %(symbol)s AND a.embedding IS NOT NULL AND %(vector)s::vector IS NOT NULL
      AND (%(since)s::timestamptz IS NULL OR a.published_at >= %(since)s)
      AND (%(until)s::timestamptz IS NULL OR a.published_at < %(until)s)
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


NEIGHBORS = """
WITH targets AS (
    SELECT * FROM unnest(
        %(symbols)s::text[],
        %(titles)s::text[],
        %(source_urls)s::text[],
        %(published_ats)s::timestamptz[],
        %(indices)s::int[]
    ) AS t(symbol, title, source_url, published_at, target_idx)
)
SELECT DISTINCT a.symbol, a.title, a.source_url, a.published_at, a.chunk_index, a.content_markdown, a.has_table
FROM announcement_chunk a
JOIN targets t
  ON a.symbol = t.symbol
 AND a.title = t.title
 AND a.source_url = t.source_url
 AND a.published_at = t.published_at
 AND a.chunk_index BETWEEN t.target_idx - 1 AND t.target_idx + 1
ORDER BY a.symbol, a.title, a.source_url, a.published_at, a.chunk_index
"""


class Announcements:
    def __init__(self, database: CopilotDatabase, embeddings: Embeddings | None, reranker: Reranker | None = None):
        self.database = database
        self.embeddings = embeddings
        self.reranker = reranker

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

        chunks = chunk_markdown(content_markdown)
        vectors = embed_literals(self.embeddings, [title + "\n" + chunk.markdown for chunk in chunks])
        result = {"status": "OK", "symbol": symbol, "chunks_ingested": len(chunks)}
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
            # Keep usable vectors for unchanged chunks when the embedding gateway is temporarily unavailable.
            saved_vectors = {}
            if any(vector is None for vector in vectors):
                saved_vectors = {
                    row["content_markdown"]: row["vector"] for row in conn.execute("""
                        SELECT content_markdown, embedding::text AS vector FROM announcement_chunk
                        WHERE symbol = %s AND title = %s AND source_url = %s AND published_at = %s
                          AND embedding IS NOT NULL
                    """, document)
                }
            conn.execute("""
                DELETE FROM announcement_chunk
                WHERE symbol = %s AND title = %s AND source_url = %s AND published_at = %s
            """, document)
            with conn.cursor() as cursor:
                cursor.executemany("""
                    INSERT INTO announcement_chunk
                        (symbol, title, source_url, published_at, source_name, chunk_index, content_markdown, has_table, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
                """, [
                    (*document, source_name, idx, chunk.markdown, chunk.has_table, vector or saved_vectors.get(chunk.markdown))
                    for idx, (chunk, vector) in enumerate(zip(chunks, vectors))
                ])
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
    ) -> dict:
        vector, = embed_literals(self.embeddings, [query])
        candidate_limit = max(top_k * 4, 20) if self.reranker is not None else top_k
        with self.database.connect() as conn:
            rows = conn.execute(SEARCH, {
                "symbol": symbol, "query": query, "cjk": CJK.findall(query), "vector": vector,
                "pool": max(50, 4 * top_k), "limit": candidate_limit, "since": since, "until": until,
                "titles": list(title_terms),
            }).fetchall()

        reranked = False
        if self.reranker is not None and len(rows) > 1:
            documents = [f"{row['title']}\n{row['content_markdown']}" for row in rows]
            rerank_results = rerank_safely(self.reranker, query, documents, top_k)
            if rerank_results is not None:
                selected = [(rows[idx], score) for idx, score in rerank_results]
                reranked = True
            else:
                selected = [(row, float(row["score"])) for row in rows[:top_k]]
        else:
            selected = [(row, float(row["score"])) for row in rows[:top_k]]

        indexed_rows = [row for row, _ in selected if row.get("chunk_index") is not None]
        neighbors_by_doc: dict[tuple, dict[int, tuple[str, bool]]] = {}
        if indexed_rows:
            with self.database.connect() as conn:
                neighbor_rows = conn.execute(NEIGHBORS, {
                    "symbols": [row["symbol"] for row in indexed_rows],
                    "titles": [row["title"] for row in indexed_rows],
                    "source_urls": [row["source_url"] for row in indexed_rows],
                    "published_ats": [row["published_at"] for row in indexed_rows],
                    "indices": [row["chunk_index"] for row in indexed_rows],
                }).fetchall()
            for nrow in neighbor_rows:
                n_md = nrow["content_markdown"]
                n_table = nrow["has_table"]
                if n_table is None:
                    n_table = any(chunk.has_table for chunk in chunk_markdown(n_md))
                doc_key = (nrow["symbol"], nrow["title"], nrow["source_url"], nrow["published_at"])
                neighbors_by_doc.setdefault(doc_key, {})[nrow["chunk_index"]] = (n_md, n_table)

        items = []
        for row, score in selected:
            markdown = row["content_markdown"]
            has_table = row["has_table"]
            if has_table is None:
                has_table = any(chunk.has_table for chunk in chunk_markdown(markdown))
            chunk_idx = row.get("chunk_index")
            if chunk_idx is not None:
                doc_key = (row["symbol"], row["title"], row["source_url"], row["published_at"])
                doc_neighbors = neighbors_by_doc.get(doc_key, {})
                parts = [
                    doc_neighbors[n_idx]
                    for n_idx in (chunk_idx - 1, chunk_idx, chunk_idx + 1)
                    if n_idx in doc_neighbors
                ]
                context_excerpt = stitch_chunks(parts) if parts else markdown
            else:
                context_excerpt = markdown
            items.append({
                "chunk_id": str(row["id"]),
                "chunk_index": chunk_idx,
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
