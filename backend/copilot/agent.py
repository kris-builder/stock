from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime
from typing import Any, Callable, Protocol, TypedDict
from uuid import uuid4

import httpx
from langgraph.graph import END, START, StateGraph

from backend.market.models import MarketError
from .brief import DISCLAIMER, _format_published_date
from .catalog import canonical_symbol
from .guardrails import StreamingComplianceGuardrail, ToolCallGuardrail
from .mcp_server import CopilotToolbox

logger = logging.getLogger(__name__)

SYMBOL_PATTERN = re.compile(r"(?<![0-9])([0-9]{6})(?:\.(SH|SZ|BJ))?(?![0-9])", re.IGNORECASE)

TOOL_LABELS = {
    "search_symbol": "正在检索证券代码与名称...",
    "get_market_snapshot": "正在读取缓存行情快照...",
    "get_financial_metrics": "正在读取确定性财报指标...",
    "search_announcements": "正在检索公司公告与研报...",
    "get_watchlist_brief": "正在生成盘后自选异动简报...",
}

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_symbol",
            "description": "Search A-share stocks or ETFs by 6-digit code, Chinese name, or pinyin initials.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query (code, name, or initials)"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_market_snapshot",
            "description": "Get cached daily market bars and summary statistics for an A-share stock or ETF.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Canonical symbol like 600519.SH"},
                    "days": {"type": "integer", "minimum": 1, "maximum": 365, "default": 30},
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_financial_metrics",
            "description": "Get deterministic financial metrics (revenue, net profit, ROE, margins, cashflow, PE/PB).",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Canonical symbol like 600519.SH"},
                    "periods": {"type": "integer", "minimum": 1, "maximum": 20, "default": 4},
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_announcements",
            "description": "Search ingested company announcements via hybrid RAG and return excerpts with citations.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Canonical symbol like 600519.SH"},
                    "query": {"type": "string", "description": "Semantic/keyword query"},
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                },
                "required": ["symbol", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_watchlist_brief",
            "description": "Get the EOD watchlist anomaly attribution brief for the latest or specified trade date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "trade_date": {"type": ["string", "null"], "description": "Optional YYYY-MM-DD trade date"},
                },
            },
        },
    },
]

SYSTEM_PROMPT = (
    "你是个人投研搭子，只根据工具返回的缓存行情、确定性财报指标和公开公告回答问题。"
    "严禁编造数字，严禁输出确定性涨跌预测、目标价或买卖指令。"
    "无公开证据时必须明确告知暂未查到相关证据。"
)


class ChatLLMProtocol(Protocol):
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]: ...


class _DeepSeekChatClient:
    """OpenAI-compatible DeepSeek client with max_tokens >= 4096."""

    def __init__(self) -> None:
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

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key.strip())

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "max_tokens": 4096,
            "temperature": 0.2,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        with httpx.Client(timeout=45) as client:
            resp = client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        message = data["choices"][0]["message"]
        return {
            "content": message.get("content") or "",
            "tool_calls": message.get("tool_calls") or [],
        }


class AgentState(TypedDict, total=False):
    message: str
    symbol: str | None
    session_id: str
    messages: list[dict[str, Any]]
    pending_tool_calls: list[dict[str, Any]]
    tool_events: list[dict[str, Any]]
    evidence: list[str]
    citations: list[dict[str, str]]
    draft_text: str
    draft_chunks: list[str] | None
    card: dict[str, Any]
    step: int
    mode: str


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
    if "function" in raw and isinstance(raw["function"], dict):
        name = raw["function"].get("name", "")
        args = raw["function"].get("arguments", {})
    else:
        name = raw.get("name", "")
        args = raw.get("arguments", {})
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError:
            args = {}
    return {
        "id": raw.get("id") or f"call_{uuid4().hex[:12]}",
        "name": name,
        "arguments": args if isinstance(args, dict) else {},
    }


