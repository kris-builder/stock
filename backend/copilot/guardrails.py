from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

from backend.market.models import MarketError
from .catalog import canonical_symbol

logger = logging.getLogger(__name__)

ALLOWED_TOOLS = frozenset({
    "search_symbol",
    "get_market_snapshot",
    "get_financial_metrics",
    "search_announcements",
    "get_watchlist_brief",
    "get_market_news",
})

RED_LINE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(明天|明日|下周|即将|必定|一定|绝对|肯定).{0,4}(必涨|大涨|涨停|翻倍|暴涨|飙升|起飞)"),
    re.compile(r"稳赚不赔|保本保收益|零风险高收益|躺赚"),
    re.compile(r"(建议|立即|赶紧|马上|强烈|务必).{0,4}(满仓|重仓|梭哈|全仓|抄底|买入|卖出|清仓|加仓|割肉)"),
    re.compile(r"(满仓|重仓|梭哈)(干|杀入|进场|买入)"),
    re.compile(r"(目标价|看到|必破|冲上|上看)\s*[¥￥]?\s*\d+(?:\.\d+)?"),
)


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
        raise ValueError(f"{field} must be a string")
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
        raise ValueError("symbol must be a string")
    try:
        return canonical_symbol(value)
    except MarketError as exc:
        raise ValueError(str(exc)) from exc


def _validate_optional_iso_date(value: Any, field: str) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be YYYY-MM-DD")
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
        raise ValueError("tool arguments must be a JSON object")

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

    raise ValueError(f"Tool '{tool_name}' is not in the read-only whitelist")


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
            "content": json.dumps(
                {"status": "blocked", "tool_call_id": tool_call_id, "reason": reason},
                ensure_ascii=False,
            ),
        }

    def check(self, tool_call_id: str, tool_name: str, args: dict[str, Any] | None) -> GuardrailDecision:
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
            validated = _validate_tool_args(tool_name, args if args is not None else {})
        except ValueError as exc:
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


class StreamingComplianceGuardrail:
    """Sliding tail-window compliance fence for financial SSE streaming."""

    def __init__(self, tail_size: int = 24):
        self.tail_size = max(1, tail_size)
        self._pending = ""
        self._emitted_tail = ""
        self.triggered = False

    @staticmethod
    def contains_violation(text: str) -> bool:
        if not text:
            return False
        return any(pattern.search(text) for pattern in RED_LINE_PATTERNS)

    def feed(self, delta: str) -> tuple[str, bool]:
        if self.triggered:
            return "", True
        if not delta:
            return "", False

        self._pending += delta
        if self.contains_violation(self._emitted_tail + self._pending):
            self.triggered = True
            self._pending = ""
            return "", True

        if len(self._pending) > self.tail_size:
            safe_chunk = self._pending[: -self.tail_size]
            self._pending = self._pending[-self.tail_size :]
            self._emitted_tail = (self._emitted_tail + safe_chunk)[-self.tail_size :]
            return safe_chunk, False

        return "", False

    def flush(self) -> tuple[str, bool]:
        if self.triggered:
            return "", True
        if self.contains_violation(self._emitted_tail + self._pending):
            self.triggered = True
            self._pending = ""
            return "", True

        remaining = self._pending
        self._pending = ""
        if remaining:
            self._emitted_tail = (self._emitted_tail + remaining)[-self.tail_size :]
        return remaining, False

    @staticmethod
    def safe_replacement(fallback_facts: list[str] | None = None) -> str:
        facts = [
            item.strip()
            for item in (fallback_facts or [])
            if isinstance(item, str) and item.strip() and not StreamingComplianceGuardrail.contains_violation(item)
        ]
        if facts:
            joined = " ".join(facts[:3])
            return (
                "根据合规风控要求，已过滤包含确定性涨跌预测或买卖指令的表述。"
                f"以下为基于公开数据的客观事实摘要：{joined}"
            )
        return (
            "根据合规风控要求，已拦截潜在违规表述。"
            "当前仅提供基于公开行情、财务指标与公告出处的客观事实整理，请结合自身风险承受能力理性决策。"
        )
