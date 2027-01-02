"""Memo-style 2+1 personal memory, cache-friendly Dreaming v2, and Episode hybrid recall."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, date, datetime
from uuid import UUID

from psycopg.types.json import Jsonb

from backend.copilot.models import MarketError

from .artifacts import ARTIFACT_ID
from .chat_store import (
    ChatEntryStore,
    _clip_text,
    _dialogue,
    _json,
    env_float,
    env_int,
    estimate_tokens,
)
from .embeddings import embed_literals
from .local_runtime import LocalLockNotOwnedError
from .market import SHANGHAI
from .reranker import rerank_safely

logger = logging.getLogger(__name__)

OWNER = "default"
KINDS = {"profile", "core", "episode"}
CJK_PATTERN = re.compile(r"[\u3400-\u9fff]+")
CURSOR_KEY_PREFIX = "dreaming:cursor:"

HYBRID_SEARCH_SQL = """
WITH args AS (
    SELECT lower(%(query)s::text) AS query,
           plainto_tsquery('simple', %(query)s::text) AS terms,
           %(grams)s::text[] AS grams
), lexical AS (
    SELECT m.id,
           ts_rank_cd(m.fts_tsv, a.terms)
             + CASE WHEN strpos(lower(m.title || ' ' || m.content), a.query) > 0 THEN 1.0 ELSE 0.0 END
             + CASE WHEN cardinality(a.grams) > 0 AND NOT EXISTS (
                   SELECT 1 FROM unnest(a.grams) g WHERE strpos(m.title || ' ' || m.content, g) = 0
               ) THEN 0.5 ELSE 0.0 END AS relevance,
           m.updated_at
    FROM memory_document m CROSS JOIN args a
    WHERE m.owner_id = %(owner)s
      AND m.status = 'confirmed'
      AND (%(historical)s OR m.invalid_at IS NULL)
      AND (%(kind)s::text IS NULL OR m.kind = %(kind)s)
      AND (%(category)s::text IS NULL OR m.category = %(category)s)
      AND (
          m.fts_tsv @@ a.terms
          OR strpos(lower(m.title || ' ' || m.content), a.query) > 0
          OR (cardinality(a.grams) > 0 AND NOT EXISTS (
              SELECT 1 FROM unnest(a.grams) g WHERE strpos(m.title || ' ' || m.content, g) = 0
          ))
      )
    ORDER BY relevance DESC, m.updated_at DESC, m.id DESC
    LIMIT %(pool)s
), semantic AS (
    SELECT m.id, m.embedding <=> %(vector)s::vector AS distance, m.updated_at
    FROM memory_document m
    WHERE m.owner_id = %(owner)s
      AND m.status = 'confirmed'
      AND (%(historical)s OR m.invalid_at IS NULL)
      AND m.embedding IS NOT NULL
      AND %(vector)s::vector IS NOT NULL
      AND (%(kind)s::text IS NULL OR m.kind = %(kind)s)
      AND (%(category)s::text IS NULL OR m.category = %(category)s)
    ORDER BY distance ASC, m.updated_at DESC, m.id DESC
    LIMIT %(pool)s
), ranked AS (
    SELECT id, 1.0 / (60 + row_number() OVER (ORDER BY relevance DESC, updated_at DESC, id DESC)) AS score
    FROM lexical
    UNION ALL
    SELECT id, 1.0 / (60 + row_number() OVER (ORDER BY distance ASC, updated_at DESC, id DESC)) AS score
    FROM semantic
), fused AS (
    SELECT id, sum(score) AS score FROM ranked GROUP BY id
)
SELECT m.*, fused.score
FROM fused JOIN memory_document m USING (id)
ORDER BY fused.score DESC, m.updated_at DESC, m.id DESC
LIMIT %(limit)s
"""


def _digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _fingerprint(content: str) -> str:
    return _digest(" ".join(content.split()).casefold())


def _text(content) -> str:
    if not isinstance(content, str) or not content.strip() or "\x00" in content or len(content) > 12000:
        raise MarketError(400, "INVALID_REQUEST", "Provide non-empty memory content up to 12000 characters")
    return content.strip()


def _meta(value, field_name: str, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str) or len(value) > 120 or "\x00" in value:
        raise MarketError(400, "INVALID_REQUEST", f"Invalid memory {field_name}")
    return value.strip()


def _parse_day_date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value.strip())
            if parsed.isoformat() != value.strip():
                raise ValueError
            return parsed
        except ValueError:
            pass
    raise MarketError(400, "INVALID_REQUEST", "Invalid memory day_date; expected YYYY-MM-DD")


def _normalize_seq_ranges(raw, *, seq_to_day: dict[int, str] | None = None) -> list[list[int]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise TypeError("seq_ranges must be a list of [start_seq, end_seq] pairs")
    normalized: list[list[int]] = []
    seen: set[tuple[int, int]] = set()
    min_seq = min(seq_to_day) if seq_to_day else None
    max_seq = max(seq_to_day) if seq_to_day else None
    for pair in raw:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("Each seq_range must be a [start_seq, end_seq] pair")
        start, end = pair
        if type(start) is not int or type(end) is not int or start < 1 or end < start:
            raise ValueError("seq_range bounds must be positive integers with start_seq <= end_seq")
        if seq_to_day is not None:
            if min_seq is None or max_seq is None:
                raise ValueError("No visible messages available for episode seq_ranges")
            if start < min_seq or end > max_seq:
                raise ValueError("Episode seq_range must fall within the current visible batch seq bounds")
            days = {day for seq, day in seq_to_day.items() if start <= seq <= end}
            if not days:
                raise ValueError("Episode seq_range must cover at least one visible message")
            if len(days) > 1:
                raise ValueError("Episode seq_range must not merge turns across different Shanghai days")
        key = (start, end)
        if key not in seen:
            seen.add(key)
            normalized.append([start, end])
    normalized.sort()
    return normalized


def _embed_text(title: str, content: str) -> str:
    return f"{title}\n{content}".strip() if title else content


def _cjk_grams(query: str) -> list[str]:
    words = CJK_PATTERN.findall(query)
    return [word[i:i + 2] for word in words for i in range(max(1, len(word) - 1))]


def _public(row: dict, *, search_result: bool = False) -> dict:
    item = {
        k: v
        for k, v in row.items()
        if k not in {"fts_tsv", "owner_id", "source_conversation_id", "content_hash", "embedding", "score"}
    }
    item["seq_ranges"] = item.get("seq_ranges") if isinstance(item.get("seq_ranges"), list) else []
    item["can_undo"] = row["invalid_at"] is None and row["prev_content"] is not None
    if search_result:
        item.pop("prev_content", None)
    for field in ("valid_at", "invalid_at"):
        item[field] = row[field].isoformat() if row[field] is not None else None
    return json.loads(json.dumps(item, default=str))


def _check_version(actual: int, expected) -> None:
    if type(expected) is not int or actual != expected:
        raise MarketError(409, "VERSION_CONFLICT", "Memory version changed or expected version is missing")


def _default_cursor(conversation: str) -> dict:
    return {
        "conversation_id": conversation,
        "last_processed_seq": 0,
        "cursor_version": 1,
        "handoff_draft_json": {},
        "last_run_status": "idle",
        "last_error": None,
        "consecutive_failures": 0,
    }


def _cursor_key(conversation: str) -> str:
    return f"{CURSOR_KEY_PREFIX}{conversation}"


class MemoryStore:
    def __init__(
        self,
        database,
        cache,
        locks,
        dreaming_llm,
        *,
        embeddings=None,
        reranker=None,
        now_fn=None,
    ):
        self.database = database
        self.cache = cache
        self.locks = locks
        self.dreaming_llm = dreaming_llm
        self.embeddings = embeddings
        self.reranker = reranker
        self.now_fn = now_fn or (lambda: datetime.now(UTC))

    @staticmethod
    def lock(conn, owner: str = OWNER) -> None:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('copilot:memory:' || %s, 0))", (owner,))

    @staticmethod
    def _get(conn, owner: str, memory_id) -> dict:
        try:
            parsed_id = UUID(str(memory_id))
        except ValueError:
            raise MarketError(404, "MEMORY_NOT_FOUND", "Memory not found") from None
        row = conn.execute(
            "SELECT * FROM memory_document WHERE owner_id=%s AND id=%s AND invalid_at IS NULL",
            (owner, parsed_id),
        ).fetchone()
        if not row:
            raise MarketError(404, "MEMORY_NOT_FOUND", "Memory not found")
        return row

    @staticmethod
    def _profile(conn, owner: str):
        return conn.execute(
            "SELECT * FROM memory_document WHERE owner_id=%s AND kind='profile' AND status='confirmed' AND invalid_at IS NULL",
            (owner,),
        ).fetchone()

    @staticmethod
    def _profile_limit() -> int:
        return env_int("COPILOT_MEMORY_PROFILE_MAX_TOKENS", 800)

    def _check_profile_budget(self, content: str) -> None:
        if estimate_tokens(content) > self._profile_limit():
            raise MarketError(400, "MEMORY_PROFILE_BUDGET_EXCEEDED", "Profile exceeds its token budget")

    def search(
        self,
        owner: str = OWNER,
        *,
        query: str = "",
        kind: str | None = None,
        category: str | None = None,
        limit: int | None = None,
        include_historical: bool = False,
    ) -> dict:
        cleaned = (query or "").strip()
        if limit is None and not include_historical:
            limit = 10
        if not cleaned:
            with self.database.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM memory_document
                    WHERE owner_id=%s AND status='confirmed' AND (%s OR invalid_at IS NULL)
                      AND (%s::text IS NULL OR kind=%s)
                      AND (%s::text IS NULL OR category=%s)
                    ORDER BY CASE WHEN %s THEN valid_at END ASC, updated_at DESC, id DESC
                    LIMIT %s
                    """,
                    (owner, include_historical, kind, kind, category, category, include_historical, limit),
                ).fetchall()
            return {"items": [_public(row, search_result=True) for row in rows], "retrieval_mode": "recent", "reranked": False}

        has_vectors = False
        if self.embeddings is not None:
            with self.database.connect() as conn:
                has_vectors = bool(
                    conn.execute(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM memory_document
                            WHERE owner_id=%s AND status='confirmed' AND embedding IS NOT NULL
                              AND (%s OR invalid_at IS NULL)
                              AND (%s::text IS NULL OR kind=%s)
                              AND (%s::text IS NULL OR category=%s)
                        ) AS present
                        """,
                        (owner, include_historical, kind, kind, category, category),
                    ).fetchone()["present"]
                )

        query_vector = embed_literals(self.embeddings, [cleaned])[0] if has_vectors else None
        candidate_limit = max(limit * 3, 20) if limit is not None else None
        with self.database.connect() as conn:
            rows = conn.execute(
                HYBRID_SEARCH_SQL,
                {
                    "owner": owner,
                    "kind": kind,
                    "category": category,
                    "query": cleaned,
                    "historical": include_historical,
                    "grams": _cjk_grams(cleaned),
                    "vector": query_vector,
                    "pool": max(30, limit * 4) if limit is not None else None,
                    "limit": candidate_limit,
                },
            ).fetchall()

        reranked = False
        if limit is not None and self.reranker is not None and len(rows) > 1:
            documents = [_embed_text(row["title"], row["content"]) for row in rows]
            reranked_pairs = rerank_safely(self.reranker, cleaned, documents, limit)
            if reranked_pairs is not None:
                rows = [rows[idx] for idx, _ in reranked_pairs]
                reranked = True
            else:
                rows = rows[:limit]
        else:
            rows = rows[:limit]

        if include_historical:
            rows.sort(key=lambda row: row["valid_at"])
        return {
            "items": [_public(row, search_result=True) for row in rows],
            "retrieval_mode": "hybrid" if query_vector is not None else "fts_only",
            "reranked": reranked,
        }

    def _create(
        self,
        conn,
        owner: str,
        actor: str,
        data: dict,
        conversation: str | None = None,
        source=None,
        *,
        embedding: str | None = None,
    ) -> dict:
        kind = data.get("kind")
        if kind not in KINDS:
            raise MarketError(400, "INVALID_REQUEST", "Invalid memory kind")
        content = _text(data.get("content"))
        category = _meta(data.get("category"), "category", "general") or "general"
        title = _meta(data.get("title"), "title", "")
        fingerprint = _fingerprint(content)
        try:
            seq_ranges = _normalize_seq_ranges(data.get("seq_ranges")) if kind == "episode" else []
        except (TypeError, ValueError) as exc:
            raise MarketError(400, "INVALID_REQUEST", str(exc)) from None
        day = _parse_day_date(data.get("day_date"))
        if kind == "episode" and day is None:
            day = self.now_fn().astimezone(SHANGHAI).date()

        if kind == "profile":
            self._check_profile_budget(content)
            existing_profile = self._profile(conn, owner)
            if existing_profile is not None:
                if existing_profile["content_hash"] == fingerprint and existing_profile["title"] == title:
                    return existing_profile
                return self._update(
                    conn, owner, actor, existing_profile["id"],
                    {"content": content, "title": title or existing_profile["title"], "category": category},
                    conversation=conversation, source=source,
                )

        existing = conn.execute(
            """
            SELECT * FROM memory_document
            WHERE owner_id=%s AND kind=%s AND content_hash=%s AND status='confirmed' AND invalid_at IS NULL
            ORDER BY updated_at DESC, id DESC LIMIT 1
            """,
            (owner, kind, fingerprint),
        ).fetchone()
        if existing is not None:
            return existing

        return conn.execute(
            """
            INSERT INTO memory_document
                (owner_id, kind, status, category, title, content, content_hash, day_date,
                 seq_ranges, embedding, source_conversation_id, source_entry_id, source_channel)
            VALUES (%s,%s,'confirmed',%s,%s,%s,%s,%s,%s,%s::vector,%s,%s,%s)
            RETURNING *
            """,
            (
                owner, kind, category, title, content, fingerprint, day,
                Jsonb(seq_ranges), embedding if kind == "episode" else None,
                conversation, source, actor,
            ),
        ).fetchone()

    def _update(
        self,
        conn,
        owner: str,
        actor: str,
        memory_id,
        data: dict,
        *,
        source=None,
        conversation: str | None = None,
        embedding: str | None = None,
        update_embedding: bool = False,
    ) -> dict:
        previous = self._get(conn, owner, memory_id)
        if data.get("expected_version") is not None:
            _check_version(previous["version"], data["expected_version"])
        content = _text(data.get("content"))
        title = _meta(data["title"], "title", "") if "title" in data and data["title"] is not None else previous["title"]
        category = (
            _meta(data["category"], "category", previous["category"]) or previous["category"]
            if "category" in data and data["category"] is not None
            else previous["category"]
        )
        if previous["kind"] == "profile":
            self._check_profile_budget(content)
        seq_ranges = previous["seq_ranges"]
        if previous["kind"] == "episode" and "seq_ranges" in data and data["seq_ranges"] is not None:
            try:
                seq_ranges = _normalize_seq_ranges(data["seq_ranges"])
            except (TypeError, ValueError) as exc:
                raise MarketError(400, "INVALID_REQUEST", str(exc)) from None

        # PATCH, undo and chat references share a stable document ID. Archive the
        # outgoing version under a fresh ID with the same boundary as its successor.
        boundary = conn.execute(
            """
            INSERT INTO memory_document
                (owner_id, kind, status, category, title, content, content_hash, day_date,
                 seq_ranges, embedding, source_conversation_id, source_entry_id, source_channel,
                 version, created_at, valid_at, invalid_at)
            SELECT owner_id, kind, status, category, title, content, content_hash, day_date,
                   seq_ranges, embedding, source_conversation_id, source_entry_id, source_channel,
                   version, created_at, valid_at, clock_timestamp()
            FROM memory_document WHERE id=%s AND invalid_at IS NULL
            RETURNING invalid_at
            """,
            (previous["id"],),
        ).fetchone()["invalid_at"]
        return conn.execute(
            """
            UPDATE memory_document
            SET valid_at=%s,
                prev_content=content,
                content=%s,
                content_hash=%s,
                title=%s,
                category=%s,
                seq_ranges=%s,
                embedding=%s::vector,
                source_channel=%s,
                source_entry_id=coalesce(%s, source_entry_id),
                source_conversation_id=coalesce(%s, source_conversation_id),
                version=version+1,
                updated_at=clock_timestamp()
            WHERE id=%s AND invalid_at IS NULL
            RETURNING *
            """,
            (
                boundary, content, _fingerprint(content), title, category, Jsonb(seq_ranges),
                embedding if (update_embedding and previous["kind"] == "episode") else None,
                actor, source, conversation, previous["id"],
            ),
        ).fetchone()

    def _delete(self, conn, owner: str, memory_id, data: dict) -> dict:
        previous = self._get(conn, owner, memory_id)
        if data.get("expected_version") is not None:
            _check_version(previous["version"], data["expected_version"])
        deleted = conn.execute(
            """
            UPDATE memory_document SET invalid_at=clock_timestamp(), updated_at=clock_timestamp()
            WHERE owner_id=%s AND id=%s AND invalid_at IS NULL RETURNING valid_at, invalid_at
            """,
            (owner, previous["id"]),
        ).fetchone()
        return {
            "id": str(previous["id"]),
            "kind": previous["kind"],
            "version": previous["version"],
            "status": "deleted",
            "valid_at": deleted["valid_at"].isoformat(),
            "invalid_at": deleted["invalid_at"].isoformat(),
        }

    def _precompute_episode_embedding(self, action: str, owner: str, memory_id, data: dict) -> tuple[str | None, bool]:
        if self.embeddings is None:
            return None, False
        if action == "create" and data.get("kind") == "episode":
            content = data.get("content")
            if isinstance(content, str) and content.strip() and "\x00" not in content and len(content) <= 12000:
                title = data.get("title") if isinstance(data.get("title"), str) else ""
                return embed_literals(self.embeddings, [_embed_text(title.strip(), content.strip())])[0], True
        elif action == "update" and memory_id is not None:
            content = data.get("content")
            if isinstance(content, str) and content.strip() and "\x00" not in content and len(content) <= 12000:
                try:
                    parsed_id = UUID(str(memory_id))
                except ValueError:
                    return None, False
                with self.database.connect() as conn:
                    existing = conn.execute(
                        "SELECT kind, title FROM memory_document WHERE owner_id=%s AND id=%s AND invalid_at IS NULL",
                        (owner, parsed_id),
                    ).fetchone()
                if existing and existing["kind"] == "episode":
                    title = data["title"].strip() if isinstance(data.get("title"), str) else existing["title"]
                    return embed_literals(self.embeddings, [_embed_text(title, content.strip())])[0], True
        return None, False

    def write(self, action: str, data: dict, *, memory_id=None, key=None, context=None, owner: str = OWNER) -> dict:
        if action == "forget":
            action = "delete"
        if action not in {"create", "update", "delete"}:
            raise MarketError(400, "INVALID_REQUEST", "Unknown memory action")
        actor = "agent" if context else "user"
        owner = context.owner_id if context else owner
        scope = f"copilot:memory:{owner}:{actor}"
        if context:
            if not context.tool_call_id:
                raise MarketError(400, "INVALID_REQUEST", "Missing server-bound tool call")
            key = _json([context.conversation_id, context.turn_id, context.tool_call_id])
        request_hash = _digest(_json([action, memory_id, data]))
        embedding, update_embedding = self._precompute_episode_embedding(action, owner, memory_id, data)
        with self.database.connect() as conn:
            self.lock(conn, owner)
            if context:
                from .runs import check_context
                check_context(conn, context)
            if key:
                cache_key = f"idem:{scope}:{key}"
                receipt = conn.execute(
                    """
                    SELECT value_json FROM kv_cache
                    WHERE key=%s AND (expires_at IS NULL OR expires_at > clock_timestamp())
                    """,
                    (cache_key,),
                ).fetchone()
                if receipt:
                    saved = receipt["value_json"] or {}
                    if saved.get("request_hash") != request_hash:
                        raise MarketError(409, "IDEMPOTENCY_CONFLICT", "Idempotency key reused with a different request")
                    return saved.get("response_body")
            conversation = context.conversation_id if context else None
            source = None
            if context and action != "delete":
                source_row = conn.execute(
                    """
                    SELECT id FROM chat_entry
                    WHERE conversation_id=%s AND turn_id=%s AND entry_type='user_message'
                    ORDER BY seq LIMIT 1
                    """,
                    (conversation, context.turn_id),
                ).fetchone()
                source = source_row["id"] if source_row else None
            if action == "create":
                result = _public(self._create(
                    conn, owner, actor, data, conversation, source, embedding=embedding,
                ))
            elif action == "update":
                result = _public(self._update(
                    conn, owner, actor, memory_id, data,
                    source=source, conversation=conversation if source else None,
                    embedding=embedding, update_embedding=update_embedding,
                ))
            else:
                result = self._delete(conn, owner, memory_id, data)
            if key:
                conn.execute(
                    """
                    INSERT INTO kv_cache (key, value_json, expires_at, updated_at)
                    VALUES (%s, %s, clock_timestamp() + interval '24 hours', clock_timestamp())
                    ON CONFLICT (key) DO UPDATE
                    SET value_json = EXCLUDED.value_json,
                        expires_at = EXCLUDED.expires_at,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (f"idem:{scope}:{key}", Jsonb({"request_hash": request_hash, "response_body": result})),
                )
            return result

    def undo(self, memory_id, owner: str = OWNER, *, key=None) -> dict:
        scope = f"copilot:memory:{owner}:undo"
        request_hash = _digest(_json(["undo", memory_id]))
        restored_embedding = None
        update_embedding = False
        if self.embeddings is not None:
            try:
                parsed_id = UUID(str(memory_id))
            except ValueError:
                parsed_id = None
            if parsed_id is not None:
                with self.database.connect() as conn:
                    existing = conn.execute(
                        "SELECT kind, title, prev_content FROM memory_document WHERE owner_id=%s AND id=%s AND invalid_at IS NULL",
                        (owner, parsed_id),
                    ).fetchone()
                if existing and existing["kind"] == "episode" and existing["prev_content"] is not None:
                    restored_embedding = embed_literals(
                        self.embeddings, [_embed_text(existing["title"], existing["prev_content"])]
                    )[0]
                    update_embedding = True

        with self.database.connect() as conn:
            self.lock(conn, owner)
            if key:
                cache_key = f"idem:{scope}:{key}"
                receipt = conn.execute(
                    """
                    SELECT value_json FROM kv_cache
                    WHERE key=%s AND (expires_at IS NULL OR expires_at > clock_timestamp())
                    """,
                    (cache_key,),
                ).fetchone()
                if receipt:
                    saved = receipt["value_json"] or {}
                    if saved.get("request_hash") != request_hash:
                        raise MarketError(409, "IDEMPOTENCY_CONFLICT", "Idempotency key reused with a different request")
                    return saved.get("response_body")
            previous = self._get(conn, owner, memory_id)
            if previous["prev_content"] is None:
                raise MarketError(409, "NOTHING_TO_UNDO", "Memory has no previous version to restore")
            row = self._update(
                conn, owner, "user", memory_id, {"content": previous["prev_content"]},
                embedding=restored_embedding, update_embedding=update_embedding,
            )
            result = _public(row)
            if key:
                conn.execute(
                    """
                    INSERT INTO kv_cache (key, value_json, expires_at, updated_at)
                    VALUES (%s, %s, clock_timestamp() + interval '24 hours', clock_timestamp())
                    ON CONFLICT (key) DO UPDATE
                    SET value_json = EXCLUDED.value_json,
                        expires_at = EXCLUDED.expires_at,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (f"idem:{scope}:{key}", Jsonb({"request_hash": request_hash, "response_body": result})),
                )
            return result

    def active_memory_context(
        self,
        conn,
        owner: str = OWNER,
        *,
        conversation: str | None = None,
        include_goals: bool = False,
    ) -> dict | None:
        rows = conn.execute(
            """
            SELECT id, kind, title, content, version FROM memory_document
            WHERE owner_id=%s AND status='confirmed' AND invalid_at IS NULL AND kind IN ('profile', 'core')
            ORDER BY updated_at DESC, id DESC
            """,
            (owner,),
        ).fetchall()
        profile, core, omitted = None, [], 0
        for row in rows:
            item = {"memory_id": str(row["id"]), "version": row["version"], "content": row["content"]}
            if row["title"]:
                item["title"] = row["title"]
            if row["kind"] == "profile":
                if estimate_tokens(item["content"]) <= self._profile_limit():
                    profile = item
            elif (
                estimate_tokens(item) <= env_int("COPILOT_MEMORY_CORE_ITEM_MAX_TOKENS", 200)
                and estimate_tokens([*core, item]) <= env_int("COPILOT_MEMORY_CORE_MAX_TOKENS", 1500)
            ):
                core.append(item)
            else:
                omitted += 1

        goals_payload: dict = {}
        if include_goals and conversation is not None:
            from .goals import freeze, lock
            lock(conn, owner)
            goals_payload = freeze(conn, owner, conversation)

        if not (
            profile
            or core
            or omitted
            or goals_payload.get("active_goals")
            or goals_payload.get("omitted_goal_count")
        ):
            return None
        return {
            "profile": profile,
            "core_items": core,
            "omitted_core_count": omitted,
            **goals_payload,
            "token_count": estimate_tokens([profile, core]),
        }

    def protected_artifact_ids(self) -> set[str]:
        with self.database.connect() as conn:
            rows = conn.execute(
                "SELECT content, title FROM memory_document WHERE status='confirmed' AND invalid_at IS NULL"
            ).fetchall()
        return {
            match
            for row in rows
            for field in ("content", "title")
            for match in ARTIFACT_ID.findall(row[field] or "")
        }

    @staticmethod
    def _cursor(conn, conversation: str) -> dict:
        key = _cursor_key(conversation)
        default = _default_cursor(conversation)
        conn.execute(
            "INSERT INTO kv_cache (key, value_json) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING",
            (key, Jsonb(default)),
        )
        row = conn.execute("SELECT value_json FROM kv_cache WHERE key=%s", (key,)).fetchone()
        value = dict(default)
        if row and isinstance(row["value_json"], dict):
            value.update(row["value_json"])
        return value

    def get_handoff_draft(self, conn, conversation: str) -> dict:
        draft = self._cursor(conn, conversation).get("handoff_draft_json")
        return draft if isinstance(draft, dict) else {}

    @staticmethod
    def _cas_cursor(conn, conversation: str, expected_seq: int, expected_version: int, new_state: dict) -> bool:
        updated = conn.execute(
            """
            UPDATE kv_cache
            SET value_json=%s, updated_at=clock_timestamp()
            WHERE key=%s
              AND (value_json->>'last_processed_seq')::bigint=%s
              AND (value_json->>'cursor_version')::int=%s
            """,
            (Jsonb(new_state), _cursor_key(conversation), expected_seq, expected_version),
        )
        return updated.rowcount > 0

    def dreaming(self, conversation: str, *, force: bool = False, trigger: bool = False) -> dict:
        cooldown = f"cooldown:dreaming:{conversation}"
        lock = self.locks.lock(
            f"lock:dreaming:{conversation}",
            timeout=env_int("COPILOT_DREAMING_LOCK_TTL_SECONDS", 120),
        )
        if not lock.acquire(blocking=False):
            return {"status": "busy"}
        try:
            if not force and self.cache.exists(cooldown):
                return {"status": "cooldown"}
            with self.database.connect() as conn:
                self.lock(conn)
                ChatEntryStore._lock(conn, conversation)
                cursor = self._cursor(conn, conversation)
                epoch, epoch_rows = ChatEntryStore._epoch(conn, conversation)
                epoch_rows = _dialogue(epoch_rows)
                epoch_seq = epoch["seq"] if epoch else 0
                rows = conn.execute(
                    """
                    SELECT id, seq, turn_id, entry_type, content, created_at FROM chat_entry
                    WHERE conversation_id=%s AND seq>%s
                      AND payload_json->>'kind' IS DISTINCT FROM 'research_callback'
                    ORDER BY seq
                    """,
                    (conversation, cursor["last_processed_seq"]),
                ).fetchall()
                existing_memories = conn.execute(
                    """
                    SELECT id, kind, category, title, content, version FROM memory_document
                    WHERE owner_id=%s AND status='confirmed' AND invalid_at IS NULL AND kind IN ('profile', 'core')
                    ORDER BY kind, updated_at DESC, id DESC
                    """,
                    (OWNER,),
                ).fetchall()

            open_turns: set[str] = set()
            boundary = 0
            for index, row in enumerate(rows, 1):
                if row["entry_type"] == "user_message":
                    open_turns.add(row["turn_id"])
                elif row["entry_type"] in {"assistant_final", "turn_failed"} and row["turn_id"] in open_turns:
                    open_turns.remove(row["turn_id"])
                if not open_turns:
                    boundary = index
            rows = rows[:boundary]
            closed_count = sum(row["entry_type"] == "user_message" for row in rows)
            if not closed_count:
                return {"status": "idle"}

            prior = cursor.get("handoff_draft_json")
            if not isinstance(prior, dict) or prior.get("epoch_seq") != epoch_seq:
                prior = {}

            min_turns = env_int("COPILOT_DREAMING_MIN_NEW_TURNS", 4)
            idle_minutes = env_float("COPILOT_DREAMING_IDLE_MINUTES", 30.0, minimum=0.0)
            ratio = env_float("COPILOT_DREAMING_TRIGGER_RATIO", 0.75, minimum=0.01, maximum=1.0)
            now = self.now_fn()
            idle_elapsed = (now - rows[-1]["created_at"]).total_seconds() / 60.0
            near_limit = estimate_tokens([row["content"] for row in epoch_rows]) >= (
                env_int("COPILOT_EPOCH_MAX_TOKENS", 60000) * ratio
            )
            idle_ready = closed_count >= min_turns and idle_elapsed >= idle_minutes
            prewarm_ready = near_limit and not bool(prior.get("near_limit_prewarmed"))
            if not force and not (idle_ready or prewarm_ready):
                return {"status": "idle"}

            visible = [
                {
                    "id": str(row["id"]),
                    "seq": row["seq"],
                    "role": row["entry_type"],
                    "day_date": row["created_at"].astimezone(SHANGHAI).date().isoformat(),
                    "content": row["content"],
                }
                for row in rows
                if row["entry_type"] in {"user_message", "assistant_final"}
            ]
            existing_versions = {str(mem["id"]): mem["version"] for mem in existing_memories}
            existing_profile = next(
                ((str(mem["id"]), mem["version"]) for mem in existing_memories if mem["kind"] == "profile"),
                None,
            )
            existing_payload = [
                {
                    "id": str(mem["id"]),
                    "kind": mem["kind"],
                    "category": mem["category"],
                    "title": mem["title"],
                    "content": mem["content"],
                }
                for mem in existing_memories
            ]
            try:
                result = (
                    self.dreaming_llm({
                        "prior_handoff_draft": prior,
                        "existing_memories": existing_payload,
                        "turns": visible,
                        "epoch_seq": epoch_seq,
                    })
                    if visible
                    else {"handoff_draft": prior.get("summary", ""), "profile_core_ops": [], "episodes": []}
                )
                summary, profile_core_ops, episodes = self._parse_dream_output(result, visible)
            except Exception as exc:
                logger.debug("Dreaming LLM or validation failed", exc_info=True)
                return self._dream_failure(conversation, cursor, cooldown, type(exc).__name__)

            episode_vectors = (
                embed_literals(self.embeddings, [_embed_text(ep["title"], ep["content"]) for ep in episodes])
                if episodes and self.embeddings is not None
                else [None] * len(episodes)
            )

            epoch_rows_new = [row for row in rows if row["seq"] > epoch_seq]
            draft = prior
            if epoch_rows_new:
                draft = {
                    "epoch_seq": epoch_seq,
                    "source_seq_start": prior.get("source_seq_start", epoch_seq + 1),
                    "source_seq_end": epoch_rows_new[-1]["seq"],
                    "summary": summary,
                    "version": prior.get("version", 0) + 1,
                    "near_limit_prewarmed": bool(near_limit or prior.get("near_limit_prewarmed")),
                    "generated_at": self.now_fn().astimezone(UTC).isoformat(),
                }

            with self.database.connect() as conn:
                self.lock(conn)
                ChatEntryStore._lock(conn, conversation)
                current_epoch = conn.execute(
                    """
                    SELECT coalesce(max(seq), 0) AS seq FROM chat_entry
                    WHERE conversation_id=%s AND entry_type='handoff'
                    """,
                    (conversation,),
                ).fetchone()["seq"]
                if current_epoch != epoch_seq:
                    return {"status": "stale"}
                if self._has_memory_conflict(conn, existing_versions, existing_profile, profile_core_ops):
                    return {"status": "stale"}
                new_cursor = {
                    "conversation_id": conversation,
                    "last_processed_seq": rows[-1]["seq"],
                    "cursor_version": cursor["cursor_version"] + 1,
                    "handoff_draft_json": draft,
                    "last_run_status": "ok",
                    "last_error": None,
                    "consecutive_failures": 0,
                }
                if not self._cas_cursor(conn, conversation, cursor["last_processed_seq"], cursor["cursor_version"], new_cursor):
                    return {"status": "stale"}

                for op in profile_core_ops:
                    self._apply_profile_core_op(conn, op, conversation)

                for ep, vector in zip(episodes, episode_vectors, strict=True):
                    self._create(
                        conn,
                        OWNER,
                        "dreaming",
                        {
                            "kind": "episode",
                            "title": ep["title"],
                            "content": ep["content"],
                            "category": ep["category"],
                            "seq_ranges": ep["seq_ranges"],
                            "day_date": ep["day_date"],
                        },
                        conversation,
                        embedding=vector,
                    )
                self.cache.delete(cooldown)
            return {"status": "ok", "last_processed_seq": rows[-1]["seq"]}
        finally:
            try:
                lock.release()
            except LocalLockNotOwnedError:
                pass

    @staticmethod
    def _has_memory_conflict(
        conn,
        existing_versions: dict[str, int],
        existing_profile: tuple[str, int] | None,
        profile_core_ops: list[dict],
    ) -> bool:
        if not profile_core_ops:
            return False
        current_rows = conn.execute(
            """
            SELECT id, kind, version FROM memory_document
            WHERE owner_id=%s AND status='confirmed' AND invalid_at IS NULL AND kind IN ('profile', 'core')
            """,
            (OWNER,),
        ).fetchall()
        current_versions = {str(row["id"]): row["version"] for row in current_rows}
        current_profile = next(
            ((str(row["id"]), row["version"]) for row in current_rows if row["kind"] == "profile"),
            None,
        )
        # Abort if any memory read into the Dreaming snapshot changed or was removed concurrently.
        if any(current_versions.get(mid) != ver for mid, ver in existing_versions.items()):
            return True
        for op in profile_core_ops:
            action = op["op"]
            if action in {"update", "delete"}:
                mid = op["memory_id"]
                if mid not in existing_versions and mid in current_versions:
                    return True
            touches_profile = op.get("kind") == "profile" or (
                action in {"update", "delete"}
                and existing_profile is not None
                and op["memory_id"] == existing_profile[0]
            )
            if touches_profile and current_profile != existing_profile:
                return True
        return False

    def _apply_profile_core_op(self, conn, op: dict, conversation: str) -> None:
        action = op["op"]
        if action == "add":
            self._create(
                conn,
                OWNER,
                "dreaming",
                {
                    "kind": op["kind"],
                    "title": op["title"],
                    "content": op["content"],
                    "category": op["category"],
                },
                conversation,
            )
            return

        target_id = UUID(op["memory_id"])
        existing = conn.execute(
            "SELECT * FROM memory_document WHERE owner_id=%s AND id=%s AND invalid_at IS NULL AND kind IN ('profile', 'core')",
            (OWNER, target_id),
        ).fetchone()
        if existing is None:
            return
        if action == "delete":
            self._delete(conn, OWNER, target_id, {})
        elif action == "update":
            update_data = {"content": op["content"]}
            if op.get("title") is not None:
                update_data["title"] = op["title"]
            if op.get("category") is not None:
                update_data["category"] = op["category"]
            self._update(conn, OWNER, "dreaming", target_id, update_data, conversation=conversation)

    @staticmethod
    def _parse_dream_output(result, visible: list[dict]) -> tuple[str, list[dict], list[dict]]:
        if not isinstance(result, dict):
            raise TypeError("Dreaming output must be a JSON object")

        raw_draft = result.get("handoff_draft")
        if isinstance(raw_draft, dict):
            raw_summary = raw_draft.get("summary")
        elif isinstance(raw_draft, str):
            raw_summary = raw_draft
        elif isinstance(result.get("summary"), str):
            raw_summary = result["summary"]
        else:
            raw_summary = None
        if not isinstance(raw_summary, str):
            raise TypeError("Invalid Dreaming handoff_draft")
        summary_max_chars = env_int("COPILOT_HANDOFF_SUMMARY_MAX_CHARS", 2400)
        summary = _clip_text(raw_summary.strip(), summary_max_chars)

        raw_ops = result.get("profile_core_ops", [])
        if not isinstance(raw_ops, list) or len(raw_ops) > 30:
            raise ValueError("Invalid Dreaming profile_core_ops")
        ops: list[dict] = []
        for item in raw_ops:
            if not isinstance(item, dict):
                raise TypeError("Invalid profile_core_op item")
            action = item.get("op")
            if action not in {"add", "update", "delete"}:
                raise ValueError(f"Unsupported profile_core_op action: {action!r}")
            if action == "add":
                kind = item.get("kind")
                if kind not in {"profile", "core"}:
                    raise ValueError(f"Invalid profile_core_op kind: {kind!r}")
                content = _text(item.get("content"))
                title = _meta(item.get("title"), "title", "")
                category = _meta(item.get("category"), "category", "general") or "general"
                ops.append({"op": "add", "kind": kind, "title": title, "content": content, "category": category})
            elif action == "update":
                memory_id = str(UUID(str(item.get("memory_id"))))
                kind = item.get("kind")
                if kind is not None and kind not in {"profile", "core"}:
                    raise ValueError(f"Invalid profile_core_op kind: {kind!r}")
                content = _text(item.get("content"))
                title = _meta(item["title"], "title", "") if "title" in item and item["title"] is not None else None
                category = (
                    _meta(item["category"], "category", "general")
                    if "category" in item and item["category"] is not None
                    else None
                )
                ops.append({
                    "op": "update", "memory_id": memory_id, "kind": kind,
                    "title": title, "content": content, "category": category,
                })
            else:
                memory_id = str(UUID(str(item.get("memory_id"))))
                ops.append({"op": "delete", "memory_id": memory_id})

        raw_episodes = result.get("episodes", [])
        if not isinstance(raw_episodes, list) or len(raw_episodes) > 20:
            raise ValueError("Invalid Dreaming episodes")
        seq_to_day = {row["seq"]: row["day_date"] for row in visible}
        default_day = date.fromisoformat(visible[-1]["day_date"]) if visible else None
        episodes: list[dict] = []
        for item in raw_episodes:
            if not isinstance(item, dict):
                raise TypeError("Invalid Dreaming episode item")
            content = _text(item.get("content"))
            title = _meta(item.get("title"), "title", "")
            category = _meta(item.get("category"), "category", "episode") or "episode"
            seq_ranges = _normalize_seq_ranges(item.get("seq_ranges"), seq_to_day=seq_to_day)
            inferred_day = None
            if seq_ranges:
                first_start, first_end = seq_ranges[0]
                for seq, day_str in sorted(seq_to_day.items()):
                    if first_start <= seq <= first_end:
                        inferred_day = date.fromisoformat(day_str)
                        break
            day_date = _parse_day_date(item.get("day_date")) or inferred_day or default_day
            episodes.append({
                "title": title,
                "content": content,
                "category": category,
                "seq_ranges": seq_ranges,
                "day_date": day_date,
            })

        return summary, ops, episodes

    def _dream_failure(self, conversation: str, cursor: dict, cooldown: str, error: str) -> dict:
        with self.database.connect() as conn:
            self.lock(conn)
            failures = cursor["consecutive_failures"] + 1
            new_cursor = {
                **cursor,
                "cursor_version": cursor["cursor_version"] + 1,
                "consecutive_failures": failures,
                "last_run_status": "failed",
                "last_error": error,
            }
            if not self._cas_cursor(conn, conversation, cursor["last_processed_seq"], cursor["cursor_version"], new_cursor):
                return {"status": "stale"}
            maximum = env_int("COPILOT_DREAMING_MAX_BACKOFF_SECONDS", 3600)
            base = env_int("COPILOT_DREAMING_RETRY_COOLDOWN_SECONDS", 300)
            delay = min(maximum, base << min(failures - 1, maximum.bit_length()))
            self.cache.set(cooldown, "1", ex=delay)
        return {"status": "failed", "retry_after_seconds": delay}
