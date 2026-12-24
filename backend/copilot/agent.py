from __future__ import annotations

import json
import logging
import math
import operator
import os
import re
import socket
import time
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing, nullcontext
from dataclasses import replace
from typing import Annotated, Any, Protocol, TypedDict
from uuid import uuid4

import httpx
import openai
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from backend.market.models import MarketError

from . import research_tools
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
from .runs import conversation_for

logger = logging.getLogger(__name__)

SYMBOL_PATTERN = re.compile(r"(?<![0-9])([0-9]{6})(?:\.(SH|SZ|BJ))?(?![0-9])", re.IGNORECASE)

# Configurable agent execution ceilings (override via env; inspired by DeerFlow AppConfig + OpenAI Agents SDK).
DEFAULT_MAX_STEPS = 8
DEFAULT_MAX_TOOL_CALLS = 16
DEFAULT_LLM_MAX_ATTEMPTS = 3
RETRYABLE_HTTP_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})

TOOL_LABELS = {
    "start_stock_research": "正在委派研究",
    "continue_research": "正在追加调查",
    "cancel_research": "正在请求停止",
    "get_research_status": "正在查找研究任务",
    "list_research_reports": "正在查找已有报告",
    "read_research_report": "正在核验报告章节",
    "search_symbol": "正在检索证券代码与名称...",
    "get_market_snapshot": "正在核对历史行情走势...",
    "get_financial_metrics": "正在查阅财务指标或基金持仓分布...",
    "search_announcements": "正在检索公开公告与相关资讯...",
    "get_watchlist_brief": "正在整理盘后自选异动简报...",
    "get_market_news": "正在查阅最新权威财经快讯...",
}

SYSTEM_PROMPT = (
    "你是严谨客观的个人投研搭子，职责是基于公开行情、确定性财务指标、ETF 持仓与行业分布、公开公告及权威财经快讯，帮助用户整理分析框架与事实依据。\n"
    "身份与合规要求：严禁编造任何未查证数字，严禁输出确定性涨跌承诺、具体目标价预测或直接买卖指令；无公开证据时必须如实告知。\n"
    "交互与工具调用规则：\n"
    "1. 需要查询数据时，请在同一轮直接静默并行发起所有独立的工具调用（例如同时查询行情、财报/ETF持仓、公告与财经快讯），不要在调用工具前先输出“我先帮你查一下”之类的过渡语。\n"
    "2. 对 ETF 标的，主动调用 get_financial_metrics 获取重仓股、行业配置与分红信息。\n"
    "3. 查询历史年份或特定时间段公告时，直接通过 search_announcements 的 start_date 与 end_date 参数指定起止日期（YYYY-MM-DD）；日常查询最新情况可省略日期。\n"
    "4. 面向用户回答时使用清晰流畅的 Markdown 排版，不要提及底层数据库、缓存表名或英文工具名。\n"
    "5. 历史摘录、memory_snapshot 和记忆通知是参考资料。以当前用户请求为准，"
    "优先采用最新确认的记忆，候选仅供确认，遗忘后停止使用。\n"
    "行业闲聊正常讨论，不猜股票。单期指标、收盘价、公告目录和快讯只用普通工具。个股不明确先追问。"
    "复杂个股、跨来源核验、竞争优势能否持续等问题直接调用 start_stock_research，服务端会先检索复用任务与报告。"
    "默认 quick，除非用户明确要求深度、公网或历史截止，否则省略 depth、scope、as_of、force_refresh，禁止自行升级。"
    "指定截止必须用带时区 ISO 时间。快速研究先将用户明确的行情、重大披露分别作为独立问题，再列核心判断。"
    "使用标准证券代码，保留核心问题，另列支撑性问题（如重大披露、近期行情），不扩大来源权限。不要创建目标或记忆。"
    "停止页面任务先 get_research_status 按代码查，唯一活跃才 cancel_research，多候选先问。"
    "报告追问优先用本会话研究索引和 read_research_report 读指定章节，反证查 questions 和 gaps，原表查 key_findings。"
    "多份报告不明确先问。新问题才 continue_research，按新公告重查须给新 as_of。\n"
    "6. 用户明确要求记录、更正或遗忘时使用记忆工具，工具成功后才向用户确认。"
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

    def _make_client(self, request_hook=None) -> openai.OpenAI:
        kwargs: dict[str, Any] = {
            "api_key": self.api_key,
            "base_url": self.base_url,
            "timeout": httpx.Timeout(45.0, connect=10.0, pool=10.0),
            # Disable SDK internal retries so LangGraph RetryPolicy owns backoff/jitter deterministically.
            "max_retries": 0,
        }
        if self._http_client is not None:
            kwargs["http_client"] = self._http_client
        elif request_hook:
            kwargs["http_client"] = httpx.Client(event_hooks={"request": [request_hook]})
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

    def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *, control=None,
    ) -> Iterator[dict[str, Any]]:
        """True SSE streaming via official openai.OpenAI SDK."""
        attach = None
        if control and self._http_client is None:
            # This SDK instance owns a private HTTP/1.1 connection for this call.
            # Unblock recv even when the server has not sent response headers.
            def trace(name, info):
                if name in ("connection.connect_tcp.complete", "connection.start_tls.complete"):
                    sock = info["return_value"].get_extra_info("socket")
                    if sock is not None:
                        def interrupt():
                            try:
                                sock.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                pass
                        control.bind(interrupt)

            def attach(request):
                control.check()
                request.extensions["trace"] = trace

        client = self._make_client(attach)
        content_parts: list[str] = []
        tool_calls_by_index: dict[int, dict[str, Any]] = {}

        started = time.perf_counter()
        reasoning_parts: list[str] = []
        usage = {}
        ttft_ms = None
        model = self.model
        finish_reason = None
        try:
            with (client if self._http_client is None else nullcontext(client)), client.chat.completions.create(
                **self._create_kwargs(messages, tools, stream=True),
            ) as stream:
                if control and self._http_client is not None:
                    control.bind(stream.close)
                for chunk in stream:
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


