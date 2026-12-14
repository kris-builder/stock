from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from mcp.server.fastmcp import FastMCP

from .catalog import canonical_symbol
from .guardrails import truncate_middle_utf8
from .market import market_listing, quote

if TYPE_CHECKING:
    from .service import CopilotService


@dataclass(frozen=True)
class ToolExecutionResult:
    data: dict[str, Any]
    text: str
    source: str | None
    as_of: str | None


class CopilotToolbox:
    """Read-only 5-tool facade shared by FastMCP server and LangGraph CopilotAgent."""

    def __init__(self, service: CopilotService, *, max_output_bytes: int = 20_480):
        self.service = service
        self.max_output_bytes = max_output_bytes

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

    def get_financial_metrics(self, symbol: str, periods: int = 4) -> dict[str, Any]:
        result, _ = self.service.financials.read(canonical_symbol(symbol), periods)
        return result

    def search_announcements(self, symbol: str, query: str, top_k: int = 5) -> dict[str, Any]:
        result = self.service.announcements.search(canonical_symbol(symbol), query, top_k)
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

    def execute(self, tool_name: str, args: dict[str, Any]) -> ToolExecutionResult:
        if tool_name == "search_symbol":
            data = self.search_symbol(args["query"], args.get("limit", 10))
        elif tool_name == "get_market_snapshot":
            data = self.get_market_snapshot(args["symbol"], args.get("days", 30))
        elif tool_name == "get_financial_metrics":
            data = self.get_financial_metrics(args["symbol"], args.get("periods", 4))
        elif tool_name == "search_announcements":
            data = self.search_announcements(args["symbol"], args["query"], args.get("top_k", 5))
        elif tool_name == "get_watchlist_brief":
            data = self.get_watchlist_brief(args.get("trade_date"))
        else:
            raise ValueError(f"Unknown tool: {tool_name}")

        serialized = json.dumps(data, ensure_ascii=False)
        text = truncate_middle_utf8(serialized, max_bytes=self.max_output_bytes)
        source = data.get("source")
        as_of = data.get("as_of")
        return ToolExecutionResult(data=data, text=text, source=source, as_of=as_of)


def create_mcp_server(service: CopilotService, *, max_output_bytes: int = 20_480) -> FastMCP:
    """Create the official FastMCP server exposing the 5 read-only investment copilot tools."""
    toolbox = CopilotToolbox(service, max_output_bytes=max_output_bytes)
    mcp = FastMCP("personal-investment-copilot")

    @mcp.tool()
    def search_symbol(query: str, limit: int = 10) -> str:
        """Search A-share stocks or ETFs by 6-digit code, Chinese name, or pinyin initials."""
        return toolbox.execute("search_symbol", {"query": query, "limit": limit}).text

    @mcp.tool()
    def get_market_snapshot(symbol: str, days: int = 30) -> str:
        """Get cached daily market bars and summary statistics for an A-share stock or ETF."""
        return toolbox.execute("get_market_snapshot", {"symbol": symbol, "days": days}).text

    @mcp.tool()
    def get_financial_metrics(symbol: str, periods: int = 4) -> str:
        """Get deterministic financial metrics (revenue, net profit, ROE, margins, cashflow, PE/PB)."""
        return toolbox.execute("get_financial_metrics", {"symbol": symbol, "periods": periods}).text

    @mcp.tool()
    def search_announcements(symbol: str, query: str, top_k: int = 5) -> str:
        """Search ingested company announcements via hybrid RAG and return excerpts with citations."""
        return toolbox.execute(
            "search_announcements",
            {"symbol": symbol, "query": query, "top_k": top_k},
        ).text

    @mcp.tool()
    def get_watchlist_brief(trade_date: str | None = None) -> str:
        """Get the EOD watchlist anomaly attribution brief for the latest or specified trade date."""
        return toolbox.execute("get_watchlist_brief", {"trade_date": trade_date}).text

    return mcp
