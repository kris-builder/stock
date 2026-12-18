from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from psycopg.types.json import Jsonb

from backend.market.models import MarketError
from .db import CopilotDatabase
from .market import SHANGHAI

logger = logging.getLogger(__name__)
ROLES = {
    "user_message": "user", "assistant_tool_call": "assistant",
    "tool_result": "tool", "assistant_final": "assistant",
    "turn_failed": "system_event", "handoff": "system_event", "mask_cursor": "system_event",
}


def _clip_text(text: str, max_chars: int) -> str:
    compact = " ".join(text.split())
    if len(compact) <= max_chars:
        return compact
    if max_chars <= 1:
        return compact[:max_chars]
    return compact[: max_chars - 1].rstrip() + "…"


def _summarize_epoch(rows: list[dict], max_chars: int) -> str:
    turns: dict[str, dict[str, str]] = {}
    for row in rows:
        kind = row["entry_type"]
        if kind == "user_message":
            turns.setdefault(row["turn_id"], {})["user"] = row["content"]
        elif kind == "assistant_final":
            turns.setdefault(row["turn_id"], {})["assistant"] = row["content"]
    completed = [turn for turn in turns.values() if "assistant" in turn]
    selected = completed or list(turns.values())
    lines = []
    for turn in selected:
        parts = []
        if turn.get("user"):
            parts.append(f"U: {_clip_text(turn['user'], 100)}")
        if turn.get("assistant"):
            parts.append(f"A: {_clip_text(turn['assistant'], 140)}")
        if parts:
            lines.append(" / ".join(parts))
    return _clip_text("; ".join(lines), max_chars) if lines else ""


def env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        logger.warning("Invalid integer for %s; using default %d", name, default)
        return default


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def estimate_tokens(value: Any) -> int:
    size = len(_json(value).encode("utf-8"))
    return (size + 3) // 4


def input_tokens(messages: list[dict], tools: list[dict]) -> int:
    return estimate_tokens({"messages": messages, "tools": tools})


@dataclass(frozen=True)
class ChatEntry:
    entry_type: str
    content: str = ""
    payload: dict = field(default_factory=dict)
    usage: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ChatTurn:
    conversation_id: str
    turn_id: str
    epoch_seq: int
    epoch_rotated: bool
    messages: list[dict]


