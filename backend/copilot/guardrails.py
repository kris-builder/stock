from __future__ import annotations

import hashlib
import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from typing import Any

from . import tool_registry

# Preserve imports used by the agent and existing tool clients.
ALLOWED_TOOLS = tool_registry.ALLOWED_TOOLS
HISTORY_TOOLS = tool_registry.HISTORY_TOOLS
MEMORY_TOOLS = tool_registry.MEMORY_TOOLS
MEMORY_WRITE_TOOLS = tool_registry.MEMORY_WRITE_TOOLS
PERSONAL_TOOLS = tool_registry.PERSONAL_TOOLS
READ_ONLY_TOOLS = tool_registry.READ_ONLY_TOOLS
WRITE_TOOLS = tool_registry.WRITE_TOOLS
_validate_tool_args = tool_registry.validate_tool_args

logger = logging.getLogger(__name__)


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

    def restore(self, state):
        self._calls = state["tool_calls_count"]
        self._fingerprints = dict(state["call_fingerprints"])
        self._pending_warning = state.get("loop_warning")
        self.loop_hard_stopped = state.get("loop_hard_stopped", False)
        return self

    def snapshot(self):
        return {
            "tool_calls_count": self._calls, "call_fingerprints": dict(self._fingerprints),
            "loop_warning": self._pending_warning, "loop_hard_stopped": self.loop_hard_stopped,
        }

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
