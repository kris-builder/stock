from __future__ import annotations

import asyncio
import json
import logging
import math
import operator
import os
import re
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import aclosing, nullcontext
from dataclasses import dataclass, replace
from typing import Annotated, Any, Protocol, TypedDict
from uuid import uuid4

import anyio
import httpx
import openai
from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from backend.copilot.models import MarketError

from .artifacts import preview_output
from .brief import DISCLAIMER
from .catalog import canonical_symbol
from .chat_store import (
    ChatEntry,
    ChatEntryStore,
    ChatTurn,
    estimate_tokens,
    input_tokens,
)
from .chat_store import env_int as _env_int
from .deadline import deadline_monotonic, deadline_scope, remaining, timeout_for
from .guardrails import (
    HISTORY_TOOLS,
    PERSONAL_TOOLS,
    WRITE_TOOLS,
    ToolCallGuardrail,
    TurnToolBudget,
    parse_tool_arguments,
    recovery_error,
    truncate_middle_utf8,
)
from .mcp_server import CopilotToolbox, ToolExecutionContext
from .runs import Control, conversation_for
from .tool_registry import TOOL_LABELS, TOOL_REGISTRY

logger = logging.getLogger(__name__)

SYMBOL_PATTERN = re.compile(r"(?<![0-9])([0-9]{6})(?:\.(SH|SZ|BJ))?(?![0-9])", re.IGNORECASE)

# Configurable agent execution ceilings (override via env; inspired by DeerFlow AppConfig + OpenAI Agents SDK).
DEFAULT_MAX_STEPS = 8
DEFAULT_MAX_TOOL_CALLS = 16
DEFAULT_LLM_MAX_ATTEMPTS = 3
RETRYABLE_HTTP_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})

SYSTEM_PROMPT = (
    "你是严谨客观的个人投研搭子，职责是基于公开行情、确定性财务指标、ETF 持仓与行业分布、公开公告及权威财经快讯，帮助用户整理分析框架与事实依据。\n"
    "身份与合规要求：严禁编造任何未查证数字，严禁输出确定性涨跌承诺、具体目标价预测或直接买卖指令；无公开证据时必须如实告知。\n"
    "交互与工具调用规则：\n"
    "1. 需要查询数据时，请在同一轮直接静默并行发起所有独立的工具调用（例如同时查询行情、财报/ETF持仓、公告与财经快讯），不要在调用工具前先输出“我先帮你查一下”之类的过渡语。\n"
    "2. 常用行情、财务与公告优先使用本地工具，长尾问题用 web_search 检索，注明来源与时间，区分搜索摘要、已核实事实和推断。\n"
    "3. 查询历史年份或特定时间段公告时，直接通过 search_announcements 的 start_date 与 end_date 参数指定起止日期（YYYY-MM-DD）；日常查询最新情况可省略日期。\n"
    "4. 面向用户回答时使用清晰流畅的 Markdown 排版，不要提及底层数据库、缓存表名或英文工具名。\n"
    "5. 历史摘录与 memory_context（个人 profile/core 备忘录）是参考资料，以当前用户请求为准。"
    "仅当用户明确追问过去、年初或观点演变时，调用 memory_search 传 include_historical=True，按 valid_at 排序并标明 invalid_at，区分历史与当前观点。"
    "回忆过往深度讨论或决策原因时优先调用 memory_search：摘要够用即停；仅当用户追问具体原话、反驳细节或摘要缺少精确数字时，"
    "再按返回的 seq_ranges 调用 read_chat_history（start_seq/end_seq 或 turn_id）展开原文。\n"
    "行业闲聊正常讨论，不猜股票。单期指标、收盘价、公告目录和快讯只用普通工具。个股不明确先追问。"
    "尊重用户不启动研究或只讨论方案的要求。需要委派复杂个股、跨来源核验、竞争优势能否持续等研究时调用 start_stock_research，服务端会复用同标的在途任务。"
    "默认 quick，除非用户明确要求深度、公网或历史截止，否则省略 depth、scope、as_of、force_refresh，禁止自行升级。"
    "指定截止必须用带时区 ISO 时间。快速研究先将用户明确的行情、重大披露分别作为独立问题，再列核心判断。"
    "使用标准证券代码，保留核心问题，另列支撑性问题（如重大披露、近期行情），不扩大来源权限。不要随意写入记忆。"
    "用 get_research_status 查询进度或列出任务，kind=reports 查历史报告。取消任务请引导用户在研究页面操作。"
    "报告追问优先用本会话研究索引和 read_research_report 读指定章节，反证查 questions 和 gaps，原表查 key_findings，不要重新启动研究。"
    "多份报告不明确先问。有新问题时用 start_stock_research 并传 parent_report_id 续研，按新公告重查须给新 as_of。根据工具实际结果自然作答，区分待确认、已排队和已完成。\n"
    "6. 用户明确要求记录、更正或删除个人偏好与研究纪律时直接调用记忆工具（写入与修改即时生效并支持单步撤销）；"
    "用户要求关注某只股票的特定要点或开关轻提醒时，直接调用关注清单提醒工具（update_watchlist_alert），工具成功后向用户确认。"
)

WRAP_UP_PROMPT = (
    "已达到本轮工具查询上限或触发防循环保护。请勿再调用任何工具，"
    "直接基于目前已获取的全部公开数据与证据给出完整、客观的分析总结；未查到的部分请如实说明。"
)


def _is_retryable_llm_error(exc: Exception) -> bool:
    """Mirror OpenAI SDK _should_retry & LangGraph default_retry_on:
    retry network blips + HTTP 408/429/5xx, fail fast on 400/401/403/404."""
    if isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.RemoteProtocolError,
            openai.APITimeoutError,
            openai.APIConnectionError,
            openai.RateLimitError,
            openai.InternalServerError,
        ),
    ):
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code in RETRYABLE_HTTP_STATUS_CODES
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        return exc.response.status_code in RETRYABLE_HTTP_STATUS_CODES
    return False