class ChatEntryStore:
    def __init__(
        self,
        database: CopilotDatabase,
        system_prompt: str,
        tool_schemas: Callable[[], list[dict]],
        *,
        now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.database = database
        self.system_prompt = system_prompt
        self.tool_schemas = tool_schemas
        self.now_fn = now_fn

    @staticmethod
    def within_model_budget(projected_input_tokens: int) -> bool:
        return (
            projected_input_tokens
            + env_int("COPILOT_RESERVED_OUTPUT_TOKENS", 4096)
            + env_int("COPILOT_CONTEXT_SAFETY_MARGIN", 2048, minimum=0)
            <= env_int("COPILOT_MODEL_CONTEXT_LIMIT", 128000)
        )

    @staticmethod
    def _lock(conn, conversation_id: str) -> None:
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('copilot:conv:' || %s, 0))",
            (conversation_id,),
        )

    @staticmethod
    def _latest_seq(conn, conversation_id: str) -> int:
        return conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS seq FROM chat_entry WHERE conversation_id = %s",
            (conversation_id,),
        ).fetchone()["seq"]

    @staticmethod
    def _insert(conn, conversation_id, turn_id, seq, entry, now, request_id=None) -> None:
        conn.execute(
            """INSERT INTO chat_entry
                (conversation_id, seq, turn_id, request_id, entry_type, role, content,
                 payload_json, usage_json, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (conversation_id, seq, turn_id, request_id, entry.entry_type, ROLES[entry.entry_type],
             entry.content, Jsonb(entry.payload), Jsonb(entry.usage), now),
        )

    def append(
        self, conversation_id: str, turn_id: str, entry_type: str, content: str = "",
        *, payload: dict | None = None, usage: dict | None = None,
    ) -> None:
        self.append_batch(conversation_id, turn_id, [ChatEntry(entry_type, content, payload or {}, usage or {})])

    def append_batch(self, conversation_id: str, turn_id: str, entries: list[ChatEntry]) -> None:
        if not entries:
            return
        with self.database.connect() as conn:
            self._lock(conn, conversation_id)
            first_seq = self._latest_seq(conn, conversation_id) + 1
            now = self.now_fn()
            for seq, entry in enumerate(entries, first_seq):
                self._insert(conn, conversation_id, turn_id, seq, entry, now)

    @staticmethod
    def _epoch(conn, conversation_id: str) -> tuple[dict | None, list[dict]]:
        handoff = conn.execute(
            """SELECT seq, payload_json, created_at FROM chat_entry
               WHERE conversation_id = %s AND entry_type = 'handoff'
               ORDER BY seq DESC LIMIT 1""",
            (conversation_id,),
        ).fetchone()
        rows = conn.execute(
            """SELECT id, seq, turn_id, entry_type, role, content, payload_json, created_at
               FROM chat_entry WHERE conversation_id = %s AND seq > %s ORDER BY seq""",
            (conversation_id, handoff["seq"] if handoff else 0),
        ).fetchall()
        return handoff, rows

    def _project(self, handoff: dict | None, rows: list[dict]) -> list[dict]:
        messages = [{"role": "system", "content": self.system_prompt}]
        if handoff:
            background = {"type": "historical_context", **handoff["payload_json"]}
            messages.append({"role": "user", "content": _json(background)})

        # A concurrent turn may interleave sequence numbers with this turn.
        # Replay previously closed turns in user-message order, keeping each protocol group together.
        turns: dict[str, list[dict]] = {}
        for row in rows:
            turns.setdefault(row["turn_id"], []).append(row)
        for entries in turns.values():
            if not any(row["entry_type"] in {"assistant_final", "turn_failed"} for row in entries):
                continue
            for row in entries:
                kind = row["entry_type"]
                payload = row["payload_json"]
                message = {"role": row["role"], "content": row["content"]}
                if kind == "user_message":
                    message["content"] = payload["model_content"]
                elif kind in {"assistant_tool_call", "assistant_final"}:
                    for key in ("tool_calls", "reasoning_content"):
                        if key in payload:
                            message[key] = payload[key]
                elif kind == "tool_result" and payload.get("model_call", True):
                    message.update(tool_call_id=payload["tool_call_id"], name=payload["tool_name"])
                else:
                    continue
                messages.append(message)
        return messages

    def begin_turn(
        self, conversation_id: str, turn_id: str, message: str,
        symbol: str | None, request_id: str | None,
    ) -> ChatTurn:
        with self.database.connect() as conn:
            self._lock(conn, conversation_id)
            if request_id is not None:
                duplicate = conn.execute(
                    "SELECT turn_id FROM chat_entry WHERE conversation_id = %s AND request_id = %s",
                    (conversation_id, request_id),
                ).fetchone()
                if duplicate:
                    raise MarketError(409, "DUPLICATE_REQUEST", "Request already accepted", [duplicate])

            handoff, rows = self._epoch(conn, conversation_id)
            latest_seq = rows[-1]["seq"] if rows else (handoff["seq"] if handoff else 0)
            epoch_seq = handoff["seq"] if handoff else 0
            now = self.now_fn()
            user_content = f"[{symbol}] {message}" if symbol else message
            timestamp = now.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
            model_content = f"[请求时间: {timestamp} Asia/Shanghai]\n{user_content}"
            user = {"role": "user", "content": model_content}
            messages = self._project(handoff, rows)
            closed = {row["turn_id"] for row in rows if row["entry_type"] in {"assistant_final", "turn_failed"}}
            active = any(row["entry_type"] == "user_message" and row["turn_id"] not in closed for row in rows)
            rotated = False
            if rows and closed and not active:
                tokens = input_tokens([*messages, user], self.tool_schemas())
                idle_hours = (now - rows[-1]["created_at"]).total_seconds() / 3600
                rotated = (
                    tokens >= env_int("COPILOT_EPOCH_MAX_TOKENS", 60000)
                    or (idle_hours >= env_int("COPILOT_EPOCH_IDLE_HOURS", 4, minimum=0)
                        and tokens >= env_int("COPILOT_EPOCH_IDLE_MIN_TOKENS", 20000))
                )
            if rotated:
                epoch_seq = latest_seq + 1
                payload = self._handoff(rows, latest_seq, now)
                self._insert(conn, conversation_id, turn_id, epoch_seq, ChatEntry("handoff", payload=payload), now)
                latest_seq = epoch_seq
                messages = self._project({"payload_json": payload}, [])

            payload = {"model_content": model_content, "symbol": symbol}
            self._insert(conn, conversation_id, turn_id, latest_seq + 1,
                         ChatEntry("user_message", message, payload), now, request_id)
        return ChatTurn(conversation_id, turn_id, epoch_seq, rotated, [*messages, user])

    @staticmethod
    def _handoff(
        rows: list[dict],
        source_seq_end: int,
        now: datetime,
        *,
        draft_summary: str | None = None,
    ) -> dict:
        keep = env_int("COPILOT_EPOCH_KEEP_RECENT_TURNS", 2, minimum=0)
        max_chars = env_int("COPILOT_HANDOFF_RECENT_MAX_CHARS", 2400, minimum=2)
        summary_max_chars = env_int("COPILOT_HANDOFF_SUMMARY_MAX_CHARS", 600, minimum=1)
        max_refs = env_int("COPILOT_HANDOFF_MAX_REFS", 10, minimum=0)

        source_seq_start = rows[0]["seq"] if rows else source_seq_end
        turn_ids = [row["turn_id"] for row in rows if row["entry_type"] == "user_message"]
        recent = set(turn_ids[-keep:]) if keep else set()
        exchanges = []
        related_refs = []
        seen_refs: set[tuple[str, Any, Any]] = set()
        for row in rows:
            kind = row["entry_type"]
            if kind in {"assistant_final", "user_message"} and row["turn_id"] in recent:
                exchanges.append({"role": row["role"], "content": row["content"]})
            elif kind == "tool_result":
                payload = row["payload_json"]
                source = payload.get("source")
                as_of = payload.get("as_of")
                if source or as_of:
                    entry_id = str(row["id"])
                    ref_key = (entry_id, source, as_of)
                    if ref_key not in seen_refs:
                        seen_refs.add(ref_key)
                        related_refs.append({"entry_id": entry_id, "source": source, "as_of": as_of})

        bounded = []
        remaining = max_chars - 2  # JSON list delimiters.
        for index, exchange in enumerate(reversed(exchanges)):
            template = dict(exchange, content="")
            overhead = len(_json(template)) + bool(bounded)
            if remaining <= overhead:
                break
            slots = len(exchanges) - index
            available = min(remaining - overhead, max(1, remaining // slots - overhead))
            text = exchange["content"]
            # JSON-escaped characters can take more space than their Python string length.
            lo, hi = 0, min(len(text), available)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if len(_json(text[:mid])) - 2 <= available:
                    lo = mid
                else:
                    hi = mid - 1
            clipped = dict(exchange, content=text[:lo])
            bounded.append(clipped)
            remaining -= len(_json(clipped)) + (len(bounded) > 1)

        summary = (
            _clip_text(draft_summary, summary_max_chars)
            if draft_summary is not None and draft_summary.strip()
            else _summarize_epoch(rows, summary_max_chars)
        )
        return {
            "schema_version": 2,
            "source_seq_start": source_seq_start,
            "source_seq_end": source_seq_end,
            "summary": summary,
            "recent_exchanges": list(reversed(bounded)),
            "related_refs": related_refs[-max_refs:] if max_refs else [],
            "as_of": now.isoformat(),
        }

    def list_messages(self, conversation_id: str, *, limit: int = 50, before_seq: int | None = None) -> dict:
        if not 1 <= limit <= 200 or (before_seq is not None and before_seq < 1):
            raise MarketError(400, "INVALID_REQUEST", "Invalid message history cursor or limit")
        # BIGINT sequence values can never reach an arbitrarily large client cursor.
        before_seq = before_seq if before_seq is not None and before_seq <= 2**63 - 1 else None
        with self.database.connect() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            handoff, epoch_rows = self._epoch(conn, conversation_id)
            rows = conn.execute(
                """SELECT seq, turn_id, entry_type, role, content, payload_json->'card' AS card, created_at
                   FROM chat_entry WHERE conversation_id = %s
                   AND entry_type IN ('user_message', 'assistant_final')
                   AND (%s::bigint IS NULL OR seq < %s::bigint)
                   ORDER BY seq DESC LIMIT %s""",
                (conversation_id, before_seq, before_seq, limit + 1),
            ).fetchall()
        items = list(reversed(rows[:limit]))
        has_more = len(rows) > limit
        return {
            "conversation_id": conversation_id,
            "epoch_seq": handoff["seq"] if handoff else 0,
            "latest_seq": epoch_rows[-1]["seq"] if epoch_rows else (handoff["seq"] if handoff else 0),
            "has_more": has_more,
            "next_before_seq": items[0]["seq"] if has_more else None,
            "projected_input_tokens": input_tokens(self._project(handoff, epoch_rows), self.tool_schemas()),
            "items": items,
        }
