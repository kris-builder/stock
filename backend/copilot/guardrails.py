from __future__ import annotations

import hashlib
import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from threading import Lock
from typing import Any

from backend.copilot.models import MarketError

from . import research_tools
from .catalog import canonical_symbol

logger = logging.getLogger(__name__)

READ_ONLY_TOOLS = frozenset({
    "search_symbol",
    "get_market_snapshot",
    "get_financial_metrics",
    "search_announcements",
    "get_watchlist_brief",
    "get_market_news",
    "read_cached_output",
    "search_chat_history",
    "read_chat_history",
    "memory_search",
    "goal_list",
    *research_tools.READ,
})
MEMORY_WRITE_TOOLS = frozenset({"memory_write", "memory_update", "memory_forget"})
MEMORY_TOOLS = MEMORY_WRITE_TOOLS | {"memory_search"}
WRITE_TOOLS = MEMORY_WRITE_TOOLS | research_tools.WRITE.keys() | {"goal_create", "goal_update", "task_dispatch"}
PERSONAL_TOOLS = WRITE_TOOLS | research_tools.READ.keys() | {"memory_search", "goal_list"}
HISTORY_TOOLS = frozenset({"read_cached_output", "search_chat_history", "read_chat_history"})
ALLOWED_TOOLS = READ_ONLY_TOOLS | WRITE_TOOLS


def recovery_error(code: str, reason: str, call_id: str | None = None, *, status: str = "error") -> str:
    # Local import keeps configuration shared without a module-load cycle.
    from .chat_store import env_int

    payload = {"status": status, "code": code,
               "reason": reason[:env_int("COPILOT_RECOVERY_ERROR_MAX_CHARS", 500)]}
    if call_id is not None:
        payload["tool_call_id"] = call_id
    return json.dumps(payload, ensure_ascii=False)