class ChatLLMProtocol(Protocol):
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]: ...


TOKEN_USAGE_FIELDS = (
    "prompt_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "completion_tokens",
)


def _usage(response, messages, tools, model, ttft_ms) -> dict:
    usage = response.get("usage") or {}
    prompt = usage.get("prompt_tokens")
    if prompt is None:
        prompt = input_tokens(messages, tools)
    hit = usage.get("prompt_cache_hit_tokens", 0)
    completion = usage.get("completion_tokens")
    if completion is None:
        output = [response.get(key) for key in ("content", "reasoning_content", "tool_calls")]
        completion = estimate_tokens(output) if any(output) else 0
    return {
        "prompt_tokens": prompt,
        "prompt_cache_hit_tokens": hit,
        "prompt_cache_miss_tokens": usage.get("prompt_cache_miss_tokens", max(0, prompt - hit)),
        "completion_tokens": completion,
        "ttft_ms": usage.get("ttft_ms", ttft_ms),
        "model": usage.get("model") or model,
    }


class _DeepSeekChatClient:
    """DeepSeek client powered by official openai.OpenAI SDK (max_tokens >= 4096, true SSE streaming)."""

    def __init__(self, *, http_client: httpx.Client | None = None) -> None:
        self.api_key = os.getenv("RESEARCH_DEEPSEEK_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or ""
        self.base_url = (
            os.getenv("RESEARCH_DEEPSEEK_BASE_URL")
            or os.getenv("DEEPSEEK_BASE_URL")
            or "https://api.deepseek.com"
        ).rstrip("/")
        self.model = (
            os.getenv("RESEARCH_DEEPSEEK_MODEL")
            or os.getenv("DEEPSEEK_MODEL")
            or "deepseek-chat"
        )
        self._http_client = http_client

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key.strip())

    def _make_client(self) -> openai.OpenAI:
        kwargs: dict[str, Any] = {
            "api_key": self.api_key,
            "base_url": self.base_url,
            "timeout": openai.Timeout(45.0, connect=10.0, pool=10.0),
            # Disable SDK internal retries so LangGraph RetryPolicy owns backoff/jitter deterministically.
            "max_retries": 0,
        }
        if self._http_client is not None:
            kwargs["http_client"] = self._http_client
        return openai.OpenAI(**kwargs)

    def _create_kwargs(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        stream: bool,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": _env_int("COPILOT_RESERVED_OUTPUT_TOKENS", 4096),
            "temperature": 0.2,
            "stream": stream,
        }
        # OpenAI/DeepSeek APIs reject empty tools=[] arrays; omit key in tool-free wrap-up mode.
        if stream:
            kwargs["stream_options"] = {"include_usage": True}
        if tools:
            kwargs["tools"] = tools
        return kwargs

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        client = self._make_client()
        started = time.perf_counter()
        with (client if self._http_client is None else nullcontext(client)):
            completion = client.chat.completions.create(**self._create_kwargs(messages, tools, stream=False))
        choice = completion.choices[0]
        message = choice.message
        response = {
            "content": message.content or "",
            "finish_reason": getattr(choice, "finish_reason", None),
            "tool_calls": [tc.model_dump(exclude_none=True) for tc in (message.tool_calls or [])],
            "usage": completion.usage.model_dump(exclude_none=True) if completion.usage else {},
        }
        reasoning = getattr(message, "reasoning_content", None)
        if reasoning is not None:
            response["reasoning_content"] = reasoning
        response["actual_prompt_tokens"] = response["usage"].get("prompt_tokens")
        response["usage"] = _usage(
            response, messages, tools, completion.model or self.model,
            int((time.perf_counter() - started) * 1000),
        )
        return response

    def chat_stream(self, messages, tools):
        return _sync_iter(self.achat_stream(messages, tools))

    async def _chunks(self, messages, tools):
        kwargs = self._create_kwargs(messages, tools, stream=True)
        if self._http_client is not None:
            # Compatibility with injected synchronous SDK transports.
            stream = await asyncio.to_thread(self._make_client().chat.completions.create, **kwargs)
            with stream:
                async for chunk in _async_iter(stream):
                    yield chunk
            return
        async with openai.AsyncOpenAI(
            api_key=self.api_key, base_url=self.base_url, max_retries=0,
            timeout=openai.Timeout(remaining(max(45.0, timeout_for("external"))), connect=10.0, pool=10.0),
        ) as client, await client.chat.completions.create(**kwargs) as stream:
            async for chunk in stream:
                yield chunk

    async def achat_stream(self, messages, tools) -> AsyncIterator[dict[str, Any]]:
        content_parts: list[str] = []
        tool_calls_by_index: dict[int, dict[str, Any]] = {}

        started = time.perf_counter()
        reasoning_parts: list[str] = []
        usage = {}
        ttft_ms = None
        model = self.model
        finish_reason = None
        try:
            async with aclosing(self._chunks(messages, tools)) as stream:
                async for chunk in stream:
                    model = chunk.model or model
                    if chunk.usage is not None:
                        usage = chunk.usage.model_dump(exclude_none=True)
                    choices = chunk.choices or []
                    if not choices:
                        continue
                    finish_reason = getattr(choices[0], "finish_reason", None) or finish_reason
                    delta = choices[0].delta
                    if delta is None:
                        continue

                    reasoning = getattr(delta, "reasoning_content", None)
                    if ttft_ms is None and (reasoning or delta.content or delta.tool_calls):
                        ttft_ms = int((time.perf_counter() - started) * 1000)
                    if reasoning:
                        reasoning_parts.append(reasoning)
                    for tc in delta.tool_calls or []:
                        idx = int(tc.index or 0)
                        slot = tool_calls_by_index.setdefault(
                            idx,
                            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                        )
                        if tc.id:
                            slot["id"] = tc.id
                        if tc.function is not None:
                            if tc.function.name:
                                slot["function"]["name"] += tc.function.name
                            if tc.function.arguments:
                                slot["function"]["arguments"] += tc.function.arguments

                    text_delta = delta.content
                    if text_delta:
                        content_parts.append(text_delta)
                        if not tool_calls_by_index:
                            yield {"type": "delta", "delta": text_delta}

        except (httpx.HTTPError, openai.APIError):
            if not tool_calls_by_index:
                if ttft_ms is not None:
                    partial = {
                        "content": "".join(content_parts), "reasoning_content": "".join(reasoning_parts),
                        "usage": usage,
                    }
                    yield {"type": "partial_usage", "usage": _usage(partial, messages, tools, model, ttft_ms)}
                raise
            finish_reason = None

        assembled_calls = [tool_calls_by_index[idx] for idx in sorted(tool_calls_by_index)]
        response = {
            "type": "done",
            "content": "".join(content_parts),
            "tool_calls": assembled_calls,
            "finish_reason": finish_reason,
            "stream_complete": finish_reason is not None,
            "actual_prompt_tokens": usage.get("prompt_tokens"),
            "usage": usage,
        }
        if reasoning_parts:
            response["reasoning_content"] = "".join(reasoning_parts)
        response["usage"] = _usage(response, messages, tools, model, ttft_ms)
        yield response