def _chunk_text(text: str, size: int = 18) -> list[str]:
    if not text:
        return []
    return [text[i : i + size] for i in range(0, len(text), size)]


class CopilotAgent:
    """LangGraph-driven single-agent copilot with pre-tool and streaming compliance guardrails."""

    def __init__(
        self,
        toolbox: CopilotToolbox,
        *,
        chat_llm: ChatLLMProtocol | None = None,
        tool_policy_hook: Callable[[str, dict[str, Any]], None] | None = None,
        max_steps: int = 4,
    ):
        self.toolbox = toolbox
        self.chat_llm = chat_llm
        self.tool_policy_hook = tool_policy_hook
        self.max_steps = max_steps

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
        if tool_name == "get_market_snapshot":
            latest = data.get("latest_bar")
            if latest and data.get("bars_count", 0) > 0:
                evidence.append(
                    f"{data['symbol']}（{data['name']}）截至 {latest['trade_date']} 收盘 {latest['close']}，"
                    f"涨跌幅 {latest.get('pct_chg') or '--'}%，区间高/低 {data.get('period_high')}/{data.get('period_low')}。"
                )
        elif tool_name == "get_financial_metrics":
            metrics = data.get("metrics") or []
            if data.get("status") == "OK" and metrics:
                m = metrics[0]
                evidence.append(
                    f"{data['symbol']}（{data['name']}）{m['report_period']}（{m['report_type']}）"
                    f"营收 {m.get('revenue') or '--'}（同比 {m.get('revenue_yoy_pct') or '--'}%），"
                    f"归母净利润 {m.get('net_profit') or '--'}（同比 {m.get('net_profit_yoy_pct') or '--'}%），"
                    f"ROE {m.get('roe_pct') or '--'}%，毛利率 {m.get('gross_margin_pct') or '--'}%。"
                )
        elif tool_name == "search_announcements":
            items = data.get("items") or []
            if data.get("status") == "OK" and items:
                for item in items[:3]:
                    excerpt = " ".join((item.get("context_excerpt") or item.get("excerpt") or "").split())[:120]
                    evidence.append(f"公告《{item['title']}》：{excerpt}")
                    citation = {
                        "title": item["title"],
                        "published_at": _format_published_date(item["published_at"]),
                        "source_name": item["source_name"],
                        "source_url": item["source_url"],
                    }
                    if citation not in citations:
                        citations.append(citation)
        elif tool_name == "get_watchlist_brief":
            items = data.get("items") or []
            if items:
                for item in items[:3]:
                    tags = "、".join(item.get("anomaly_tags") or [])
                    evidence.append(
                        f"自选异动 {item['symbol']}（{item['name']}）[{tags}]："
                        f"涨跌幅 {item.get('pct_chg') or '--'}%，{item.get('attribution', '')}"
                    )
                    for cit in item.get("citations") or []:
                        if cit not in citations:
                            citations.append(cit)
            elif data.get("watchlist_count", 0) > 0:
                evidence.append(
                    f"截至 {data.get('trade_date') or '最新交易日'}，自选池共 {data['watchlist_count']} 只标的，暂无触发异动阈值的标的。"
                )
        elif tool_name == "search_symbol":
            items = data.get("items") or []
            if items:
                names = "、".join(f"{it['symbol']}({it['name']})" for it in items[:3])
                evidence.append(f"匹配到相关标的：{names}。")

    def _build_graph(self, guardrail: ToolCallGuardrail):
        llm = self._resolve_llm()

        def plan_or_model(state: AgentState) -> dict[str, Any]:
            step = state.get("step", 0)
            if llm is not None:
                try:
                    resp = llm.chat(state["messages"], TOOL_SCHEMAS)
                    raw_calls = resp.get("tool_calls") or []
                    if raw_calls and step < self.max_steps:
                        normalized = [_normalize_tool_call(c) for c in raw_calls]
                        assistant_msg: dict[str, Any] = {
                            "role": "assistant",
                            "content": resp.get("content") or "",
                            "tool_calls": [
                                {
                                    "id": c["id"],
                                    "type": "function",
                                    "function": {
                                        "name": c["name"],
                                        "arguments": json.dumps(c["arguments"], ensure_ascii=False),
                                    },
                                }
                                for c in normalized
                            ],
                        }
                        return {
                            "mode": "llm",
                            "pending_tool_calls": normalized,
                            "messages": [*state["messages"], assistant_msg],
                        }
                    content = (resp.get("content") or "").strip()
                    chunks = resp.get("chunks")
                    return {
                        "mode": "llm",
                        "pending_tool_calls": [],
                        "draft_text": content,
                        "draft_chunks": chunks if isinstance(chunks, list) else None,
                    }
                except Exception as exc:
                    logger.warning("Chat LLM failed (%s); falling back to deterministic mode", type(exc).__name__)

            if step == 0:
                planned = self._plan_deterministic(state)
                return {
                    "mode": "deterministic",
                    "pending_tool_calls": planned,
                }
            return {
                "mode": "deterministic",
                "pending_tool_calls": [],
            }

        def execute_tools(state: AgentState) -> dict[str, Any]:
            events = list(state.get("tool_events") or [])
            messages = list(state.get("messages") or [])
            evidence = list(state.get("evidence") or [])
            citations = list(state.get("citations") or [])

            for call in state.get("pending_tool_calls") or []:
                tool_call_id = call["id"]
                tool_name = call["name"]
                raw_args = call.get("arguments") or {}
                label = TOOL_LABELS.get(tool_name, f"正在调用 {tool_name}...")
                events.append({
                    "event": "tool_start",
                    "data": {
                        "tool_call_id": tool_call_id,
                        "tool_name": tool_name,
                        "label": label,
                        "args": raw_args if isinstance(raw_args, dict) else {},
                    },
                })

                started = time.perf_counter()
                decision = guardrail.check(tool_call_id, tool_name, raw_args)
                if not decision.allowed:
                    duration_ms = max(1, int((time.perf_counter() - started) * 1000))
                    events.append({
                        "event": "tool_end",
                        "data": {
                            "tool_call_id": tool_call_id,
                            "tool_name": tool_name,
                            "status": "blocked",
                            "duration_ms": duration_ms,
                            "source": None,
                            "as_of": None,
                        },
                    })
                    if decision.tool_message is not None:
                        messages.append(decision.tool_message)
                    continue

                try:
                    res = self.toolbox.execute(tool_name, decision.args)
                except Exception as exc:
                    duration_ms = max(1, int((time.perf_counter() - started) * 1000))
                    events.append({
                        "event": "tool_end",
                        "data": {
                            "tool_call_id": tool_call_id,
                            "tool_name": tool_name,
                            "status": "error",
                            "duration_ms": duration_ms,
                            "source": None,
                            "as_of": None,
                        },
                    })
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "name": tool_name,
                        "content": json.dumps(
                            {"status": "error", "tool_call_id": tool_call_id, "reason": str(exc)},
                            ensure_ascii=False,
                        ),
                    })
                    continue

                duration_ms = max(1, int((time.perf_counter() - started) * 1000))
                events.append({
                    "event": "tool_end",
                    "data": {
                        "tool_call_id": tool_call_id,
                        "tool_name": tool_name,
                        "status": "ok",
                        "duration_ms": duration_ms,
                        "source": res.source,
                        "as_of": res.as_of,
                    },
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "name": tool_name,
                    "content": res.text,
                })
                self._collect_evidence(tool_name, res.data, evidence, citations)

            return {
                "pending_tool_calls": [],
                "tool_events": events,
                "messages": messages,
                "evidence": evidence,
                "citations": citations,
                "step": state.get("step", 0) + 1,
            }

        def synthesize(state: AgentState) -> dict[str, Any]:
            evidence = state.get("evidence") or []
            citations = state.get("citations") or []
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
            if state.get("mode") == "llm" and state.get("step", 0) < self.max_steps:
                return "plan_or_model"
            return "synthesize"

        builder = StateGraph(AgentState)
        builder.add_node("plan_or_model", plan_or_model)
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
    ):
        started = time.perf_counter()
        run_id = uuid4().hex
        active_session = session_id or uuid4().hex
        canon_symbol = canonical_symbol(symbol) if symbol else None

        yield _sse_frame("agent_start", {"run_id": run_id, "session_id": active_session})

        guardrail = ToolCallGuardrail(
            max_calls_per_turn=8,
            fail_closed=True,
            policy_hook=self.tool_policy_hook,
        )
        graph = self._build_graph(guardrail)

        user_content = f"[{canon_symbol}] {message}" if canon_symbol else message
        initial_state: AgentState = {
            "message": message,
            "symbol": canon_symbol,
            "session_id": active_session,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "pending_tool_calls": [],
            "tool_events": [],
            "evidence": [],
            "citations": [],
            "draft_text": "",
            "draft_chunks": None,
            "step": 0,
            "mode": "deterministic",
        }
        final_state: dict[str, Any] = dict(initial_state)
        emitted_tool_events = 0
        for update in graph.stream(initial_state, stream_mode="updates"):
            for node_delta in update.values():
                if isinstance(node_delta, dict):
                    final_state.update(node_delta)
            current_events = final_state.get("tool_events") or []
            while emitted_tool_events < len(current_events):
                item = current_events[emitted_tool_events]
                emitted_tool_events += 1
                yield _sse_frame(item["event"], item["data"])

        evidence = final_state.get("evidence") or []
        chunks = final_state.get("draft_chunks")
        if not chunks:
            chunks = _chunk_text(final_state.get("draft_text") or "")

        compliance = StreamingComplianceGuardrail()
        compliance_triggered = False
        for chunk in chunks:
            safe_chunk, violated = compliance.feed(chunk)
            if violated:
                compliance_triggered = True
                yield _sse_frame(
                    "replace",
                    {
                        "reason": "compliance_guardrail",
                        "content": compliance.safe_replacement(evidence),
                    },
                )
                break
            if safe_chunk:
                yield _sse_frame("token", {"delta": safe_chunk})

        if not compliance_triggered:
            remaining, violated = compliance.flush()
            if violated:
                compliance_triggered = True
                yield _sse_frame(
                    "replace",
                    {
                        "reason": "compliance_guardrail",
                        "content": compliance.safe_replacement(evidence),
                    },
                )
            elif remaining:
                yield _sse_frame("token", {"delta": remaining})

        card = dict(final_state.get("card") or {})
        headline = str(card.get("headline") or "")
        if StreamingComplianceGuardrail.contains_violation(headline):
            compliance_triggered = True
            headline = "已按合规风控要求过滤敏感预测表述，请参考以下客观事实。"
        sanitized_facts: list[Any] = []
        for fact in card.get("facts") or []:
            if isinstance(fact, str) and StreamingComplianceGuardrail.contains_violation(fact):
                compliance_triggered = True
                continue
            sanitized_facts.append(fact)

        sanitized_card = {
            "headline": headline or "暂未查到足够公开证据",
            "facts": sanitized_facts,
            "citations": card.get("citations") or [],
            "follow_ups": card.get("follow_ups") or [],
            "disclaimer": DISCLAIMER,
        }
        yield _sse_frame("card", sanitized_card)

        duration_ms = max(1, int((time.perf_counter() - started) * 1000))
        yield _sse_frame(
            "done",
            {
                "run_id": run_id,
                "evidence_count": len(evidence),
                "compliance_triggered": compliance_triggered,
                "duration_ms": duration_ms,
            },
        )