def parse_tool_arguments(raw: Any) -> dict:
    def reject_constant(value: str):
        raise ValueError(f"Invalid JSON constant {value}")

    if isinstance(raw, str):
        raw = json.loads(raw, parse_constant=reject_constant) if raw.strip() else {}
    if not isinstance(raw, dict):
        raise TypeError("tool arguments must be a JSON object")
    # Reject unsupported JSON values even when an injected client handed us a dict.
    json.dumps(raw, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return raw


class TurnToolBudget:
    def __init__(self, max_tokens: int):
        self.remaining = max_tokens
        self._lock = Lock()

    def settle(self, content: str, *, pointer: dict) -> str:
        tokens = (len(content.encode("utf-8")) + 3) // 4
        with self._lock:
            if tokens <= self.remaining:
                self.remaining -= tokens
                return content
            # Control messages stay readable even after the data allowance is exhausted.
            return json.dumps({"status": "error", "code": "TOOL_OUTPUT_BUDGET_EXCEEDED", **pointer},
                              ensure_ascii=False)


def _is_utf8_boundary(raw: bytes, index: int) -> bool:
    """Mirror Pi output-limit.ts: UTF-8 continuation bytes (10xxxxxx) are not character starts."""
    return index >= len(raw) or (raw[index] & 0xC0) != 0x80


def truncate_middle_utf8(text: str, max_bytes: int = 20_480) -> str:
    """Mirror Pi packages/mcp/src/output-limit.ts truncateMiddle with exact UTF-8 byte boundaries,
    original token count, and total output line count."""
    if max_bytes <= 0:
        return ""
    raw = text.encode("utf-8")
    total = len(raw)
    if total <= max_bytes:
        return text

    total_tokens = math.ceil(total / 4)
    total_lines = text.count("\n") + (0 if text.endswith("\n") else 1)
    worst_marker = (
        f"\n\n…{len(text)} chars truncated "
        f"(original {total} bytes, ~{total_tokens} tokens, {total_lines} lines; "
        f"refine your query to inspect omitted middle sections)…\n\n"
    )
    worst_marker_bytes = len(worst_marker.encode("utf-8"))
    if max_bytes <= worst_marker_bytes:
        cut = max_bytes
        while cut > 0 and not _is_utf8_boundary(raw, cut):
            cut -= 1
        return raw[:cut].decode("utf-8")

    budget = max_bytes - worst_marker_bytes
    head_end = budget // 2
    while head_end > 0 and not _is_utf8_boundary(raw, head_end):
        head_end -= 1

    tail_start = total - (budget - budget // 2)
    while tail_start < total and not _is_utf8_boundary(raw, tail_start):
        tail_start += 1

    head_str = raw[:head_end].decode("utf-8")
    tail_str = raw[tail_start:].decode("utf-8")
    removed_chars = len(raw[head_end:tail_start].decode("utf-8")) if tail_start > head_end else 0
    marker = (
        f"\n\n…{removed_chars} chars truncated "
        f"(original {total} bytes, ~{total_tokens} tokens, {total_lines} lines; "
        f"refine your query to inspect omitted middle sections)…\n\n"
    )
    return f"{head_str}{marker}{tail_str}"


@dataclass(frozen=True)
class GuardrailDecision:
    allowed: bool
    tool_name: str
    args: dict[str, Any]
    reason: str | None
    tool_message: dict[str, Any] | None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_non_empty_str(value: Any, field: str, max_len: int = 120) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if "\x00" in value:
        raise ValueError(f"{field} must not contain NUL bytes")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_len:
        raise ValueError(f"{field} must be 1..{max_len} characters")
    return cleaned


def _validate_int_range(value: Any, field: str, default: int, minimum: int, maximum: int) -> int:
    if value is None:
        return default
    if not _is_int(value) or not (minimum <= value <= maximum):
        raise ValueError(f"{field} must be an integer between {minimum} and {maximum}")
    return value


def _validate_symbol(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("symbol must be a string")
    try:
        return canonical_symbol(value)
    except MarketError as exc:
        raise ValueError(str(exc)) from exc


def _validate_optional_iso_date(value: Any, field: str) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be YYYY-MM-DD")
    cleaned = value.strip()
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"{field} must be YYYY-MM-DD") from exc
    if len(cleaned) != 10 or parsed.isoformat() != cleaned:
        raise ValueError(f"{field} must be YYYY-MM-DD")
    return cleaned


def _validate_optional_int_range(value: Any, field: str, minimum: int, maximum: int) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not _is_int(value) or not (minimum <= value <= maximum):
        raise ValueError(f"{field} must be an integer between {minimum} and {maximum}")
    return value


def _validate_tool_args(tool_name: str, args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise TypeError("tool arguments must be a JSON object")

    if tool_name in research_tools.VALIDATORS:
        return research_tools.arguments(tool_name, args)
    if tool_name == "search_symbol":
        return {
            "query": _validate_non_empty_str(args.get("query"), "query", 120),
            "limit": _validate_int_range(args.get("limit"), "limit", 10, 1, 50),
        }
    if tool_name == "get_market_snapshot":
        return {
            "symbol": _validate_symbol(args.get("symbol")),
            "days": _validate_int_range(args.get("days"), "days", 30, 1, 365),
        }
    if tool_name == "get_financial_metrics":
        return {
            "symbol": _validate_symbol(args.get("symbol")),
            "periods": _validate_int_range(args.get("periods"), "periods", 4, 1, 20),
            "year": _validate_optional_int_range(args.get("year"), "year", 2000, 2100),
        }
    if tool_name == "search_announcements":
        start_date = _validate_optional_iso_date(args.get("start_date"), "start_date")
        end_date = _validate_optional_iso_date(args.get("end_date"), "end_date")
        if start_date and end_date and start_date > end_date:
            raise ValueError("start_date must be <= end_date")
        return {
            "symbol": _validate_symbol(args.get("symbol")),
            "query": _validate_non_empty_str(args.get("query"), "query", 120),
            "top_k": _validate_int_range(args.get("top_k"), "top_k", 5, 1, 20),
            "start_date": start_date,
            "end_date": end_date,
        }
    if tool_name == "get_watchlist_brief":
        return {"trade_date": _validate_optional_iso_date(args.get("trade_date"), "trade_date")}
    if tool_name == "get_market_news":
        raw_query = args.get("query")
        query = None if raw_query is None or (isinstance(raw_query, str) and not raw_query.strip()) else _validate_non_empty_str(raw_query, "query", 120)
        return {
            "query": query,
            "limit": _validate_int_range(args.get("limit"), "limit", 10, 1, 25),
        }

    if tool_name == "read_cached_output":
        artifact_id, entry_id = args.get("artifact_id"), args.get("entry_id")
        if (artifact_id is None) == (entry_id is None):
            raise ValueError("Specify exactly one of artifact_id or entry_id")
        return {
            "artifact_id": _validate_non_empty_str(artifact_id, "artifact_id", 128) if artifact_id is not None else None,
            "entry_id": _validate_non_empty_str(entry_id, "entry_id", 128) if entry_id is not None else None,
            "section": _validate_non_empty_str(args["section"], "section", 500) if args.get("section") is not None else None,
            "offset_bytes": _validate_int_range(args.get("offset_bytes"), "offset_bytes", 0, 0, 2**63 - 1),
            "limit_bytes": _validate_int_range(args.get("limit_bytes"), "limit_bytes", 8192, 1, 2**63 - 1),
        }
    if tool_name == "search_chat_history":
        start = _validate_optional_iso_date(args.get("start_date"), "start_date")
        end = _validate_optional_iso_date(args.get("end_date"), "end_date")
        query = args.get("query")
        if isinstance(query, str) and not query.strip():
            query = None
        if query is not None:
            query = _validate_non_empty_str(query, "query", 500)
        if not (query or start or end):
            raise ValueError("Provide a query or date range")
        if start and end and start > end:
            raise ValueError("start_date must be <= end_date")
        return {"query": query, "limit": _validate_int_range(args.get("limit"), "limit", 10, 1, 50),
                "start_date": start, "end_date": end}
    if tool_name == "read_chat_history":
        return {
            "before_seq": _validate_optional_int_range(args.get("before_seq"), "before_seq", 1, 2**63 - 1),
            "after_seq": _validate_optional_int_range(args.get("after_seq"), "after_seq", 0, 2**63 - 1),
            "limit": _validate_int_range(args.get("limit"), "limit", 20, 1, 50),
        }

    if tool_name in {"goal_create", "goal_update", "goal_list", "task_dispatch"}:
        allowed = {"title","objective","task_type","task_payload","schedule_type","schedule_spec","timezone"}
        if tool_name == "goal_update":
            allowed |= {"goal_id","expected_version","status"}
            if not args.get("goal_id") or type(args.get("expected_version")) is not int:
                raise ValueError("Goal and version required")
        elif tool_name == "goal_list":
            allowed = set()
        elif tool_name == "task_dispatch":
            allowed = {"goal_id","task_type","payload"}
        if set(args) - allowed:
            raise ValueError("Invalid goal fields")
        return {k:v for k,v in args.items() if v is not None}
    if tool_name == "memory_search":
        kind = args.get("kind")
        if kind not in (None, "daily", "core", "profile"):
            raise ValueError("Invalid memory kind")
        return {
            "query": _validate_non_empty_str(args["query"], "query", 500) if args.get("query") else "",
            "limit": _validate_int_range(args.get("limit"), "limit", 10, 1, 50),
            "kind": kind,
            "category": _validate_non_empty_str(args["category"], "category") if args.get("category") else None,
        }
    if tool_name == "memory_write":
        kind = args.get("kind")
        basis = args.get("basis", "inferred")
        if kind not in ("daily", "core", "profile") or basis not in ("explicit_user_statement", "inferred"):
            raise ValueError("Invalid memory kind or basis")
        return {
            "kind": kind, "basis": basis,
            "content": _validate_non_empty_str(args.get("content"), "content", 12000),
            "category": _validate_non_empty_str(args.get("category", "general"), "category"),
        }
    if tool_name in MEMORY_WRITE_TOOLS:
        version = args.get("expected_version")
        data = {
            "memory_id": _validate_non_empty_str(args.get("memory_id"), "memory_id", 36),
            "expected_version": version,
        }
        if tool_name == "memory_update":
            data["content"] = _validate_non_empty_str(args.get("content"), "content", 12000)
        return data

    raise ValueError(f"Tool '{tool_name}' is not in the whitelist")


class ToolCallGuardrail:
    """DeerFlow-inspired pre-tool interceptor with fail-closed policy and fingerprint loop detection."""

    def __init__(
        self,
        *,
        max_calls_per_turn: int = 16,
        fail_closed: bool = True,
        loop_warn_threshold: int = 2,
        loop_hard_limit: int = 3,
        policy_hook: Callable[[str, dict[str, Any]], None] | None = None,
    ):
        self.max_calls_per_turn = max_calls_per_turn
        self.fail_closed = fail_closed
        self.loop_warn_threshold = max(2, loop_warn_threshold)
        self.loop_hard_limit = max(self.loop_warn_threshold + 1, loop_hard_limit)
        self.policy_hook = policy_hook
        self._calls = 0
        self._fingerprints: dict[str, int] = {}
        self._pending_warning: str | None = None
        self.loop_hard_stopped = False

    @property
    def calls_exhausted(self) -> bool:
        return self._calls >= self.max_calls_per_turn

    def reset(self) -> None:
        self._calls = 0
        self._fingerprints.clear()
        self._pending_warning = None
        self.loop_hard_stopped = False

    def consume_loop_warning(self) -> str | None:
        """Return and clear any queued loop warning (DeerFlow wrap_model_call injection pattern)."""
        warning = self._pending_warning
        self._pending_warning = None
        return warning

    @staticmethod
    def _call_fingerprint(tool_name: str, args: dict[str, Any]) -> str:
        canonical = json.dumps({"tool": tool_name, "args": args}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _blocked_message(tool_call_id: str, tool_name: str, reason: str) -> dict[str, Any]:
        return {
            "role": "tool",
            "tool_call_id": tool_call_id,
            "name": tool_name,
            "content": recovery_error("TOOL_CALL_BLOCKED", reason, tool_call_id, status="blocked"),
        }

    def check(self, tool_call_id: str, tool_name: str, args: Any, *, parse_error: str | None = None) -> GuardrailDecision:
        self._calls += 1
        if self._calls > self.max_calls_per_turn:
            reason = f"Exceeded max_calls_per_turn ({self.max_calls_per_turn})"
            return GuardrailDecision(
                allowed=False,
                tool_name=tool_name,
                args={},
                reason=reason,
                tool_message=self._blocked_message(tool_call_id, tool_name, reason),
            )

        if tool_name not in ALLOWED_TOOLS:
            reason = f"Tool '{tool_name}' is not allowed"
            return GuardrailDecision(
                allowed=False,
                tool_name=tool_name,
                args={},
                reason=reason,
                tool_message=self._blocked_message(tool_call_id, tool_name, reason),
            )

        try:
            if parse_error is not None:
                raise ValueError(parse_error)
            validated = _validate_tool_args(tool_name, args if args is not None else {})
        except (ValueError,TypeError) as exc:
            reason = str(exc)
            return GuardrailDecision(
                allowed=False,
                tool_name=tool_name,
                args={},
                reason=reason,
                tool_message=self._blocked_message(tool_call_id, tool_name, reason),
            )

        # Mirror DeerFlow loop_detection_middleware: hash (tool_name, args) to catch repetitive loops.
        fp = self._call_fingerprint(tool_name, validated)
        count = self._fingerprints.get(fp, 0) + 1
        self._fingerprints[fp] = count
        if count >= self.loop_hard_limit:
            self.loop_hard_stopped = True
            reason = f"Repetitive tool loop hard-stopped ({tool_name} repeated {count} times)"
            return GuardrailDecision(
                allowed=False,
                tool_name=tool_name,
                args=validated,
                reason=reason,
                tool_message=self._blocked_message(tool_call_id, tool_name, reason),
            )
        if count >= self.loop_warn_threshold:
            self._pending_warning = (
                f"你已重复调用了相同参数的 {tool_name}（第 {count} 次）。请勿重复查询，直接基于已有数据完成客观总结。"
            )

        if self.policy_hook is not None:
            try:
                self.policy_hook(tool_name, validated)
            except Exception as exc:
                logger.debug("Tool policy failed",exc_info=True)
                if self.fail_closed:
                    reason = f"Policy check failed ({type(exc).__name__}): {exc}"
                    return GuardrailDecision(
                        allowed=False,
                        tool_name=tool_name,
                        args=validated,
                        reason=reason,
                        tool_message=self._blocked_message(tool_call_id, tool_name, reason),
                    )
                logger.warning("Policy hook raised %s with fail_closed=False", type(exc).__name__)

        return GuardrailDecision(
            allowed=True,
            tool_name=tool_name,
            args=validated,
            reason=None,
            tool_message=None,
        )