def _sync_iter(stream):
    """Drive a single async iterator on a private loop for legacy sync callers."""
    with asyncio.Runner() as runner:
        try:
            while True:
                try:
                    frame = runner.run(anext(stream))
                except StopAsyncIteration:
                    return
                yield frame
        finally:
            runner.run(stream.aclose())


async def _async_iter(stream):
    iterator = iter(stream)
    while (item := await asyncio.to_thread(next, iterator, None)) is not None:
        yield item


@dataclass
class _TurnRuntime:
    turn: ChatTurn
    control: Control
    llm: ChatLLMProtocol | None
    tool_schemas: list[dict]
    execution_context: ToolExecutionContext
    expires_at: float

    async def run_sync(self, fn, *args, **kwargs):
        # to_thread copies the context. Bind only for this call, never across SSE yields.
        token = deadline_monotonic.set(self.expires_at)
        try:
            return await asyncio.to_thread(fn, *args, **kwargs)
        finally:
            deadline_monotonic.reset(token)


class AgentState(TypedDict, total=False):
    message: str
    symbol: str | None
    messages: Annotated[list[dict[str, Any]], operator.add]
    research: dict
    pending_tool_calls: list[dict[str, Any]]
    citations: Annotated[list[dict], operator.add]
    step: int
    mode: str
    final_reasoning: str | None
    tool_calls_count: int
    call_fingerprints: dict[str, int]
    loop_warning: str | None
    loop_hard_stopped: bool
    remaining_tool_budget: int
    turn_usage: dict
    transient_attempts: int
    consecutive_bad_batches: int
    applied_mask_seq: int
    calibration: float


def _record_usage(state, usage):
    total = state["turn_usage"].copy()
    if not total:
        total.update(usage)
    else:
        for key in TOKEN_USAGE_FIELDS:
            total[key] += usage[key]
    state["turn_usage"] = total
    get_stream_writer()({"type": "usage", "usage": total})


def _sse_frame(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _extract_symbols_from_text(text: str) -> list[str]:
    symbols = {}
    for match in SYMBOL_PATTERN.finditer(text.upper()):
        try:
            symbols[canonical_symbol(match.group())] = None
        except MarketError:
            continue
    return list(symbols)


def _extract_symbol_from_text(text: str) -> str | None:
    return next(iter(_extract_symbols_from_text(text)), None)


def _normalize_tool_call(raw: dict[str, Any]) -> dict[str, Any]:
    function = raw.get("function")
    fields = function if isinstance(function, dict) else raw
    name = fields.get("name")
    arguments = fields.get("arguments", "{}")
    parse_error = None
    try:
        parsed = parse_tool_arguments(arguments)
    except (ValueError, TypeError, RecursionError) as exc:
        parsed = None
        parse_error = str(exc)
    return {
        "id": raw.get("id"),
        "name": name if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) else "unknown",
        "arguments": parsed,
        "parse_error": parse_error,
        "raw_arguments": arguments,
    }


def _valid_tool_call_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value))
        and value.lower() not in {"none", "null", "undefined", "missing", "missing_tool_call_id", "unknown"}
    )


def _tool_batch_error(response: dict, calls: list[dict]) -> tuple[str, str] | None:
    terminal = response.get("finish_reason")
    if terminal is None or response.get("stream_complete") is False:
        return "TOOL_CALL_MISSING_FINISH_REASON", "Model did not finish the tool batch"
    if terminal == "length":
        return "TOOL_CALL_TRUNCATED", "Model reached its output limit before completing tool calls"
    if terminal not in ("tool_calls", "stop"):
        return "TOOL_CALL_ABORTED_TERMINAL_STATE", f"Model ended the batch with finish_reason={terminal}"
    ids = [call["id"] for call in calls]
    if not all(map(_valid_tool_call_id, ids)):
        return "INVALID_TOOL_CALL_ID", "Tool batch contains a missing or invalid call ID"
    if len(ids) != len(set(ids)):
        return "DUPLICATE_TOOL_CALL_ID", "Tool batch contains a duplicate call ID"
    return None


class _ChatStream(Iterator[str]):
    def __init__(self, stream):
        self.frames = _sync_iter(stream)
        self.first = next(self.frames)  # Acquire the lease before returning to the caller.

    def __next__(self):
        if self.first is not None:
            frame, self.first = self.first, None
            return frame
        return next(self.frames)

    def close(self):
        self.first = None
        self.frames.close()


