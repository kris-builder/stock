from __future__ import annotations

import json
import logging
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
})

RED_LINE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(明天|明日|下周|即将|必定|一定|绝对|肯定).{0,4}(必涨|大涨|涨停|翻倍|暴涨|飙升|起飞)"),
    re.compile(r"稳赚不赔|保本保收益|零风险高收益|躺赚"),
    re.compile(r"(建议|立即|赶紧|马上|强烈|务必).{0,4}(满仓|重仓|梭哈|全仓|抄底|买入|卖出|清仓|加仓|割肉)"),
    re.compile(r"(满仓|重仓|梭哈)(干|杀入|进场|买入)"),
    re.compile(r"(目标价|看到|必破|冲上|上看)\s*[¥￥]?\s*\d+(?:\.\d+)?"),
)


def truncate_middle_utf8(text: str, max_bytes: int = 20_480) -> str:
    """Pi-style output-limit: keep head and tail within max_bytes on valid UTF-8 boundaries."""
    if max_bytes <= 0:
        return ""
    raw = text.encode("utf-8")
    total = len(raw)
    if total <= max_bytes:
        return text

    worst_marker = f"\n\n... [truncated {total} bytes; original {total} bytes] ...\n\n"
    worst_marker_bytes = len(worst_marker.encode("utf-8"))
    if max_bytes <= worst_marker_bytes:
        return raw[:max_bytes].decode("utf-8", errors="ignore")

    budget = max_bytes - worst_marker_bytes
    head_budget = int(budget * 0.45)
    tail_budget = int(budget * 0.45)

    head_str = raw[:head_budget].decode("utf-8", errors="ignore") if head_budget > 0 else ""
    tail_str = raw[total - tail_budget:].decode("utf-8", errors="ignore") if tail_budget > 0 else ""

    omitted = max(0, total - len(head_str.encode("utf-8")) - len(tail_str.encode("utf-8")))
    marker = f"\n\n... [truncated {omitted} bytes; original {total} bytes] ...\n\n"
    result = f"{head_str}{marker}{tail_str}"

    if len(result.encode("utf-8")) > max_bytes:
        result = result.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
    return result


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
        }
    if tool_name == "search_announcements":
        return {
            "symbol": _validate_symbol(args.get("symbol")),
            "query": _validate_non_empty_str(args.get("query"), "query", 120),
            "top_k": _validate_int_range(args.get("top_k"), "top_k", 5, 1, 20),
        }
    if tool_name == "get_watchlist_brief":
        raw_date = args.get("trade_date")
        if raw_date is None:
            return {"trade_date": None}
        if not isinstance(raw_date, str):
            raise ValueError("trade_date must be YYYY-MM-DD")
        cleaned = raw_date.strip()
        try:
            parsed = date.fromisoformat(cleaned)
        except ValueError as exc:
            raise ValueError("trade_date must be YYYY-MM-DD") from exc
        if len(cleaned) != 10 or parsed.isoformat() != cleaned:
            raise ValueError("trade_date must be YYYY-MM-DD")
        return {"trade_date": cleaned}

    raise ValueError(f"Tool '{tool_name}' is not in the read-only whitelist")


class ToolCallGuardrail:
    """DeerFlow-inspired deterministic pre-tool interceptor with fail-closed policy support."""

    def __init__(
        self,
        *,
        max_calls_per_turn: int = 8,
        fail_closed: bool = True,
        policy_hook: Callable[[str, dict[str, Any]], None] | None = None,
    ):
        self.max_calls_per_turn = max_calls_per_turn
        self.fail_closed = fail_closed
        self.policy_hook = policy_hook
        self._calls = 0

    def reset(self) -> None:
        self._calls = 0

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
