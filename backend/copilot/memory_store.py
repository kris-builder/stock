"""Transactional personal memory and incremental conversation consolidation."""
import hashlib
import json
import logging
import os
import re
from datetime import UTC, datetime
from uuid import UUID

from psycopg.types.json import Jsonb
from redis.exceptions import LockNotOwnedError

from backend.copilot.models import MarketError

from .artifacts import ARTIFACT_ID
from .chat_store import (
    ChatEntryStore,
    _clip_text,
    _dialogue,
    _json,
    env_int,
    estimate_tokens,
)
from .market import SHANGHAI

OWNER = "default"
LOW_RISK = {"communication_style", "format_preference", "workflow_preference"}
SENSITIVE = re.compile(
    r"password|passport|identity|salary|income|leverage|margin|portfolio|position|risk|"
    r"银行|身份证|密码|收入|工资|资产|资金|亏损|杠杆|持仓|仓位|风控|风险|账户", re.IGNORECASE,
)
KINDS = {"profile", "core", "daily"}


def _digest(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _fingerprint(content):
    return _digest(" ".join(content.split()).casefold())


def _redaction_phrases(contents):
    return [value for value in contents if len(value.strip()) >= 4]


def _text(content):
    if not isinstance(content, str) or not content.strip() or "\x00" in content or len(content) > 12000:
        raise MarketError(400, "INVALID_REQUEST", "Provide non-empty memory content up to 12000 characters")
    return content.strip()


def _public(row):
    return json.loads(json.dumps({k: v for k, v in row.items() if k not in {
        "fts_tsv", "owner_id", "source_conversation_id", "content_hash",
    }}, default=str))


def _check_version(actual, expected):
    if type(expected) is not int or actual != expected:
        raise MarketError(409, "VERSION_CONFLICT", "Memory version changed or expected version is missing")


class MemoryStore:
    def __init__(self, database, cache_redis, lock_redis, dreaming_llm):
        self.database = database
        self.cache_redis = cache_redis
        self.lock_redis = lock_redis
        self.dreaming_llm = dreaming_llm

    @staticmethod
    def lock(conn, owner=OWNER):
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('copilot:memory:' || %s, 0))", (owner,))

    @staticmethod
    def _get(conn, owner, memory_id):
        try:
            memory_id = UUID(str(memory_id))
        except ValueError:
            raise MarketError(404, "MEMORY_NOT_FOUND", "Memory not found") from None
        row = conn.execute("SELECT * FROM memory_document WHERE owner_id=%s AND id=%s",
                           (owner, memory_id)).fetchone()
        if not row:
            raise MarketError(404, "MEMORY_NOT_FOUND", "Memory not found")
        return row

    def search(self, owner=OWNER, *, query="", kind=None, category=None, limit=10, include_candidates=False):
        with self.database.connect() as conn:
            _, sources, hashes, contents = self.revoked(conn, owner)
            rows = conn.execute("""
                SELECT * FROM memory_document
                WHERE owner_id=%s AND status=ANY(%s)
                  AND (source_entry_id IS NULL OR source_entry_id <> ALL(%s::uuid[]))
                  AND content_hash <> ALL(%s::text[])
                  AND NOT EXISTS (SELECT FROM unnest(%s::text[]) AS revoked(phrase)
                      WHERE strpos(lower(title || ' ' || content), lower(phrase)) > 0)
                  AND (%s::text IS NULL OR kind=%s)
                  AND (%s::text IS NULL OR category=%s)
                  AND (%s = '' OR fts_tsv @@ plainto_tsquery('simple', %s)
                       OR strpos(lower(title || ' ' || content), lower(%s)) > 0)
                ORDER BY updated_at DESC, id DESC LIMIT %s
                """, (owner, ["confirmed", "candidate"] if include_candidates else ["confirmed"],
                      list(sources), list(hashes), _redaction_phrases(contents), kind, kind, category, category,
                      query, query, query, limit)).fetchall()
        return {"items": [_public(row) for row in rows]}

    @staticmethod
    def _profile(conn, owner):
        return conn.execute("""
            SELECT * FROM memory_document WHERE owner_id=%s AND kind='profile' AND status='confirmed'
            """, (owner,)).fetchone()

    @staticmethod
    def _profile_limit():
        return env_int("COPILOT_MEMORY_PROFILE_MAX_TOKENS", 800)

    def merge_preview(self, memory_id, owner=OWNER):
        with self.database.connect() as conn:
            self.lock(conn, owner)
            candidate = self._get(conn, owner, memory_id)
            if candidate["kind"] != "profile" or candidate["status"] != "candidate":
                raise MarketError(409, "INVALID_MEMORY_STATE", "Expected a profile candidate")
            base = (self._base(conn, owner, candidate) if candidate["base_memory_id"]
                    else self._profile(conn, owner))
            content = "\n\n".join([base["content"], candidate["content"]]) if base else candidate["content"]
            tokens = estimate_tokens(content)
            return {"content": content, "expected_version": candidate["version"],
                    "base_profile_id": str(base["id"]) if base else None,
                    "base_version": base["version"] if base else 0,
                    "token_count": tokens, "over_budget": tokens > self._profile_limit()}

    @staticmethod
    def _revision(conn, row, previous, action, actor, reason=""):
        conn.execute("""
            INSERT INTO memory_revision
                (memory_id, version, action, actor, prev_status, new_status, prev_content,
                 new_content, reason, source_entry_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (row["id"], row["version"], action, actor, previous and previous["status"], row["status"],
                  previous and previous["content"], row["content"], reason, row["source_entry_id"]))

    @staticmethod
    def revoked(conn, owner=OWNER):
        rows = conn.execute("""
            SELECT d.id, d.source_entry_id, d.content, d.content_hash,
                   r.prev_content, r.source_entry_id AS revision_source
            FROM memory_document d LEFT JOIN memory_revision r ON r.memory_id=d.id
            WHERE d.owner_id=%s AND d.status='forgotten'
            """, (owner,)).fetchall()
        ids, sources, hashes, contents = set(), set(), set(), set()
        for row in rows:
            ids.add(str(row["id"]))
            sources.update(str(value) for value in (row["source_entry_id"], row["revision_source"]) if value)
            contents.update(value for value in (row["content"], row["prev_content"]) if value)
            hashes.add(row["content_hash"])
        return ids, sources, hashes | {_fingerprint(value) for value in contents}, contents

    @staticmethod
    def redact(text, contents):
        for value in sorted(_redaction_phrases(contents), key=lambda value: (-len(value), value)):
            text = re.sub(re.escape(value), "[forgotten]", text, flags=re.IGNORECASE)
        return text

    def _create(self, conn, owner, actor, data, conversation=None, source=None, statement=None, *, base=None):
        kind, content = data.get("kind"), _text(data.get("content"))
        category, title = data.get("category", "general"), data.get("title", "")
        if kind not in KINDS or any(not isinstance(x, str) or len(x) > 120 or "\x00" in x
                                    for x in (category, title)):
            raise MarketError(400, "INVALID_REQUEST", "Invalid memory metadata")
        _, revoked_sources, hashes, revoked_texts = self.revoked(conn, owner)
        fingerprint = _fingerprint(content)
        if ((source and str(source) in revoked_sources) or fingerprint in hashes
                or self.redact(content, revoked_texts) != content
                or self.redact(title, revoked_texts) != title):
            raise MarketError(409, "MEMORY_REVOKED", "Memory source or content was forgotten")
        existing = conn.execute("""
            SELECT * FROM memory_document WHERE owner_id=%s AND content_hash=%s
              AND kind=%s AND status IN ('confirmed','candidate')
            ORDER BY (status='confirmed') DESC, created_at LIMIT 1
            """, (owner, fingerprint, kind)).fetchone()
        if existing:
            if base:
                raise MarketError(409, "MEMORY_DUPLICATE", "Matching memory already exists")
            return existing
        safe = (
            not base and actor == "agent" and source is not None and data.get("basis") == "explicit_user_statement"
            and kind in {"core", "daily"} and category in LOW_RISK
            and not SENSITIVE.search(" ".join((content, title, statement or "")))
        )
        status = "confirmed" if safe else "candidate"
        if actor == "user":
            if kind == "profile":
                self._check_profile_budget(content)
            if kind != "profile" or self._profile(conn, owner) is None:
                status = "confirmed"
        day = datetime.now(SHANGHAI).date() if kind == "daily" else None
        if base:
            day = base["day_date"]
        row = conn.execute("""
            INSERT INTO memory_document
                (owner_id, kind, status, category, title, content, content_hash, day_date,
                 source_conversation_id, source_entry_id, source_channel, base_memory_id, base_version)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
            """, (owner, kind, status, category, title, content, fingerprint, day, conversation, source,
                  actor, base and base["id"], base and base["version"])).fetchone()
        self._revision(conn, row, None, "create", actor)
        return row

    def _check_profile_budget(self, content):
        if estimate_tokens(content) > self._profile_limit():
            raise MarketError(400, "MEMORY_PROFILE_BUDGET_EXCEEDED", "Profile exceeds its token budget")

    def _retire(self, conn, previous, action, actor, reason=""):
        status = {"apply": "applied", "reject": "rejected"}[action]
        row = conn.execute("""
            UPDATE memory_document SET status=%s, version=version+1, updated_at=clock_timestamp()
            WHERE id=%s RETURNING *
            """, (status, previous["id"])).fetchone()
        self._revision(conn, row, previous, action, actor, reason)
        return row

    def _base(self, conn, owner, candidate):
        base = self._get(conn, owner, candidate["base_memory_id"])
        if base["status"] == "forgotten":
            raise MarketError(409, "MEMORY_REVOKED", "Memory was forgotten")
        _check_version(base["version"], candidate["base_version"])
        if base["status"] != "confirmed" or base["kind"] != candidate["kind"]:
            raise MarketError(409, "INVALID_MEMORY_STATE", "Expected confirmed base")
        return base

    def _update(self, conn, owner, actor, action, memory_id, data, *, source=None, conversation=None):
        previous = self._get(conn, owner, memory_id)
        status, content = previous["status"], previous["content"]
        if status == "forgotten" and action != "reject":
            raise MarketError(409, "MEMORY_REVOKED", "Memory was forgotten")
        if (status not in {"candidate", "confirmed"}
                or (action in {"confirm", "reject"} and status != "candidate")
                or (actor == "agent" and action == "update" and status != "confirmed")):
            raise MarketError(409, "INVALID_MEMORY_STATE", "Invalid memory state")
        _check_version(previous["version"], data.get("expected_version"))
        version = previous["version"] + 1
        amendment = None
        if action == "reject":
            return self._retire(conn, previous, action, actor)
        if action == "forget":
            status = "forgotten"
        elif action == "update":
            content = _text(data.get("content"))
            if actor == "agent":
                return self._create(conn, owner, actor, {**previous, "content": content},
                                    conversation, source, base=previous)
        elif action == "confirm":
            status = "confirmed"
            if previous["base_memory_id"]:
                amendment = previous
                previous = self._base(conn, owner, amendment)
                if data.get("expected_base_version") is not None:
                    _check_version(previous["version"], data["expected_base_version"])
                version = previous["version"] + 1
                content = _text(data.get("final_content") or amendment["content"])
                source = amendment["source_entry_id"]
                conversation = amendment["source_conversation_id"]
            elif previous["kind"] == "profile":
                base = self._profile(conn, owner)
                _check_version(base["version"] if base else 0, data.get("expected_base_version"))
                content = _text(data.get("final_content"))
                if base:
                    version = max(version, base["version"] + 1)
                    self._retire(conn, base, "apply", actor, "Replaced by confirmed profile")
        else:
            raise MarketError(400, "INVALID_REQUEST", "Unknown memory action")
        if action != "forget":
            if previous["kind"] == "profile":
                self._check_profile_budget(content)
            _, sources, hashes, revoked_texts = self.revoked(conn, owner)
            if (str(previous["source_entry_id"]) in sources or str(source) in sources
                    or _fingerprint(content) in hashes
                    or self.redact(content, revoked_texts) != content):
                raise MarketError(409, "MEMORY_REVOKED", "Memory content was forgotten")
        row = conn.execute("""
            UPDATE memory_document SET status=%s, content=%s, content_hash=%s, version=%s,
                updated_at=clock_timestamp(), source_entry_id=coalesce(%s, source_entry_id),
                source_conversation_id=coalesce(%s, source_conversation_id),
                forgotten_at=CASE WHEN %s='forgotten' THEN clock_timestamp() END
            WHERE id=%s RETURNING *
            """, (status, content, _fingerprint(content), version, source, conversation, status,
                  previous["id"])).fetchone()
        self._revision(conn, row, previous, action, actor)
        if amendment:
            self._retire(conn, amendment, "apply", actor)
        if action == "forget":
            for pending in conn.execute("""
                SELECT * FROM memory_document WHERE owner_id=%s AND base_memory_id=%s AND status='candidate'
                """, (owner, row["id"])).fetchall():
                self._retire(conn, pending, "reject", actor, "Base memory forgotten")
            # Owner-scoped writes and Dreaming CAS share the advisory lock.
            conn.execute("""
                UPDATE memory_consolidation_cursor SET handoff_draft_json='{}',
                       cursor_version=cursor_version+1
                WHERE conversation_id=%s OR conversation_id IN (
                    SELECT conversation_id FROM epoch_memory_snapshot WHERE owner_id=%s
                )
                """, (previous["source_conversation_id"], owner))
        return row

    def write(self, action, data, *, memory_id=None, key=None, context=None, owner=OWNER):
        actor = "agent" if context else "user"
        owner = context.owner_id if context else owner
        scope = f"copilot:memory:{owner}:{actor}"
        if context:
            if not context.tool_call_id:
                raise MarketError(400, "INVALID_REQUEST", "Missing server-bound tool call")
            key = _json([context.conversation_id, context.turn_id, context.tool_call_id])
        request_hash = _digest(_json([action, memory_id, data]))
        with self.database.connect() as conn:
            self.lock(conn, owner)
            if context:
                from .runs import check_context
                check_context(conn, context)
            if key:
                receipt = conn.execute("""
                    SELECT request_hash, response_body FROM operation_receipt
                    WHERE actor_scope=%s AND idempotency_key=%s
                    """, (scope, key)).fetchone()
                if receipt:
                    if receipt["request_hash"] != request_hash:
                        raise MarketError(409, "IDEMPOTENCY_CONFLICT", "Idempotency key reused with a different request")
                    result = receipt["response_body"]
                    if (result["status"] != "forgotten"
                            and self._get(conn, owner, result["id"])["status"] == "forgotten"):
                        return {k: v for k, v in _public(self._get(conn, owner, result["id"])).items() if k != "content"}
                    return result
            conversation = context.conversation_id if context else None
            source = None
            if context and action != "forget":
                source = conn.execute("""
                    SELECT id, content FROM chat_entry
                    WHERE conversation_id=%s AND turn_id=%s AND entry_type='user_message'
                    ORDER BY seq LIMIT 1
                    """, (conversation, context.turn_id)).fetchone()
            if action == "create":
                row = self._create(conn, owner, actor, data, conversation, source and source["id"],
                                   source and source["content"])
            else:
                row = self._update(conn, owner, actor, action, memory_id, data,
                                   source=source and source["id"], conversation=conversation if source else None)
            result = _public(row)
            if key:
                conn.execute("""
                    INSERT INTO operation_receipt (actor_scope, idempotency_key, request_hash, response_body)
                    VALUES (%s,%s,%s,%s)
                    """, (scope, key, request_hash, Jsonb(result)))
            return result

    @staticmethod
    def _cursor(conn, conversation):
        conn.execute("INSERT INTO memory_consolidation_cursor (conversation_id) VALUES (%s) ON CONFLICT DO NOTHING",
                     (conversation,))
        return conn.execute("SELECT * FROM memory_consolidation_cursor WHERE conversation_id=%s",
                            (conversation,)).fetchone()

    def delta(self, conn, conversation, owner=OWNER):
        cursor = self._cursor(conn, conversation)
        rows = conn.execute("""
            SELECT r.id, r.action, d.id AS memory_id, d.kind, d.status, d.content
            FROM memory_revision r JOIN memory_document d ON d.id=r.memory_id
            WHERE d.owner_id=%s AND r.actor='user' AND d.status IN ('confirmed','forgotten') AND
                (%s::uuid IS NULL OR (r.created_at, r.id) > (
                    SELECT created_at, id FROM memory_revision WHERE id=%s
                ))
            ORDER BY r.created_at, r.id
            """, (owner, cursor["last_notified_revision_id"], cursor["last_notified_revision_id"])).fetchall()
        if not rows:
            return ""
        latest = {row["memory_id"]: row for row in rows}
        changes = [{"memory_id": str(row["memory_id"]), "kind": row["kind"], "status": row["status"],
                    **({"content": row["content"][:400]} if row["status"] != "forgotten" else {})}
                   for row in latest.values()]
        conn.execute("UPDATE memory_consolidation_cursor SET last_notified_revision_id=%s WHERE conversation_id=%s",
                     (rows[-1]["id"], conversation))
        return "\n[记忆实时变更通知] " + _json(changes)

    def snapshot(self, conn, conversation, epoch_seq, revoked_ids, contents, owner_id=OWNER):
        from .goals import freeze, lock
        lock(conn, owner_id)
        guard = conn.execute("""
            SELECT snapshot_json FROM epoch_memory_snapshot WHERE conversation_id=%s AND epoch_seq=%s AND owner_id=%s
            """, (conversation, epoch_seq, owner_id)).fetchone()
        if guard:
            snapshot = guard["snapshot_json"]
        else:
            rows = conn.execute("""
                SELECT id, kind, content, version FROM memory_document
                WHERE owner_id=%s AND status='confirmed' AND kind IN ('profile','core')
                ORDER BY updated_at DESC, id DESC
                """, (owner_id,)).fetchall() if epoch_seq else []
            profile, core, omitted = None, [], 0
            for row in rows:
                item = {"memory_id": str(row["id"]), "version": row["version"], "content": row["content"]}
                if row["kind"] == "profile":
                    if estimate_tokens(item["content"]) <= self._profile_limit():
                        profile = item
                elif (estimate_tokens(item) <= env_int("COPILOT_MEMORY_CORE_ITEM_MAX_TOKENS", 200)
                      and estimate_tokens([*core, item]) <= env_int("COPILOT_MEMORY_CORE_MAX_TOKENS", 1500)):
                    core.append(item)
                else:
                    omitted += 1
            snapshot = {"profile": profile, "core_items": core, "omitted_core_count": omitted,
                        **freeze(conn, owner_id, conversation), "token_count": estimate_tokens([profile, core]),
                        "frozen_at": datetime.now(UTC).isoformat()}
            conn.execute("""
                INSERT INTO epoch_memory_snapshot (conversation_id, epoch_seq, owner_id, snapshot_json)
                VALUES (%s,%s,%s,%s)
                """, (conversation, epoch_seq, owner_id, Jsonb(snapshot)))
        profile = snapshot["profile"]
        if profile and profile["memory_id"] in revoked_ids:
            profile = None
        if profile and self.redact(profile["content"], contents) != profile["content"]:
            profile = None
        core = [item for item in snapshot["core_items"] if item["memory_id"] not in revoked_ids
                and self.redact(item["content"], contents) == item["content"]]
        if not (profile or core or snapshot["omitted_core_count"] or snapshot.get("active_goals") or snapshot.get("omitted_goal_count")):
            return None
        return {**snapshot, "profile": profile, "core_items": core, "token_count": estimate_tokens([profile, core])}

    def protected_artifact_ids(self):
        with self.database.connect() as conn:
            rows = conn.execute("SELECT owner_id, source_entry_id, content, title FROM memory_document "
                                "WHERE status IN ('confirmed','candidate')").fetchall()
            revoked = {owner: self.revoked(conn, owner) for owner in {row["owner_id"] for row in rows}}
            return {match for row in rows for field in ("content", "title")
                    if str(row["source_entry_id"]) not in revoked[row["owner_id"]][1]
                    for match in ARTIFACT_ID.findall(self.redact(row[field], revoked[row["owner_id"]][3]))}

    def dreaming(self, conversation, *, force=False, trigger=False):
        cooldown = f"cooldown:dreaming:{conversation}"
        lock = self.lock_redis.lock(f"lock:dreaming:{conversation}",
                                    timeout=env_int("COPILOT_DREAMING_LOCK_TTL_SECONDS", 120))
        if not lock.acquire(blocking=False):
            return {"status": "busy"}
        try:
            if not force and self.cache_redis.exists(cooldown):
                return {"status": "cooldown"}
            with self.database.connect() as conn:
                self.lock(conn)
                ChatEntryStore._lock(conn, conversation)
                cursor = self._cursor(conn, conversation)
                epoch, epoch_rows = ChatEntryStore._epoch(conn, conversation)
                epoch_rows = _dialogue(epoch_rows)
                epoch_seq = epoch["seq"] if epoch else 0
                _, revoked_sources, hashes, contents = self.revoked(conn)
                rows = conn.execute("""
                    SELECT id, seq, turn_id, entry_type, content, created_at FROM chat_entry
                    WHERE conversation_id=%s AND seq>%s AND payload_json->>'kind' IS DISTINCT FROM 'research_callback' ORDER BY seq
                    """, (conversation, cursor["last_processed_seq"])).fetchall()
            open_turns, closed_count, boundary = set(), 0, 0
            for i, row in enumerate(rows, 1):
                if row["entry_type"] == "user_message":
                    open_turns.add(row["turn_id"])
                elif row["entry_type"] in {"assistant_final", "turn_failed"} and row["turn_id"] in open_turns:
                    open_turns.remove(row["turn_id"])
                    closed_count += 1
                if not open_turns:
                    boundary = i
            rows = rows[:boundary]
            closed_count = sum(row["entry_type"] == "user_message" for row in rows)
            minimum = env_int("COPILOT_DREAMING_MIN_NEW_TURNS", 2)
            try:
                ratio = float(os.getenv("COPILOT_DREAMING_TRIGGER_RATIO", "0.75"))
            except ValueError:
                ratio = 0.75
            if not 0 < ratio <= 1:
                ratio = 0.75
            near_limit = estimate_tokens([row["content"] for row in epoch_rows]) >= (
                env_int("COPILOT_EPOCH_MAX_TOKENS", 60000) * ratio
            )
            if not closed_count or (not force and closed_count < minimum and not (trigger and near_limit)):
                return {"status": "idle"}
            revoked_turns = {row["turn_id"] for row in [*rows, *epoch_rows] if str(row["id"]) in revoked_sources}

            def transcript(entries):
                return [
                    {"id": str(row["id"]), "seq": row["seq"], "role": row["entry_type"],
                     "content": self.redact(row["content"], contents)}
                    for row in entries if row["turn_id"] not in revoked_turns
                    and row["entry_type"] in {"user_message", "assistant_final"}
                ]

            visible = transcript(rows)
            prior = cursor["handoff_draft_json"]
            if prior.get("epoch_seq") != epoch_seq:
                prior = {}
            epoch_rows_new = [row for row in rows if row["seq"] > epoch_seq]
            rebuild = transcript(
                row for row in epoch_rows if row["seq"] <= cursor["last_processed_seq"]
            ) if not prior else []
            try:
                result = self.dreaming_llm({
                    "turns": visible,
                    "epoch_seq": epoch_seq,
                    "prior_epoch_draft": prior,
                    "earlier_epoch_turns_for_summary": rebuild,
                }) if visible or rebuild else {"memories": [], "summary": prior.get("summary", "")}
                candidates, summary = self._dream_output(result, visible)
                summary = self.redact(summary.strip(), contents)
                previous_summary = prior.get("summary", "")
                if previous_summary and previous_summary not in summary:
                    summary = self.combine_summary(previous_summary, summary)
            except Exception as exc:
                logging.getLogger(__name__).debug("Provider failed",exc_info=True)
                return self._dream_failure(conversation, cursor, cooldown, type(exc).__name__)
            draft = prior
            if epoch_rows_new:
                end = epoch_rows_new[-1]["seq"]
                draft = {"epoch_seq": epoch_seq,
                         "source_seq_start": prior.get("source_seq_start", epoch_seq + 1),
                         "source_seq_end": end, "summary": summary,
                         "version": prior.get("version", 0) + 1,
                         "generated_at": datetime.now(UTC).isoformat()}
            with self.database.connect() as conn:
                self.lock(conn)
                ChatEntryStore._lock(conn, conversation)
                current_epoch = conn.execute("""
                    SELECT coalesce(max(seq),0) AS seq FROM chat_entry
                    WHERE conversation_id=%s AND entry_type='handoff'
                    """, (conversation,)).fetchone()["seq"]
                if current_epoch != epoch_seq:
                    return {"status": "stale"}
                updated = conn.execute("""
                    UPDATE memory_consolidation_cursor SET last_processed_seq=%s, cursor_version=cursor_version+1,
                        handoff_draft_json=%s, last_run_status='ok', last_error=NULL, consecutive_failures=0,
                        updated_at=clock_timestamp()
                    WHERE conversation_id=%s AND last_processed_seq=%s AND cursor_version=%s
                    """, (rows[-1]["seq"], Jsonb(draft), conversation, cursor["last_processed_seq"],
                          cursor["cursor_version"]))
                if not updated.rowcount:
                    return {"status": "stale"}
                for candidate in candidates:
                    if (_fingerprint(candidate["content"]) in hashes
                            or self.redact(candidate["content"], contents) != candidate["content"]
                            or self.redact(candidate.get("title", ""), contents) != candidate.get("title", "")):
                        continue
                    try:
                        self._create(conn, OWNER, "dreaming", candidate, conversation, candidate["source_entry_id"])
                    except MarketError as exc:
                        if exc.code != "MEMORY_REVOKED":
                            raise
                self.cache_redis.delete(cooldown)
            return {"status": "ok", "last_processed_seq": rows[-1]["seq"]}
        finally:
            try:
                lock.release()
            except LockNotOwnedError:
                pass

    @staticmethod
    def combine_summary(previous, incoming):
        max_chars = env_int("COPILOT_HANDOFF_SUMMARY_MAX_CHARS", 600)
        if not previous or not incoming:
            return _clip_text(previous or incoming, max_chars)
        if len(previous) + len(incoming) + 1 <= max_chars:
            return f"{previous}\n{incoming}"
        if max_chars < 3:
            return _clip_text(previous, max_chars)
        tail_budget = min(len(incoming), max_chars // 2)
        head = _clip_text(previous, max_chars - 1 - tail_budget)
        return f"{head}\n{_clip_text(incoming, max_chars - 1 - len(head))}"

    @staticmethod
    def _dream_output(result, visible):
        if not isinstance(result, dict) or not isinstance(result.get("summary"), str):
            raise TypeError("Invalid Dreaming summary")
        candidates = result.get("memories")
        if not isinstance(candidates, list) or len(candidates) > 30:
            raise ValueError("Invalid Dreaming memories")
        sources = {row["id"] for row in visible if row["role"] == "user_message"}
        validated = []
        for candidate in candidates:
            if not isinstance(candidate, dict) or candidate.get("kind") not in KINDS:
                raise ValueError("Invalid Dreaming memory kind")
            source = candidate.get("source_entry_id")
            if not isinstance(source, str):
                raise TypeError("Missing Dreaming source")
            if source not in sources:
                continue
            content = _text(candidate.get("content"))
            if any(not isinstance(candidate.get(key, ""), str) or len(candidate.get(key, "")) > 120
                   or "\x00" in candidate.get(key, "") for key in ("category", "title")):
                raise ValueError("Invalid Dreaming metadata")
            validated.append({**candidate, "content": content})
        return validated, result["summary"][:env_int("COPILOT_HANDOFF_SUMMARY_MAX_CHARS", 600)]

    def _dream_failure(self, conversation, cursor, cooldown, error):
        with self.database.connect() as conn:
            self.lock(conn)
            row = conn.execute("""
                UPDATE memory_consolidation_cursor SET consecutive_failures=consecutive_failures+1,
                    cursor_version=cursor_version+1, last_run_status='failed', last_error=%s,
                    updated_at=clock_timestamp()
                WHERE conversation_id=%s AND last_processed_seq=%s AND cursor_version=%s
                RETURNING consecutive_failures
                """, (error, conversation, cursor["last_processed_seq"], cursor["cursor_version"])).fetchone()
            if row is None:
                return {"status": "stale"}
            failures = row["consecutive_failures"]
            maximum = env_int("COPILOT_DREAMING_MAX_BACKOFF_SECONDS", 3600)
            base = env_int("COPILOT_DREAMING_RETRY_COOLDOWN_SECONDS", 300)
            delay = min(maximum, base << min(failures - 1, maximum.bit_length()))
            self.cache_redis.set(cooldown, "1", ex=delay)
        return {"status": "failed", "retry_after_seconds": delay}
    @staticmethod
    def revoked_turns(conn, conversation, sources):
        if not sources:
            return []
        return [row["turn_id"] for row in conn.execute("""
            SELECT DISTINCT turn_id FROM chat_entry WHERE conversation_id=%s AND id=ANY(%s::uuid[])
            """, (conversation, list(sources)))]

    def filter_rows(self, rows, sources, contents, revoked_ids):
        if not revoked_ids:
            return rows
        hidden_turns = {row["turn_id"] for row in rows if str(row["id"]) in sources}
        projected = []
        for row in rows:
            if row["turn_id"] in hidden_turns:
                continue
            payload = dict(row["payload_json"])
            for key in ("model_content", "reasoning_content"):
                if isinstance(payload.get(key), str):
                    value = payload[key]
                    if key == "model_content" and "\n[记忆实时变更通知] " in value:
                        body, _, note = value.rpartition("\n[记忆实时变更通知] ")
                        try:
                            changes = [item for item in json.loads(note)
                                       if item["memory_id"] not in revoked_ids or item["status"] == "forgotten"]
                            value = body + ("\n[记忆实时变更通知] " + _json(changes) if changes else "")
                        except (ValueError, TypeError, KeyError):
                            pass
                    payload[key] = self.redact(value, contents)
            if isinstance(payload.get("tool_calls"), list):
                payload["tool_calls"] = [
                    {**call, "function": {**call["function"], "arguments": self.redact(
                        call["function"].get("arguments", ""), contents)}}
                    if isinstance(call.get("function", {}).get("arguments"), str) else call
                    for call in payload["tool_calls"]
                ]
            projected.append({**row, "content": self.redact(row["content"], contents), "payload_json": payload})
        return projected

    def filter_handoff(self, conn, conversation, handoff, sources, contents):
        if not handoff or not contents:
            return handoff
        payload = handoff["payload_json"]
        if sources and conn.execute("""
            SELECT 1 FROM chat_entry WHERE conversation_id=%s AND seq BETWEEN %s AND %s
                AND id=ANY(%s::uuid[]) LIMIT 1
            """, (conversation, payload["source_seq_start"], payload["source_seq_end"], list(sources))).fetchone():
            return None
        return {**handoff, "payload_json": {
            **payload,
            "summary": self.redact(payload["summary"], contents),
            "recent_exchanges": [{**item, "content": self.redact(item["content"], contents)}
                                 for item in payload["recent_exchanges"]],
            "related_refs": [item for item in payload["related_refs"] if item["entry_id"] not in sources],
        }}
