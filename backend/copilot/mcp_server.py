from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from . import tool_registry
from .artifacts import ARTIFACT_ID, PREVIEWERS, paginate_utf8
from .catalog import canonical_symbol
from .chat_store import env_int
from .guardrails import (
    HISTORY_TOOLS,
    PERSONAL_TOOLS,
    _validate_tool_args,
    truncate_middle_utf8,
)
from .market import SHANGHAI, market_listing, quote

if TYPE_CHECKING:
    from .service import CopilotService


@dataclass(frozen=True)
class ToolExecutionContext:
    conversation_id: str
    turn_id: str
    epoch_seq: int
    owner_id: str = "default"
    tool_call_id: str | None = None


@dataclass(frozen=True)
class ToolExecutionResult:
    data: dict[str, Any]
    text: str
    source: str | None
    as_of: str | None
    raw_text: str | None = None


class CopilotToolbox:
    """Execute local tools for the chat agent."""

    def __init__(self, service: CopilotService, *, max_output_bytes: int = 20_480):
        self.service = service
        self.max_output_bytes = max_output_bytes

    def openai_tool_schemas(self) -> list[dict[str, Any]]:
        return tool_registry.export_openai_tool_schemas()

    def search_symbol(self, query: str, limit: int = 10) -> dict[str, Any]:
        return self.service.catalog.search(query, limit)

    def get_market_snapshot(self, symbol: str, days: int = 30) -> dict[str, Any]:
        canon = canonical_symbol(symbol)
        listing = market_listing(
            canon,
            self.service.catalog.get(canon),
            self.service.watchlist.find(canon),
        )
        result = self.service.market.bars(listing, days, "qfq")
        bars = result.get("bars") or []

        highs = [Decimal(b["high"]) for b in bars if b.get("high") is not None]
        lows = [Decimal(b["low"]) for b in bars if b.get("low") is not None]
        vols_20d = [b["volume"] for b in bars[-20:] if b.get("volume") is not None and b["volume"] > 0]
        avg_vol_20d = int(sum(vols_20d) // len(vols_20d)) if vols_20d else None

        return {
            "symbol": result["symbol"],
            "name": result["name"],
            "asset_type": result["asset_type"],
            "source": result["source"],
            "as_of": result["as_of"],
            "latest_bar": bars[-1] if bars else None,
            "period_high": quote(max(highs), price=True) if highs else None,
            "period_low": quote(min(lows), price=True) if lows else None,
            "avg_volume_20d": avg_vol_20d,
            "bars_count": len(bars),
            "recent_bars": bars[-10:],
        }

    def get_financial_metrics(self, symbol: str, periods: int = 4, *, year: int | None = None) -> dict[str, Any]:
        canon = canonical_symbol(symbol)
        listing = self.service.catalog.get(canon)
        asset_type = listing.asset_type if listing else ("etf" if canon.startswith(("51", "56", "58", "15", "16")) else "stock")
        if asset_type == "etf" and getattr(self.service, "etf_profile", None) is not None:
            profile = self.service.etf_profile.read(canon, year=year)
            if profile.get("status") == "OK":
                return profile
        result,latest=self.service.financials.read(canon,periods,verify=True)
        if latest and result.get("verified_metric") and latest.get("source_name"):
            published = latest["published_at"].astimezone(SHANGHAI)
            result["citation"] = {
                "title": latest["source_title"], "source_name": latest["source_name"],
                "source_url": latest["source_url"],
                "published_at": published.isoformat(),
                "published_precision": "date_only" if published.time() == time.min else "timestamp",
            }
        return result

    def search_announcements(
        self,
        symbol: str,
        query: str,
        top_k: int = 5,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        since = (
            datetime.combine(date.fromisoformat(start_date), time.min, SHANGHAI)
            if start_date
            else None
        )
        until = (
            datetime.combine(date.fromisoformat(end_date) + timedelta(days=1), time.min, SHANGHAI)
            if end_date
            else None
        )
        result = self.service.announcements.search(
            canonical_symbol(symbol), query, top_k, since=since, until=until,
        )
        items = result.get("items") or []
        latest_pub = max((item["published_at"] for item in items if item.get("published_at")), default=None)
        return {
            **result,
            "source": "postgresql_rag",
            "as_of": latest_pub,
        }

    def get_watchlist_brief(self, trade_date: str | None = None) -> dict[str, Any]:
        brief = self.service.brief.get_brief(trade_date)
        return {
            **brief,
            "source": "eod_brief",
            "as_of": brief["trade_date"] or brief["generated_at"],
        }

    def get_market_news(self, query: str | None = None, limit: int = 10) -> dict[str, Any]:
        if getattr(self.service, "market_news", None) is None:
            return {"status": "NO_EVIDENCE", "source": "cailianpress_wire", "as_of": None, "items": []}
        return self.service.market_news.read(query=query, limit=limit)

    def web_search(self, query: str, limit: int = 5) -> dict[str, Any]:
        from .public_web import search_web

        try:
            result = search_web(query, limit=limit)
        except ValueError as exc:
            if str(exc) != "public_web_search_unconfigured":
                raise
            return {
                "status": "NO_EVIDENCE", "query": query, "provider": None, "as_of": None, "items": [],
                "message": "尚未配置联网搜索，请配置 Tavily 或博查的 API 密钥。",
            }
        return {**result, "source": result["provider"]}

    def read_cached_output(
        self, context: ToolExecutionContext, *, artifact_id=None, entry_id=None,
        offset_bytes=0, limit_bytes=8192, section=None,
    ) -> dict:
        expired = {"status": "error", "code": "ARTIFACT_EXPIRED", "reason": "Cached output is unavailable"}
        if artifact_id is not None and not ARTIFACT_ID.fullmatch(artifact_id):
            return expired
        row = self.service.chat_store.cached_output(context.conversation_id, artifact_id=artifact_id, entry_id=entry_id)
        if row is None:
            return expired
        payload = row["payload_json"]
        artifact_id = payload.get("artifact_id")
        if artifact_id:
            try:
                raw = self.service.artifact_store.read(artifact_id)
            except (OSError, ValueError):
                return expired
        else:
            raw = row["content"].encode("utf-8")
        if section is not None:
            previewer = PREVIEWERS.get(payload.get("preview_type"))
            if previewer is None or previewer.version != payload.get("preview_version"):
                return {"status": "error", "code": "PREVIEW_VERSION_MISMATCH",
                        "reason": "Omit section and use offset_bytes/limit_bytes for the original output"}
            selected = previewer.section(raw.decode("utf-8"), section)
            if selected is None:
                return {"status": "error", "code": "SECTION_NOT_FOUND", "reason": "Section is unavailable"}
            raw = selected.encode("utf-8")
        limit = min(limit_bytes, env_int("COPILOT_READ_ARTIFACT_MAX_BYTES", 20480))
        return paginate_utf8(raw, offset_bytes, limit)

    def execute(
        self, tool_name: str, args: dict[str, Any], *, context: ToolExecutionContext | None = None,
    ) -> ToolExecutionResult:
        if tool_name == "search_symbol":
            data = self.search_symbol(args["query"], args.get("limit", 10))
        elif tool_name == "get_market_snapshot":
            data = self.get_market_snapshot(args["symbol"], args.get("days", 30))
        elif tool_name == "get_financial_metrics":
            data = self.get_financial_metrics(args["symbol"], args.get("periods", 4), year=args.get("year"))
        elif tool_name == "search_announcements":
            data = self.search_announcements(
                args["symbol"],
                args["query"],
                args.get("top_k", 5),
                start_date=args.get("start_date"),
                end_date=args.get("end_date"),
            )
        elif tool_name == "get_watchlist_brief":
            data = self.get_watchlist_brief(args.get("trade_date"))
        elif tool_name == "get_market_news":
            data = self.get_market_news(args.get("query"), args.get("limit", 10))
        elif tool_name == "web_search":
            data = self.web_search(**_validate_tool_args(tool_name, args))
        elif tool_name in PERSONAL_TOOLS:
            if context is None:
                raise ValueError("A server-bound conversation is required")
            args = _validate_tool_args(tool_name, args)
            if tool_registry.TOOL_REGISTRY[tool_name].group == "research":
                from fastapi.encoders import jsonable_encoder

                data = jsonable_encoder(
                    self.service.research.tool(context, tool_name, args)
                )
            elif tool_name == "goal_list":
                data = self.service.goals.read(context.owner_id)
            elif tool_name in {"goal_create", "goal_update"}:
                goal_id = args.pop("goal_id", None)
                data = self.service.goals.write(context.owner_id, args, goal_id, context=context)
            elif tool_name == "task_dispatch":
                row = self.service.tasks.dispatch(context.owner_id, context=context, **args)
                data = {"task_id": str(row["id"]), "status": row["status"]}
            elif tool_name == "memory_search":
                data = self.service.memory_store.search(context.owner_id, **args)
            else:
                action = {"memory_write": "create", "memory_update": "update", "memory_forget": "forget"}[tool_name]
                memory_id = args.pop("memory_id", None)
                data = self.service.memory_store.write(action, args, memory_id=memory_id, context=context)
                if data["status"] == "forgotten":
                    data = {key: data[key] for key in ("id", "version", "status")}
        elif tool_name in HISTORY_TOOLS:
            if context is None:
                raise ValueError("A server-bound conversation is required")
            args = _validate_tool_args(tool_name, args)
            if tool_name == "read_cached_output":
                data = self.read_cached_output(context, **args)
            elif tool_name == "search_chat_history":
                data = self.service.chat_store.search_history(context.conversation_id, context.turn_id, **args)
            else:
                data = self.service.chat_store.read_history(
                    context.conversation_id, context.turn_id, context.epoch_seq, **args,
                )
        else:
            raise ValueError(f"Unknown tool: {tool_name}")

        serialized = json.dumps(data, ensure_ascii=False)
        text = truncate_middle_utf8(serialized, max_bytes=self.max_output_bytes)
        source = data.get("source")
        as_of = data.get("as_of")
        return ToolExecutionResult(data=data, text=text, source=source, as_of=as_of, raw_text=serialized)