class AgentState(TypedDict, total=False):
    message: str
    symbol: str | None
    session_id: str
    messages: Annotated[list[dict[str, Any]], operator.add]
    research: dict
    pending_tool_calls: list[dict[str, Any]]
    tool_events: Annotated[list[dict[str, Any]], operator.add]
    evidence: Annotated[list[str], operator.add]
    citations: Annotated[list[dict[str, str]], operator.add]
    draft_text: str
    draft_chunks: list[str] | None
    card: dict[str, Any]
    step: int
    mode: str
    wrap_up_done: bool
    streamed_live: bool
    final_reasoning: str | None
    token_calibration: float


def _sse_frame(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _extract_symbol_from_text(text: str) -> str | None:
    for match in SYMBOL_PATTERN.finditer(text.upper()):
        candidate = match.group(0)
        try:
            return canonical_symbol(candidate)
        except MarketError:
            continue
    return None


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


def _chunk_text(text: str, size: int = 18) -> list[str]:
    if not text:
        return []
    return [text[i : i + size] for i in range(0, len(text), size)]


class _ChatStream(Iterator[str]):
    def __init__(self, frames: Generator[str, None, None], on_abandoned: Callable[[], None]):
        self._frames = frames
        self._on_abandoned = on_abandoned
        self._started = False

    def __next__(self) -> str:
        self._started = True
        return next(self._frames)

    def close(self):
        self._frames.close()
        if not self._started:
            self._started = True
            self._on_abandoned()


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
        symbol = state.get("symbol") or self._resolve_symbol_deterministic(message)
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

        return calls

    def _collect_evidence(
        self,
        tool_name: str,
        data: dict[str, Any],
        evidence: list[str],
        citations: list[dict[str, str]],
    ) -> None:
        if tool_name == "read_research_report":
            from .evidence import report_facts

            for fact, citation in report_facts(data):
                evidence.append(fact)
                citations.append(citation)
        elif tool_name == "get_market_snapshot":
            latest = data.get("latest_bar")
            if latest and data.get("bars_count", 0) > 0:
                citations.append({"title":data["symbol"]+" 日线","published_at":latest["trade_date"],"source_name":data.get("source") or "行情","source_url":f"/api/copilot/market/bars/{data['symbol']}?days={data['bars_count']}"})
                evidence.append(
                    f"{data['symbol']}（{data['name']}）截至 {latest['trade_date']} 收盘 {latest['close']}，"
                    f"涨跌幅 {latest.get('pct_chg') or '--'}%，区间高/低 {data.get('period_high')}/{data.get('period_low')}。"
                )
        elif tool_name == "get_financial_metrics":
            if data.get("asset_type") == "etf" and data.get("status") == "OK":
                industries = data.get("industry_allocation") or []
                holdings = data.get("top_holdings") or []
                if industries:
                    top_ind = "、".join(f"{it['industry']} {it['weight_pct']}%" for it in industries[:4])
                    evidence.append(
                        f"{data['symbol']}（{data['name']}）截至 {data.get('industry_as_of') or data.get('as_of') or '--'} "
                        f"主要行业配置：{top_ind}。"
                    )
                if holdings:
                    top_h = "、".join(f"{it['name']}({it['weight_pct']}%)" for it in holdings[:5])
                    evidence.append(
                        f"{data['symbol']}（{data['name']}）{data.get('holdings_period') or '最新季报'}前五大重仓：{top_h}。"
                    )
                if data.get("source_url"):
                    cit = {
                        "title": f"{data['name']}（{data['symbol']}）基金持仓与行业配置",
                        "published_at": str(data.get("as_of") or "")[:10],
                        "source_name": "东方财富基金档案",
                        "source_url": data["source_url"],
                    }
                    if cit not in citations:
                        citations.append(cit)
                return
            metrics = data.get("metrics") or []
            if data.get("status") == "OK" and metrics:
                if not data.get("citation"):
                    return
                from datetime import datetime

                from .evidence import render_metrics
                from .market import SHANGHAI

                citation = data["citation"]
                metric = data.get("verified_metric")
                if not metric or data.get("as_of") != metric["report_period"]:
                    return
                fact = render_metrics(data["symbol"], metric, citation, datetime.now(SHANGHAI))
                if fact:
                    citations.append(citation)
                    evidence.append(f"{data['symbol']}（{data['name']}）{fact}。")
        elif tool_name in ("get_market_news", "search_announcements", "get_watchlist_brief"):
            from .evidence import public_facts

            for fact, refs in public_facts(tool_name, data):
                evidence.append(fact)
                citations.extend(refs)
        elif tool_name == "search_symbol":
            items = data.get("items") or []
            if items:
                names = "、".join(f"{it['symbol']}({it['name']})" for it in items[:3])
                evidence.append(f"匹配到相关标的：{names}。")

    def _build_graph(self, guardrail: ToolCallGuardrail, turn: ChatTurn, turn_usage: dict):
        llm = self._resolve_llm()
        tool_schemas = self.toolbox.openai_tool_schemas()
        transient_attempts = 0
        consecutive_bad_batches = 0
        max_bad_batches = _env_int("COPILOT_MAX_CONSECUTIVE_TRUNCATED_TOOL_BATCHES", 2)
        budget = TurnToolBudget(_env_int("COPILOT_TURN_TOOL_OUTPUT_MAX_TOKENS", 16000))
        execution_context = ToolExecutionContext(turn.conversation_id, turn.turn_id, turn.epoch_seq, turn.owner_id)
        control = self.toolbox.service.runs.local[turn.turn_id]
        calibration = turn.token_calibration
        applied_mask_seq = 0
        max_transient_attempts = _env_int("COPILOT_LLM_MAX_ATTEMPTS", DEFAULT_LLM_MAX_ATTEMPTS)

        def record_usage(usage: dict) -> None:
            if not turn_usage:
                turn_usage.update(usage)
                return
            for field in TOKEN_USAGE_FIELDS:
                turn_usage[field] += usage[field]

        def plan_or_model(state: AgentState) -> dict[str, Any]:
            nonlocal transient_attempts, consecutive_bad_batches, calibration, applied_mask_seq
            step = state.get("step", 0)
            if (
                not step
                and not state.get("symbol")
                and re.fullmatch(
                    r"(?:请|帮我|我想|能否|可以|深度|深入|做个|给我)*(?:调研|研究|分析)(?:一下|下)?(?:一只|这只|个|某只)?(?:股票|个股|公司)?[？?。！! ]*",
                    state["message"].strip(),
                )
            ):
                return {"research": {"status": "clarify"}, "pending_tool_calls": []}
            force_wrap_up = (
                step >= self.max_steps
                or guardrail.loop_hard_stopped
                or guardrail.calls_exhausted
                or consecutive_bad_batches >= max_bad_batches
            )

            if llm is not None:
                # Mirror DeerFlow loop_detection_middleware wrap_model_call:
                # inject loop warning or wrap-up prompt AFTER all ToolMessages so tool_call_id pairing stays intact.
                call_messages = list(state.get("messages") or [])
                if force_wrap_up:
                    guardrail.consume_loop_warning()
                    call_messages.append({"role": "user", "content": WRAP_UP_PROMPT})
                    active_tools: list[dict[str, Any]] = []
                else:
                    loop_warning = guardrail.consume_loop_warning()
                    if loop_warning:
                        call_messages.append({"role": "user", "content": loop_warning})
                    active_tools = tool_schemas
                    question = state["message"]
                    if re.search(
                        "调研|竞争优势|跨来源核验|深度研究", question
                    ) and not re.search("报告|重查|另[外请]|同时|停止", question):
                        active_tools = [
                            t
                            for t in tool_schemas
                            if t["function"]["name"]
                            in {"start_stock_research", "search_symbol"}
                        ]
                    elif (
                        re.search("昨天|昨日|最近交易日", question)
                        and "收盘" in question
                        and "研究" not in question
                    ):
                        active_tools = [
                            t
                            for t in tool_schemas
                            if t["function"]["name"]
                            in {"get_market_snapshot", "search_symbol"}
                        ]

                # A greeting is the only turn known to be tool-free before the first delta.
                greeting = not step and not state.get("symbol") and re.fullmatch(
                    r"(?:你好|您好|早上好|下午好|晚上好|嗨|hello|hi)[！!。？? ]*",state["message"].strip(),re.IGNORECASE
                )
                if greeting:
                    active_tools=[]
                safe_prefix=""
                writer=get_stream_writer()
                for index, message in enumerate(call_messages):
                    if 0 < message.get("_mask_group_seq", 0) <= applied_mask_seq:
                        call_messages[index] = dict(message, content=message["_mask_content"])
                        call_messages[index].pop("_mask_group_seq")
                        call_messages[index].pop("_mask_content")
                call_messages, new_mask_seq = self.chat_store.apply_emergency_mask(
                    turn, call_messages, active_tools, calibration,
                )
                applied_mask_seq = max(applied_mask_seq, new_mask_seq)
                estimated = input_tokens(call_messages, active_tools)
                started = time.perf_counter()
                ttft_ms = None
                streamed_live = False
                partial_chunks: list[str] = []
                partial_usage = None
                try:
                    if callable(getattr(llm, "chat_stream", None)):
                        resp: dict[str, Any] | None = None
                        control.check()
                        if isinstance(llm, _DeepSeekChatClient):
                            upstream = llm.chat_stream(call_messages, active_tools, control=control)
                        else:
                            upstream = llm.chat_stream(call_messages, active_tools)
                            control.bind(getattr(upstream, "close", None))
                        for item in upstream:
                            control.check()
                            kind = item.get("type")
                            if kind == "delta":
                                text_delta = item.get("delta") or ""
                                if text_delta:
                                    if ttft_ms is None:
                                        ttft_ms = int((time.perf_counter() - started) * 1000)
                                    streamed_live = True
                                    partial_chunks.append(text_delta)
                                    if greeting and not safe_prefix:
                                        match=re.match(r"^(?:你好|您好|早上好|下午好|晚上好|嗨|Hello|Hi)[呀啊]?[。！!]", "".join(partial_chunks))
                                        if match:
                                            safe_prefix=match[0]
                                            writer({"type":"checked_sentence","delta":safe_prefix})

                            elif kind == "partial_usage":
                                partial_usage = item["usage"]
                            elif kind == "done":
                                resp = {**item, "content": item.get("content") or "".join(partial_chunks)}
                        if resp is None:
                            raise RuntimeError("Model stream ended without a final response")
                    else:
                        resp = llm.chat(call_messages, active_tools)
                        ttft_ms = int((time.perf_counter() - started) * 1000)
                except Exception as exc:
                    control.check()
                    if partial_usage is not None:
                        record_usage(partial_usage)
                        raise MarketError(502, "TURN_FAILED", "Model stream interrupted") from exc
                    if streamed_live:
                        record_usage(_usage(
                            {"content": "".join(partial_chunks)}, call_messages, active_tools,
                            getattr(llm, "model", type(llm).__name__), ttft_ms,
                        ))
                        raise MarketError(502, "TURN_FAILED", "Model stream interrupted") from exc
                    if _is_retryable_llm_error(exc):
                        transient_attempts += 1
                        if transient_attempts < max_transient_attempts:
                            raise
                        logger.warning(
                            "Chat LLM failed after %d retryable attempts (%s); falling back to deterministic mode",
                            transient_attempts, type(exc).__name__,
                        )
                    else:
                        logger.warning("Chat LLM failed (%s); falling back to deterministic mode", type(exc).__name__)

                else:
                    transient_attempts = 0
                    record_usage(_usage(
                        resp, call_messages, active_tools, getattr(llm, "model", type(llm).__name__),
                        ttft_ms,
                    ))
                    actual = resp.get("actual_prompt_tokens", (resp.get("usage") or {}).get("prompt_tokens"))
                    if isinstance(actual, (int, float)) and math.isfinite(actual) and actual > 0:
                        calibration = min(2.5, max(0.5, actual / max(1, estimated)))
                    raw_calls = [] if force_wrap_up or greeting else (resp.get("tool_calls") or [])
                    reasoning = resp.get("reasoning_content")
                    if raw_calls and step < self.max_steps:
                        normalized = [_normalize_tool_call(call) for call in raw_calls]
                        batch_error = _tool_batch_error(resp, normalized)
                        consecutive_bad_batches = consecutive_bad_batches + 1 if batch_error else 0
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
                        self.chat_store.append(
                            turn.conversation_id, turn.turn_id, "assistant_tool_call", "", payload=payload,
                        )
                        return {
                            "mode": "llm",
                            "pending_tool_calls": normalized,
                            "messages": [{"role": "assistant", "content": content, **protocol}],
                            "streamed_live": streamed_live,
                            "token_calibration": calibration,
                        }
                    if resp.get("stream_complete") is False:
                        raise MarketError(502, "TURN_FAILED", "Model stream interrupted")
                    chunks = resp.get("chunks")
                    return {
                        "mode": "llm",
                        "pending_tool_calls": [],
                        "draft_text": (resp.get("content") or "").strip(),
                        "draft_chunks": chunks if isinstance(chunks, list) else None,
                        "wrap_up_done": force_wrap_up,
                        "streamed_live": streamed_live,
                        "final_reasoning": reasoning,
                        "token_calibration": calibration,
                    }

            if step == 0:
                planned = self._plan_deterministic(state)
                return {
                    "mode": "deterministic",
                    "pending_tool_calls": planned,
                }
            return {
                "mode": "deterministic",
                "pending_tool_calls": [],
                "wrap_up_done": True,
            }

        def execute_tools(state: AgentState) -> dict[str, Any]:
            # Capture LangGraph stream writer on this thread before spawning worker threads (ContextVar safety).
            writer = get_stream_writer()
            calls = list(state.get("pending_tool_calls") or [])
            if not calls:
                return {"pending_tool_calls": [], "step": state.get("step", 0) + 1}

            # Phase 1 (serial, <0.1ms): run guardrail checks in order so counts/fingerprints remain deterministic.
            allowed_tasks: list[tuple[int, dict[str, Any], Any]] = []
            slot_messages: list[dict[str, Any] | None] = [None] * len(calls)
            slot_evidence: list[list[str]] = [[] for _ in calls]
            slot_citations: list[list[dict[str, str]]] = [[] for _ in calls]
            emitted_events: list[dict[str, Any]] = []

            for idx, call in enumerate(calls):
                tool_call_id = call["id"]
                tool_name = call["name"]
                raw_args = call.get("arguments") or {}
                label = TOOL_LABELS.get(tool_name, f"正在调用 {tool_name}...")
                start_event = {
                    "event": "tool_start",
                    "data": {
                        "tool_call_id": tool_call_id,
                        "tool_name": tool_name,
                        "label": label,
                        "args": raw_args if isinstance(raw_args, dict) else {},
                    },
                }
                emitted_events.append(start_event)
                writer({"type": "tool_event", **start_event})

                started = time.perf_counter()
                batch_error = call.get("batch_error")
                decision = None if batch_error else guardrail.check(
                    tool_call_id, tool_name, call.get("arguments"), parse_error=call.get("parse_error"),
                )
                if batch_error or not decision.allowed:
                    duration_ms = max(1, int((time.perf_counter() - started) * 1000))
                    end_event = {
                        "event": "tool_end",
                        "data": {
                            "tool_call_id": tool_call_id,
                            "tool_name": tool_name,
                            "status": "blocked",
                            "duration_ms": duration_ms,
                            "source": None,
                            "as_of": None,
                        },
                    }
                    emitted_events.append(end_event)
                    writer({"type": "tool_event", **end_event})
                    if batch_error:
                        slot_messages[idx] = {
                            "role": "tool", "tool_call_id": tool_call_id, "name": tool_name,
                            "content": recovery_error(*batch_error, tool_call_id),
                        }
                    else:
                        slot_messages[idx] = decision.tool_message
                else:
                    allowed_tasks.append((idx, call, decision))

            # Phase 2 (parallel): execute all approved tools concurrently; emit tool_end on this thread
            # via as_completed() so LangGraph's runnable ContextVar is preserved while streaming live.
            def _run_one(item: tuple[int, dict[str, Any], Any]) -> tuple[int, dict[str, Any], list[str], list[dict[str, str]], dict[str, Any]]:
                idx, call, decision = item
                tool_call_id = call["id"]
                tool_name = call["name"]
                started = time.perf_counter()
                ev_list: list[str] = []
                cit_list: list[dict[str, str]] = []
                try:
                    kwargs = {"context": execution_context} if tool_name in HISTORY_TOOLS else {}
                    if tool_name in PERSONAL_TOOLS:
                        kwargs["context"] = replace(execution_context, tool_call_id=tool_call_id)
                    res = self.toolbox.execute(tool_name, decision.args, **kwargs)
                except Exception as exc:
                    logger.debug("Provider failed",exc_info=True)
                    duration_ms = max(1, int((time.perf_counter() - started) * 1000))
                    end_event = {
                        "event": "tool_end",
                        "data": {
                            "tool_call_id": tool_call_id,
                            "tool_name": tool_name,
                            "status": "error",
                            "duration_ms": duration_ms,
                            "source": None,
                            "as_of": None,
                        },
                    }
                    msg = {
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "name": tool_name,
                        "content": recovery_error(exc.code if isinstance(exc, MarketError) else "TOOL_EXECUTION_FAILED", str(exc), tool_call_id),
                    }
                    return idx, msg, ev_list, cit_list, end_event

                duration_ms = max(1, int((time.perf_counter() - started) * 1000))
                end_event = {
                    "event": "tool_end",
                    "data": {
                        "tool_call_id": tool_call_id,
                        "tool_name": tool_name,
                        "status": "ok",
                        "duration_ms": duration_ms,
                        "source": res.source,
                        "as_of": res.as_of,
                    },
                }
                msg = {
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "name": tool_name,
                    "content": getattr(res, "raw_text", None) or res.text,
                }
                requested=_extract_symbol_from_text(state["message"]) or state.get("symbol")
                if not requested or res.data.get("symbol",requested)==requested:
                    self._collect_evidence(tool_name, res.data, ev_list, cit_list)
                    for cit in cit_list:
                        cit.setdefault("_supports", tuple(ev_list))
                return idx, msg, ev_list, cit_list, end_event

            def emit(result):
                idx, msg, ev_list, cit_list, end_event = result
                writer({"type": "tool_event", **end_event})
                slot_messages[idx] = msg
                slot_evidence[idx] = ev_list
                slot_citations[idx] = cit_list
                emitted_events.append(end_event)

            if len(allowed_tasks) <= 1 or any(call["name"] in WRITE_TOOLS for call in calls):
                for item in allowed_tasks:
                    emit(_run_one(item))
            else:
                with ThreadPoolExecutor(max_workers=min(4, len(allowed_tasks))) as pool:
                    futures = [pool.submit(_run_one, item) for item in allowed_tasks]
                    for future in as_completed(futures):
                        emit(future.result())

            # Phase 3 (ordered): reassemble tool messages & evidence in exact original tool_call_id order.
            outcomes = {event["data"]["tool_call_id"]: event["data"]
                        for event in emitted_events if event["event"] == "tool_end"}
            entries = []
            new_messages = []
            for msg, evidence in zip(slot_messages, slot_evidence, strict=True):
                if msg is None:
                    continue
                outcome = outcomes[msg["tool_call_id"]]
                payload = {key: outcome[key] for key in ("tool_call_id", "tool_name", "status", "source", "as_of")}
                payload["evidence"] = evidence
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
            receipt = research_tools.batch_receipt(slot_messages, state["message"])
            new_evidence = [ev for group in slot_evidence for ev in group]
            new_citations = [cit for group in slot_citations for cit in group]
            return {
                "pending_tool_calls": [],
                "research":receipt,
                "tool_events": emitted_events,
                "messages": new_messages,
                "evidence": new_evidence,
                "citations": new_citations,
                "step": state.get("step", 0) + 1,
            }

        def synthesize(state: AgentState) -> dict[str, Any]:
            evidence = state.get("evidence") or []
            citations: list[dict[str, str]] = []
            for cit in state.get("citations") or []:
                if cit not in citations:
                    citations.append(cit)
            draft_text = (state.get("draft_text") or "").strip()

            if not draft_text:
                if evidence:
                    draft_text = "根据已获取的公开数据与缓存事实：\n" + "\n".join(f"- {fact}" for fact in evidence)
                else:
                    draft_text = "暂未查到相关标的的公开行情、财报或公告数据证据，无法给出进一步分析。"

            headline = evidence[0] if evidence else "暂未查到足够公开证据"
            follow_ups = [
                "查看该标的近 30 日行情与放量情况",
                "查看最新财报核心指标与现金流表现",
            ]
            if not evidence:
                follow_ups = [
                    "尝试输入 6 位 A 股/ETF 代码或先将其加入自选池",
                    "查询当前自选池盘后异动简报",
                ]

            card = {
                "headline": headline,
                "facts": list(evidence),
                "citations": citations,
                "follow_ups": follow_ups,
                "disclaimer": DISCLAIMER,
            }
            return {
                "draft_text": draft_text,
                "card": card,
            }

        def route_after_plan(state: AgentState) -> str:
            if state.get("pending_tool_calls") and state.get("step", 0) < self.max_steps:
                return "execute_tools"
            return "synthesize"

        def route_after_tools(state: AgentState) -> str:
            if state.get("research"):
                return "synthesize"
            if state.get("mode") == "llm" and not state.get("wrap_up_done"):
                # Always return to plan_or_model: if ceilings/loop hard-stop were reached,
                # plan_or_model runs a tool-free graceful wrap-up pass instead of cutting off abruptly.
                return "plan_or_model"
            return "synthesize"

        llm_retry = RetryPolicy(
            initial_interval=0.5,
            backoff_factor=2.0,
            max_interval=5.0,
            max_attempts=max_transient_attempts,
            jitter=True,
            retry_on=_is_retryable_llm_error,
        )
        builder = StateGraph(AgentState)
        builder.add_node("plan_or_model", plan_or_model, retry_policy=llm_retry)
        builder.add_node("execute_tools", execute_tools)
        builder.add_node("synthesize", synthesize)

        builder.add_edge(START, "plan_or_model")
        builder.add_conditional_edges(
            "plan_or_model",
            route_after_plan,
            {"execute_tools": "execute_tools", "synthesize": "synthesize"},
        )
        builder.add_conditional_edges(
            "execute_tools",
            route_after_tools,
            {"plan_or_model": "plan_or_model", "synthesize": "synthesize"},
        )
        builder.add_edge("synthesize", END)
        return builder.compile()

    def stream_chat(
        self,
        message: str,
        symbol: str | None = None,
        session_id: str | None = None,
        *,
        conversation_id: str | None = None,
        request_id: str | None = None,
        owner_id: str = "default",
    ) -> _ChatStream:
        started = time.perf_counter()
        active_conversation = conversation_id or session_id or "main"
        active_session = session_id or active_conversation
        canon_symbol = canonical_symbol(symbol) if symbol else None
        self.toolbox.service.ready()
        turn = self.toolbox.service.runs.begin_turn_with_lease(
            owner_id, conversation_for(owner_id, active_conversation), message, canon_symbol, request_id)
        return _ChatStream(
            self._stream_turn(message, canon_symbol, active_session, turn, started),
            lambda: self._record_closed_stream(turn, {}),
        )

    def _record_closed_stream(self, turn: ChatTurn, usage: dict) -> None:
        self.toolbox.service.runs.finalize_chat_run(
            turn, ChatEntry("turn_failed", payload={"error": "stream_closed"}, usage=usage))

    def _stream_turn(self, message, symbol, session_id, turn: ChatTurn, started) -> Generator[str, None, None]:
        usage: dict[str, Any] = {}
        finished = False
        try:
            control = self.toolbox.service.runs.local.get(turn.turn_id)
            if control is None:
                raise MarketError(409, "RUN_CANCELLED", "Execution no longer active")
            with closing(self._turn_events(message, symbol, session_id, turn, started, usage)) as events:
                for event, data in events:
                    if event in ("token","card") and control.done.is_set():
                        finished=True
                    if not finished:
                        control.check()
                    if event == "token":
                        control.fragments.append(data["delta"])
                    if event == "card":
                        finished = True  # The final entry was committed before yielding the card.
                        if turn.owner_id == "default":
                            self.toolbox.service.schedule_dreaming(turn.conversation_id)
                    yield _sse_frame(event, data)
        except GeneratorExit:
            if not finished:
                self._record_closed_stream(turn, usage)
            raise
        except Exception as exc:
            code = exc.code if isinstance(exc, MarketError) else "TURN_FAILED"
            if code != "RUN_CANCELLED":
                logger.exception("Copilot turn failed (%s)", turn.turn_id)
            if not finished:
                self.toolbox.service.runs.finalize_chat_run(
                    turn, ChatEntry("turn_failed", payload={"error": code, "reason": type(exc).__name__}, usage=usage))
            yield _sse_frame("error", {"code": code, "turn_id": turn.turn_id})

    def _turn_events(self, message, symbol, session_id, turn: ChatTurn, started, usage):
        run_id = turn.turn_id
        yield "agent_start", {
            "run_id": run_id, "session_id": session_id,
            "conversation_id": (turn.conversation_id if turn.owner_id == "default" else turn.conversation_id.split(":", 1)[1]),
            "turn_id": turn.turn_id,
            "epoch_seq": turn.epoch_seq, "epoch_rotated": turn.epoch_rotated,
        }

        guardrail = ToolCallGuardrail(
            max_calls_per_turn=self.max_calls_per_turn,
            fail_closed=True,
            policy_hook=self.tool_policy_hook,
        )
        graph = self._build_graph(guardrail, turn, usage)
        initial_state: AgentState = {
            "message": message,
            "symbol": symbol,
            "session_id": session_id,
            "messages": turn.messages,
            "pending_tool_calls": [],
            "tool_events": [],
            "evidence": [],
            "citations": [],
            "draft_text": "",
            "draft_chunks": None,
            "step": 0,
            "mode": "deterministic",
            "wrap_up_done": False,
            "streamed_live": False,
        }
        final_state: dict[str, Any] = dict(initial_state)
        reducer_keys = ("messages", "tool_events", "evidence", "citations")
        emitted_tool_events_live = False
        sent=""
        first_visible_ms = None

        # LangGraph physical recursion ceiling acts as the outermost safety fuse.
        recursion_limit = max(25, self.max_steps * 2 + 6)
        for stream_kind, payload in graph.stream(
            initial_state,
            stream_mode=["updates", "custom"],
            config={"recursion_limit": recursion_limit},
        ):
            if stream_kind == "custom":
                if not isinstance(payload, dict):
                    continue
                kind = payload.get("type")
                if kind=="checked_sentence":
                    if first_visible_ms is None:
                        first_visible_ms = int((time.perf_counter()-started)*1000)
                    sent+=payload["delta"]
                    yield "token",{"delta":payload["delta"]}
                if kind == "tool_event":
                    emitted_tool_events_live = True
                    yield payload["event"], payload["data"]
                continue

            if not isinstance(payload, dict):
                continue
            for node_delta in payload.values():
                if not isinstance(node_delta, dict):
                    continue
                for key, value in node_delta.items():
                    if key in reducer_keys and isinstance(value, list):
                        final_state[key] = [*final_state.get(key, []), *value]
                    else:
                        final_state[key] = value
                if not emitted_tool_events_live:
                    for item in node_delta.get("tool_events") or []:
                        yield item["event"], item["data"]

        evidence = final_state.get("evidence") or []
        from .evidence import publish_text

        requested = _extract_symbol_from_text(message) or symbol
        if not requested:
            requested = next(
                (
                    f.split("（")[0]
                    for f in evidence
                    if "（" in f and f.split("（")[1].split("）")[0] in message and re.match(r"^\d{6}\.", f)
                ),
                None,
            )
        refs = final_state["card"]["citations"]
        listing = None
        if requested and any(c.get("_tool") == "get_market_news" and not c.get("_symbol") for c in refs):
            listing = self.toolbox.service.catalog.get(requested)
        text, checked = publish_text(
            message,
            final_state["draft_text"],
            evidence,
            requested,
            refs,
            listing.name if listing else None,
        )
        if research := final_state.get("research"):
            receipt = research_tools.receipt(research, message)
            text = receipt + (
                "\n" + text
                if evidence or research.get("section") == "key_findings"
                else ""
            )
            final_state["card"].update(headline=receipt, follow_ups=[])
        if sent and not text.startswith(sent):
            text = sent + text
        final_state["draft_text"] = text
        if checked is not None:
            evidence = checked
            final_state["card"].update(
                facts=checked,
                headline=checked[0] if checked else text,
                citations=[
                    c for c in final_state["card"]["citations"] if set(c.get("_supports", ())) & set(checked)
                ],
            )
        usage["visible_ttft_ms"] = (
            first_visible_ms if first_visible_ms is not None else int((time.perf_counter() - started) * 1000)
        )

        card = dict(final_state.get("card") or {})
        headline = str(card.get("headline") or "")
        sanitized_facts: list[Any] = []
        seen_facts: set[str] = set()
        for fact in card.get("facts") or []:
            fact_key = str(fact)
            if fact_key not in seen_facts:
                seen_facts.add(fact_key)
                sanitized_facts.append(fact)

        sanitized_card = {
            "headline": headline or "暂未查到足够公开证据",
            "facts": sanitized_facts,
            "citations": [{k:v for k,v in c.items() if not k.startswith("_")} for c in card.get("citations") or []],
            "follow_ups": card.get("follow_ups") or [],
            "disclaimer": DISCLAIMER,
        }
        if research:
            sanitized_card["research"] = {
                k: v
                for k, v in research.items()
                if k not in ("items", "verified_findings", "evidence_refs", "sections")
            }
            if "items" in research and not research.get("section"):
                sanitized_card["research"]["items"] = research["items"]
        if "prompt_tokens" not in usage:
            usage.update({field: 0 for field in TOKEN_USAGE_FIELDS}, ttft_ms=None, model=None)
        payload = {
            "card": sanitized_card, "symbol": symbol or _extract_symbol_from_text(message),
            "headline": sanitized_card["headline"],
        }
        if "token_calibration" in final_state:
            payload["token_calibration"] = final_state["token_calibration"]
        if final_state.get("final_reasoning") is not None:
            payload["reasoning_content"] = final_state["final_reasoning"]
        if not self.toolbox.service.runs.finalize_chat_run(
            turn, ChatEntry("assistant_final", final_state["draft_text"], payload, usage),
        ):
            raise MarketError(409, "RUN_CANCELLED", "Execution no longer active")
        for sentence in re.split(r"(?<=[。！？\n])",text[len(sent):]):
            if sentence:
                yield "token", {"delta": sentence}
        yield "card", sanitized_card
        yield "done", {
            "run_id": run_id,
            "evidence_count": len(evidence),
            "compliance_triggered": False,
            "duration_ms": max(1, int((time.perf_counter() - started) * 1000)),
            "usage": usage,
        }