class CopilotAgent:
    """LangGraph-driven single-agent copilot with pre-tool guardrails and true SSE streaming."""

    def __init__(
        self,
        toolbox: CopilotToolbox,
        chat_store: ChatEntryStore,
        *,
        chat_llm: ChatLLMProtocol | None = None,
        tool_policy_hook: Callable[[str, dict[str, Any]], None] | None = None,
        max_steps: int | None = None,
        max_calls_per_turn: int | None = None,
        checkpointer=None,
    ):
        self.toolbox = toolbox
        self.chat_store = chat_store
        self.chat_llm = chat_llm
        self.tool_policy_hook = tool_policy_hook
        self.max_steps = max_steps if max_steps is not None else _env_int("COPILOT_MAX_STEPS", DEFAULT_MAX_STEPS)
        self.max_calls_per_turn = (
            max_calls_per_turn
            if max_calls_per_turn is not None
            else _env_int("COPILOT_MAX_TOOL_CALLS", DEFAULT_MAX_TOOL_CALLS)
        )

        self.max_attempts = _env_int("COPILOT_LLM_MAX_ATTEMPTS", DEFAULT_LLM_MAX_ATTEMPTS)
        graph = StateGraph(AgentState)
        graph.add_node("agent", self._agent, retry_policy=RetryPolicy(
            initial_interval=0.5, backoff_factor=2.0, max_interval=5.0,
            max_attempts=self.max_attempts, jitter=True, retry_on=_is_retryable_llm_error,
        ))
        graph.add_node("tools", self._tools)
        graph.add_edge(START, "agent")
        graph.add_conditional_edges(
            "agent", lambda state: "tools" if state.get("pending_tool_calls") else END, ["tools", END]
        )
        graph.add_conditional_edges(
            "tools", lambda state: "agent" if state["mode"] == "llm" else END, ["agent", END]
        )
        self.checkpointer = checkpointer
        self.graph = graph.compile(checkpointer=checkpointer)

    def _resolve_llm(self) -> ChatLLMProtocol | None:
        if self.chat_llm is not None:
            return self.chat_llm
        client = _DeepSeekChatClient()
        return client if client.is_configured else None

    def _resolve_symbol_deterministic(self, message: str) -> str | None:
        extracted = _extract_symbol_from_text(message)
        if extracted is not None:
            return extracted
        try:
            for item in self.toolbox.service.watchlist.list().get("items") or []:
                name = item.get("name") or ""
                if name and (name in message or (len(name) >= 2 and name[-2:] in message)):
                    return item["symbol"]
        except Exception:
            logger.debug("Provider failed",exc_info=True)
            logger.debug("Watchlist lookup skipped during deterministic symbol resolution")
        return None

    def _plan_deterministic(self, state: AgentState) -> list[dict[str, Any]]:
        message = state["message"]
        symbols = _extract_symbols_from_text(message)
        symbol = symbols[0] if symbols else state.get("symbol") or self._resolve_symbol_deterministic(message)
        lowered = message.lower()

        calls: list[dict[str, Any]] = []
        if any(kw in message for kw in ("简报", "异动", "自选", "日报", "盘后")):
            calls.append({"id": f"call_{uuid4().hex[:12]}", "name": "get_watchlist_brief", "arguments": {}})

        if symbol is not None:
            want_fin = any(kw in lowered for kw in ("财报", "业绩", "roe", "净利", "毛利", "现金流", "雷", "拆解", "季报", "年报"))
            want_ann = any(kw in message for kw in ("公告", "研报", "催化", "为什么", "原因", "订单", "增减持", "雷", "财报"))
            want_mkt = any(kw in lowered for kw in ("行情", "走势", "k线", "股价", "成交量", "放量", "涨", "跌"))

            if want_mkt or (not want_fin and not want_ann and not calls):
                calls.append({"id": f"call_{uuid4().hex[:12]}", "name": "get_market_snapshot", "arguments": {"symbol": symbol, "days": 30}})
            if want_fin or (not want_mkt and not want_ann and not calls):
                calls.append({"id": f"call_{uuid4().hex[:12]}", "name": "get_financial_metrics", "arguments": {"symbol": symbol, "periods": 4}})
            if want_ann or (not want_mkt and not want_fin and not calls):
                ann_terms = ["公告", "报告", "营业收入", "净利润", "现金流", "业绩"]
                if "三季报" in message or "季报" in message:
                    ann_terms.insert(0, "季度报告")
                if "年报" in message:
                    ann_terms.insert(0, "年度报告")
                if "订单" in message:
                    ann_terms.insert(0, "订单")
                if "增减持" in message:
                    ann_terms.insert(0, "增减持")
                calls.append({
                    "id": f"call_{uuid4().hex[:12]}",
                    "name": "search_announcements",
                    "arguments": {"symbol": symbol, "query": " ".join(ann_terms)[:120], "top_k": 5},
                })
        elif not calls:
            query = message.strip()[:120] or "600519"
            calls.append({"id": f"call_{uuid4().hex[:12]}", "name": "search_symbol", "arguments": {"query": query, "limit": 5}})

        templates = [call for call in calls if "symbol" in call["arguments"]]
        for other in symbols[1:]:
            for call in templates:
                if len(calls) >= self.max_calls_per_turn:
                    return calls
                calls.append({**call, "id": f"call_{uuid4().hex[:12]}",
                              "arguments": {**call["arguments"], "symbol": other}})
        return calls

    @staticmethod
    def _collect_citations(tool_name, data, citations):
        from datetime import datetime

        from .market import SHANGHAI
        from .research_sources import stamp, visible

        if not isinstance(data, dict) or data.get("status", "OK") != "OK":
            return
        end = datetime.now(SHANGHAI)

        def timestamp(value):
            instant = stamp(value)
            if not isinstance(instant, datetime):
                raise TypeError
            return instant if instant.tzinfo else instant.replace(tzinfo=SHANGHAI)

        def add(ref, source=None):
            if not isinstance(ref, dict):
                return
            name = ref.get("source_name") or source
            url = ref.get("source_url")
            published = ref.get("published_at") or ref.get("retrieved_at")
            if not all(isinstance(x, str) and x.strip() for x in (ref.get("title"), name, url, published)):
                return
            if not url.startswith(("https://", "http://", "/api/copilot/")):
                return
            try:
                instant = timestamp(ref.get("published_instant") or published)
                precision = ref.get("published_precision") if ref.get("published_at") else "retrieved_at"
                # A completed daily bar has a trading date, not a disclosure timestamp.
                if tool_name == "get_market_snapshot":
                    if instant > end:
                        return
                elif not visible(instant, end, precision):
                    return
            except (TypeError, ValueError, OverflowError):
                return
            citation = {"title": ref["title"], "published_at": published, "source_name": name, "source_url": url}
            if citation not in citations:
                citations.append(citation)

        symbol = data.get("symbol")
        if tool_name == "read_research_report":
            try:
                if data.get("as_of"):
                    end = min(end, timestamp(data["as_of"]))
            except (TypeError, ValueError, OverflowError):
                return
            refs = data.get("evidence_refs")
            if isinstance(refs, list):
                for ref in refs:
                    add(ref, "研究报告")
        elif tool_name == "get_market_snapshot":
            bar, count = data.get("latest_bar"), data.get("bars_count")
            if symbol and isinstance(bar, dict) and isinstance(count, int) and count > 0:
                add({"title": f"{symbol} 日线", "published_at": bar.get("trade_date"),
                     "source_url": f"/api/copilot/market/bars/{symbol}?days={count}"}, data.get("source") or "行情")
        elif tool_name == "get_financial_metrics":
            if data.get("asset_type") == "etf" and symbol:
                add({"title": f"{data.get('name') or symbol}（{symbol}）基金持仓与行业配置",
                     "published_at": data.get("as_of"), "source_url": data.get("source_url")}, "东方财富基金档案")
            else:
                add(data.get("citation"))
        elif tool_name in {"get_market_news", "search_announcements", "get_watchlist_brief", "web_search"}:
            items = data.get("items")
            if not isinstance(items, list):
                return
            for item in items[:10]:
                if not isinstance(item, dict) or (symbol and item.get("symbol", symbol) != symbol):
                    continue
                if item.get("content_kind") in ("directory_placeholder", "legacy_unverified", "snippet_only"):
                    continue
                if tool_name == "get_watchlist_brief":
                    refs = item.get("citations")
                    if isinstance(refs, list) and "巨潮资讯网法定信息披露" not in str(item.get("attribution")):
                        for ref in refs:
                            add(ref)
                elif tool_name == "web_search":
                    add(item, item.get("source_domain") or item.get("provider") or data.get("provider"))
                elif "巨潮资讯网法定信息披露" not in str(item.get("context_excerpt") or item.get("excerpt")):
                    add(item)

    async def _model_events(self, rt, messages, tools):
        llm, control = rt.llm, rt.control
        control.check()
        if callable(getattr(llm, "achat_stream", None)):
            loop, task = asyncio.get_running_loop(), asyncio.current_task()
            control.bind(lambda: loop.call_soon_threadsafe(task.cancel))
            try:
                async with aclosing(llm.achat_stream(messages, tools)) as stream:
                    async for item in stream:
                        yield item
            except asyncio.CancelledError:
                control.check()
                raise
            finally:
                control.bind(None)
        elif callable(getattr(llm, "chat_stream", None)):
            stream = await rt.run_sync(llm.chat_stream, messages, tools)
            close = getattr(stream, "close", None)
            control.bind(close)
            try:
                async for item in _async_iter(stream):
                    yield item
            finally:
                control.bind(None)
                if close and not control.cancelled.is_set():
                    await rt.run_sync(close)
        else:
            response = await rt.run_sync(llm.chat, messages, tools)
            yield {**response, "type": "done", "content": (response.get("content") or "").strip()}

    async def _model_response(self, rt, state, messages, tools):
        writer = get_stream_writer()
        started = time.perf_counter()
        model = getattr(rt.llm, "model", type(rt.llm).__name__)
        ttft_ms = partial_usage = response = None
        deltas = []
        try:
            with deadline_scope(rt.expires_at - time.monotonic()):
                async with (
                    asyncio.timeout(remaining(float("inf"))),
                    aclosing(self._model_events(rt, messages, tools)) as events,
                ):
                    async for item in events:
                        rt.control.check()
                        if item["type"] == "delta" and item.get("delta"):
                            if ttft_ms is None:
                                ttft_ms = int((time.perf_counter() - started) * 1000)
                            deltas.append(item["delta"])
                            writer({"type": "token", "delta": item["delta"]})
                        elif item["type"] == "partial_usage":
                            partial_usage = item["usage"]
                        elif item["type"] == "done":
                            response = item
            if response is None:
                raise RuntimeError("Model stream ended without a final response")
        except TimeoutError:
            raise
        except Exception as exc:
            rt.control.check()
            if deltas or partial_usage:
                _record_usage(state, partial_usage or _usage(
                    {"content": "".join(deltas)}, messages, tools, model, ttft_ms
                ))
                # Never retry a response that has already reached the client.
                raise MarketError(502, "TURN_FAILED", "Model stream interrupted") from exc
            if _is_retryable_llm_error(exc):
                state["transient_attempts"] += 1
                if state["transient_attempts"] < self.max_attempts:
                    raise
            logger.warning("Model unavailable (%s), using local tools", type(exc).__name__)
            return None

        state["transient_attempts"] = 0
        response["content"] = response.get("content") or "".join(deltas)
        _record_usage(state, _usage(response, messages, tools, model,
                               ttft_ms if ttft_ms is not None else int((time.perf_counter() - started) * 1000)))
        actual = response.get("actual_prompt_tokens", (response.get("usage") or {}).get("prompt_tokens"))
        if isinstance(actual, (int, float)) and math.isfinite(actual) and actual > 0:
            state["calibration"] = min(2.5, max(0.5, actual / max(1, input_tokens(messages, tools))))
        if not response.get("tool_calls"):
            if response.get("stream_complete") is False:
                raise MarketError(502, "TURN_FAILED", "Model stream interrupted")
            if not deltas and response["content"]:
                for chunk in response.get("chunks") or [response["content"]]:
                    writer({"type": "token", "delta": chunk})
        return response

    def _guard(self, state):
        return ToolCallGuardrail(max_calls_per_turn=self.max_calls_per_turn,
                                 policy_hook=self.tool_policy_hook).restore(state)

    async def _agent(self, state: AgentState, config: RunnableConfig) -> dict:
        guard = self._guard(state)
        result = await self._agent_step(state, config, guard)
        return {
            **result, **guard.snapshot(), "turn_usage": state["turn_usage"],
            "transient_attempts": state["transient_attempts"], "calibration": state["calibration"],
            "applied_mask_seq": state["applied_mask_seq"], "consecutive_bad_batches": state["consecutive_bad_batches"],
        }

    async def _agent_step(self, state, config, guard):
        rt: _TurnRuntime = config["configurable"]["runtime"]
        rt.control.check()
        step = state.get("step", 0)
        wrap = (
            step >= self.max_steps or guard.loop_hard_stopped or guard.calls_exhausted
            or state["consecutive_bad_batches"] >= _env_int("COPILOT_MAX_CONSECUTIVE_TRUNCATED_TOOL_BATCHES", 2)
        )
        if rt.llm is not None:
            messages = list(state["messages"])
            warning = guard.consume_loop_warning()
            if wrap or warning:
                messages.append({"role": "user", "content": WRAP_UP_PROMPT if wrap else warning})
            tools = [] if wrap else rt.tool_schemas
            for index, message in enumerate(messages):
                if 0 < message.get("_mask_group_seq", 0) <= state["applied_mask_seq"]:
                    messages[index] = dict(message, content=message["_mask_content"])
            messages, mask_seq = await rt.run_sync(
                self.chat_store.apply_emergency_mask, rt.turn, messages, tools, state["calibration"]
            )
            state["applied_mask_seq"] = max(state["applied_mask_seq"], mask_seq)
            response = await self._model_response(rt, state, messages, tools)
            if response is not None:
                if response.get("tool_calls") and not wrap:
                    return await self._tool_request(rt, state, response)
                return {"pending_tool_calls": [], "final_reasoning": response.get("reasoning_content")}
        if not step and not wrap:
            return {"mode": "deterministic", "pending_tool_calls": await rt.run_sync(self._plan_deterministic, state)}
        return {"pending_tool_calls": []}

    async def _tool_request(self, rt, state, resp):
        raw_calls = resp["tool_calls"]
        reasoning = resp.get("reasoning_content")
        normalized = [_normalize_tool_call(call) for call in raw_calls]
        batch_error = _tool_batch_error(resp, normalized)
        state["consecutive_bad_batches"] = state["consecutive_bad_batches"] + 1 if batch_error else 0
        protocol_calls = []
        assigned_ids = set()
        for call in normalized:
            if batch_error:
                # Rejected batches still need unambiguous IDs in the model protocol.
                if not _valid_tool_call_id(call["id"]) or call["id"] in assigned_ids:
                    call["id"] = f"recovery_{uuid4().hex}"
                call["batch_error"] = batch_error
            assigned_ids.add(call["id"])
            args = call["raw_arguments"]
            safe_args = "{}"
            if not call["parse_error"] and (not isinstance(args, str) or args.strip()):
                safe_args = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
            protocol_calls.append({
                "id": call["id"], "type": "function",
                "function": {"name": call["name"], "arguments": safe_args},
            })
        content = resp.get("content") or ""
        protocol = {"tool_calls": protocol_calls}
        if reasoning is not None:
            protocol["reasoning_content"] = reasoning
        # Serialize the raw provider payload as a string so malformed JSON remains auditable.
        payload = {
            **protocol, "raw_tool_calls": json.dumps(raw_calls, ensure_ascii=True),
            "finish_reason": resp.get("finish_reason"),
        }
        await rt.run_sync(
            self.chat_store.append, rt.turn.conversation_id, rt.turn.turn_id, "assistant_tool_call", "",
            payload=payload,
        )
        return {
            "mode": "llm", "pending_tool_calls": normalized,
            "messages": [{"role": "assistant", "content": content, **protocol}],
        }

    async def _tools(self, state: AgentState, config: RunnableConfig) -> dict:
        rt: _TurnRuntime = config["configurable"]["runtime"]
        writer = get_stream_writer()
        calls = state["pending_tool_calls"]
        slots = [None] * len(calls)
        approved = []
        requested = _extract_symbols_from_text(state["message"])
        guard = self._guard(state)
        for index, call in enumerate(calls):
            rt.control.check()
            name, call_id = call["name"], call["id"]
            args = call.get("arguments")
            writer({"type": "tool_event", "event": "tool_start", "data": {
                "tool_call_id": call_id, "tool_name": name, "args": args if isinstance(args, dict) else {},
                "label": TOOL_LABELS.get(name, f"正在调用 {name}..."),
            }})
            error = call.get("batch_error")
            if error:
                message = {"role": "tool", "tool_call_id": call_id, "name": name,
                           "content": recovery_error(*error, call_id)}
            else:
                decision = guard.check(call_id, name, args, parse_error=call.get("parse_error"))
                if decision.allowed:
                    approved.append((index, decision.args))
                    continue
                message = decision.tool_message
            outcome = {"tool_call_id": call_id, "tool_name": name, "status": "blocked",
                       "source": None, "as_of": None, "duration_ms": 1}
            slots[index] = (message, outcome, [], None)
            writer({"type": "tool_event", "event": "tool_end", "data": outcome})

        workers = asyncio.Semaphore(4)

        async def execute(index, args):
            async with workers:
                rt.control.check()
                result = await rt.run_sync(self._execute_one, rt, calls[index], args, requested)
            rt.control.check()
            slots[index] = result
            writer({"type": "tool_event", "event": "tool_end", "data": result[1]})

        if any(call["name"] in WRITE_TOOLS for call in calls):
            for item in approved:
                await execute(*item)
        else:
            tasks = [asyncio.create_task(execute(*item)) for item in approved]
            try:
                await asyncio.gather(*tasks)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

        # Completion order is visible on SSE, protocol and persistence stay in request order.
        rt.control.check()
        result = await rt.run_sync(self._store_results, rt, state, slots)
        return {**result, **guard.snapshot()}

    def _execute_one(self, rt, call, args, requested):
        name, call_id = call["name"], call["id"]
        started = time.perf_counter()
        citations = []
        research = None
        kwargs = {}
        if name in HISTORY_TOOLS:
            kwargs["context"] = rt.execution_context
        elif name in PERSONAL_TOOLS:
            kwargs["context"] = replace(rt.execution_context, tool_call_id=call_id)
        message = {"role": "tool", "tool_call_id": call_id, "name": name}
        outcome = {"tool_call_id": call_id, "tool_name": name, "source": None, "as_of": None}
        rt.control.check()
        try:
            result = self.toolbox.execute(name, args, **kwargs)
        except Exception as exc:
            logger.debug("Tool failed", exc_info=True)
            outcome["status"] = "error"
            code = exc.code if isinstance(exc, MarketError) else "TOOL_EXECUTION_FAILED"
            message["content"] = recovery_error(code, str(exc), call_id)
        else:
            outcome.update(status="ok", source=result.source, as_of=result.as_of)
            message["content"] = getattr(result, "raw_text", None) or result.text
            if not requested or not result.data.get("symbol") or result.data["symbol"] in requested:
                self._collect_citations(name, result.data, citations)
            if TOOL_REGISTRY[name].group == "research":
                research = result.data
        outcome["duration_ms"] = max(1, int((time.perf_counter() - started) * 1000))
        return message, outcome, citations, research

    def _store_results(self, rt, state, slots):
        turn, budget = rt.turn, TurnToolBudget(state["remaining_tool_budget"])
        entries, new_messages = [], []
        citations = []
        research = state.get("research")
        for msg, outcome, refs, data in slots:
            citations.extend(refs)
            if data:
                research = data
            payload = {key: outcome[key] for key in ("tool_call_id", "tool_name", "status", "source", "as_of")}
            payload["model_call"] = state.get("mode") == "llm"
            entry_id = self.chat_store.allocate_entry_id()
            stored = msg["content"]
            projection = stored
            max_bytes = _env_int("COPILOT_TOOL_OUTPUT_MAX_BYTES", self.toolbox.max_output_bytes)
            if len(stored.encode("utf-8")) > max_bytes:
                if msg["name"] in HISTORY_TOOLS:
                    # Retrieval results already have stable source cursors and must not recursively externalize.
                    stored = truncate_middle_utf8(stored, max_bytes) if msg["name"] != "read_cached_output" else stored
                else:
                    try:
                        artifact_id = self.toolbox.service.artifact_store.put(stored)
                    except OSError:
                        logger.warning("Artifact write failed for %s", msg["name"], exc_info=True)
                        stored = truncate_middle_utf8(stored, max_bytes)
                    else:
                        stored, metadata = preview_output(stored, msg["name"], artifact_id)
                        payload.update(metadata, artifact_id=artifact_id)
                projection = stored
            if outcome["status"] == "ok":
                pointer = {"artifact_id": payload["artifact_id"]} if "artifact_id" in payload else {"entry_id": str(entry_id)}
                projection = budget.settle(projection, pointer=pointer)
            if projection != stored:
                payload["model_content"] = projection
            entries.append(ChatEntry("tool_result", stored, payload, entry_id=entry_id))
            new_messages.append(dict(msg, content=projection))
        first_seq = self.chat_store.append_batch(turn.conversation_id, turn.turn_id, entries)
        group_seq = first_seq + len(entries) - 1
        for msg, entry in zip(new_messages, entries, strict=True):
            mask = self.chat_store.masked_content(msg["content"], entry.entry_id, entry.payload)
            if mask:
                msg.update(_mask_content=mask, _mask_group_seq=group_seq)
        return {
            "messages": new_messages, "pending_tool_calls": [], "step": state.get("step", 0) + 1,
            "research": research, "citations": citations, "remaining_tool_budget": budget.remaining,
        }

    def stream_chat(self, message: str, symbol=None, session_id=None, **kwargs) -> _ChatStream:
        return _ChatStream(self.astream_chat(message, symbol, session_id, **kwargs))

    def _begin_turn(self, owner_id, conversation_id, message, symbol, request_id):
        self.toolbox.service.ready()
        return self.toolbox.service.runs.begin_turn_with_lease(
            owner_id, conversation_for(owner_id, conversation_id), message, symbol, request_id
        )

    @staticmethod
    def _card(state):
        citations = []
        for ref in state.get("citations", []):
            if ref not in citations:
                citations.append(ref)
        card = {
            "citations": citations,
            "follow_ups": ["查看该标的近 30 日行情与放量情况", "查看最新财报核心指标与现金流表现"]
            if citations else [],
            "disclaimer": DISCLAIMER,
        }
        if research := state.get("research"):
            card["research"] = {
                k: v for k, v in research.items()
                if k not in ("verified_findings", "evidence_refs", "sections")
                and not (k == "items" and research.get("section"))
            }
        return card

    async def astream_chat(
        self,
        message: str,
        symbol: str | None = None,
        session_id: str | None = None,
        *,
        conversation_id: str | None = None,
        request_id: str | None = None,
        owner_id: str = "default",
    ) -> AsyncIterator[str]:
        started = time.perf_counter()
        expires_at = min(deadline_monotonic.get(), time.monotonic() + timeout_for("turn"))
        conversation = conversation_id or session_id or "main"
        symbol = canonical_symbol(symbol) if symbol else None
        runs = self.toolbox.service.runs
        usage = {}
        finished = False
        with anyio.CancelScope(shield=True), deadline_scope(expires_at - time.monotonic()):
            turn = await asyncio.to_thread(self._begin_turn, owner_id, conversation, message, symbol, request_id)
        try:
            control = runs.local.get(turn.turn_id)
            if control is None:
                raise MarketError(409, "RUN_CANCELLED", "Execution no longer active")
            yield _sse_frame("agent_start", {
                "run_id": turn.turn_id, "session_id": session_id or conversation, "conversation_id": conversation,
                "turn_id": turn.turn_id, "epoch_seq": turn.epoch_seq, "epoch_rotated": turn.epoch_rotated,
            })
            rt = _TurnRuntime(
                turn=turn, control=control,
                llm=self._resolve_llm(), tool_schemas=self.toolbox.openai_tool_schemas(),
                execution_context=ToolExecutionContext(turn.conversation_id, turn.turn_id, turn.epoch_seq, owner_id),
                expires_at=min(expires_at, control.deadline),
            )
            state = AgentState(
                message=message, symbol=symbol, messages=turn.messages, step=0,
                tool_calls_count=0, call_fingerprints={}, turn_usage={}, transient_attempts=0,
                consecutive_bad_batches=0, applied_mask_seq=0, calibration=turn.token_calibration,
                remaining_tool_budget=_env_int("COPILOT_TURN_TOOL_OUTPUT_MAX_TOKENS", 16000),
            )
            events = self.graph.astream(
                state, stream_mode=["values", "custom"],
                config={"configurable": {"runtime": rt, "thread_id": f"chat:{turn.turn_id}"}, "recursion_limit": max(25, self.max_steps * 2 + 6)},
            )
            first_visible_ms = None
            async with aclosing(events):
                async for kind, data in events:
                    control.check()
                    if kind == "values":
                        state = data
                        usage = state["turn_usage"].copy()
                    elif data["type"] == "usage":
                        usage = data["usage"].copy()
                    elif data["type"] == "token":
                        if first_visible_ms is None:
                            first_visible_ms = int((time.perf_counter() - started) * 1000)
                        control.fragments.append(data["delta"])
                        yield _sse_frame("token", {"delta": data["delta"]})
                    elif data["type"] == "tool_event":
                        yield _sse_frame(data["event"], data["data"])

            control.check()
            card = self._card(state)
            usage["visible_ttft_ms"] = (
                first_visible_ms if first_visible_ms is not None else int((time.perf_counter() - started) * 1000)
            )
            if not control.fragments:
                text = ("已获取公开资料，请查看下方来源。" if card["citations"]
                        else "暂未查到相关标的的公开行情、财报或公告数据证据，无法给出进一步分析。")
                control.fragments.append(text)
                yield _sse_frame("token", {"delta": text})
            if "prompt_tokens" not in usage:
                usage.update({key: 0 for key in TOKEN_USAGE_FIELDS}, ttft_ms=None, model=None)
            payload = {
                "card": card, "symbol": symbol or _extract_symbol_from_text(message),
                "token_calibration": state["calibration"],
            }
            if state.get("final_reasoning") is not None:
                payload["reasoning_content"] = state["final_reasoning"]
            control.check()
            final = ChatEntry("assistant_final", "".join(control.fragments), payload, usage)
            finished = await rt.run_sync(runs.finalize_chat_run, turn, final)
            if not finished:
                raise MarketError(409, "RUN_CANCELLED", "Execution no longer active")
            if owner_id == "default":
                await rt.run_sync(self.toolbox.service.schedule_dreaming, turn.conversation_id)
            yield _sse_frame("card", card)
            yield _sse_frame("done", {
                "run_id": turn.turn_id, "evidence_count": len(card["citations"]), "compliance_triggered": False,
                "duration_ms": max(1, int((time.perf_counter() - started) * 1000)), "usage": usage,
            })
        except Exception as exc:
            code = exc.code if isinstance(exc, MarketError) else "TURN_FAILED"
            if code != "RUN_CANCELLED":
                logger.exception("Copilot turn failed (%s)", turn.turn_id)
            if not finished:
                failure = ChatEntry("turn_failed", payload={"error": code, "reason": type(exc).__name__}, usage=usage)
                await asyncio.to_thread(runs.finalize_chat_run, turn, failure)
                finished = True
            yield _sse_frame("error", {"code": code, "turn_id": turn.turn_id})
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    if not finished:
                        failure = ChatEntry("turn_failed", payload={"error": "stream_closed"}, usage=usage)
                        await asyncio.to_thread(runs.finalize_chat_run, turn, failure)
                finally:
                    if self.checkpointer is not None:
                        try:
                            await self.checkpointer.adelete_thread(f"chat:{turn.turn_id}")
                        except Exception:
                            logger.exception("Could not remove chat checkpoint %s", turn.turn_id)
