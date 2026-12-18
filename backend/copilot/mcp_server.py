from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Any

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .catalog import canonical_symbol
from .guardrails import truncate_middle_utf8
from .market import SHANGHAI, market_listing, quote

if TYPE_CHECKING:
    from .service import CopilotService


@dataclass(frozen=True)
class ToolExecutionResult:
    data: dict[str, Any]
    text: str
    source: str | None
    as_of: str | None


class CopilotToolbox:
    """Read-only 6-tool facade shared by FastMCP server and LangGraph CopilotAgent."""

    def __init__(self, service: CopilotService, *, max_output_bytes: int = 20_480):
        self.service = service
        self.max_output_bytes = max_output_bytes
        self._cached_openai_schemas: list[dict[str, Any]] | None = None

    def openai_tool_schemas(self) -> list[dict[str, Any]]:
        """Derive OpenAI-compatible tool schemas from FastMCP (single source of truth)."""
        if self._cached_openai_schemas is None:
            mcp = create_mcp_server(self.service, max_output_bytes=self.max_output_bytes)
            self._cached_openai_schemas = json.loads(json.dumps(export_openai_tool_schemas(mcp), sort_keys=True))
        return list(self._cached_openai_schemas)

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
        result, _ = self.service.financials.read(canon, periods)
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

    def execute(self, tool_name: str, args: dict[str, Any]) -> ToolExecutionResult:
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
        else:
            raise ValueError(f"Unknown tool: {tool_name}")

        serialized = json.dumps(data, ensure_ascii=False)
        text = truncate_middle_utf8(serialized, max_bytes=self.max_output_bytes)
        source = data.get("source")
        as_of = data.get("as_of")
        return ToolExecutionResult(data=data, text=text, source=source, as_of=as_of)


def export_openai_tool_schemas(mcp: FastMCP) -> list[dict[str, Any]]:
    """Export registered FastMCP tools as OpenAI function-calling schemas."""
    schemas: list[dict[str, Any]] = []
    for tool in mcp._tool_manager.list_tools():
        schemas.append({
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.parameters,
            },
        })
    return schemas


def create_mcp_server(service: CopilotService, *, max_output_bytes: int = 20_480) -> FastMCP:
    """Create the official FastMCP server exposing the 6 read-only investment copilot tools."""
    toolbox = CopilotToolbox(service, max_output_bytes=max_output_bytes)
    mcp = FastMCP("personal-investment-copilot")

    @mcp.tool()
    def search_symbol(
        query: Annotated[str, Field(description="Search query (code, Chinese name, or pinyin initials)")],
        limit: Annotated[int, Field(ge=1, le=50, description="Maximum number of matches")] = 10,
    ) -> str:
        """Search A-share stocks or ETFs by 6-digit code, Chinese name, or pinyin initials."""
        return toolbox.execute("search_symbol", {"query": query, "limit": limit}).text

    @mcp.tool()
    def get_market_snapshot(
        symbol: Annotated[str, Field(description="Canonical symbol like 600519.SH")],
        days: Annotated[int, Field(ge=1, le=365, description="Lookback window in trading days")] = 30,
    ) -> str:
        """Get cached daily market bars and summary statistics for an A-share stock or ETF."""
        return toolbox.execute("get_market_snapshot", {"symbol": symbol, "days": days}).text

    @mcp.tool()
    def get_financial_metrics(
        symbol: Annotated[str, Field(description="Canonical symbol like 600519.SH or ETF like 512890.SH")],
        periods: Annotated[int, Field(ge=1, le=20, description="Number of reporting periods (for A-share stocks)")] = 4,
        year: Annotated[int | None, Field(ge=2000, le=2100, description="Optional reporting year YYYY (e.g. 2025 or 2023) for ETF top-10 holdings and industry allocation; omit for the latest available year")] = None,
    ) -> str:
        """Get deterministic financial metrics for A-share stocks, or top-10 holdings, industry allocation, and dividend profile for ETFs (supports optional historical reporting year)."""
        return toolbox.execute("get_financial_metrics", {"symbol": symbol, "periods": periods, "year": year}).text

    @mcp.tool()
    def search_announcements(
        symbol: Annotated[str, Field(description="Canonical symbol like 600519.SH or 512890.SH")],
        query: Annotated[str, Field(description="Semantic or keyword query for announcements and symbol news")],
        top_k: Annotated[int, Field(ge=1, le=20, description="Number of distinct parent contexts")] = 5,
        start_date: Annotated[str | None, Field(description="Optional inclusive start date YYYY-MM-DD (omit for latest announcements; pass historical dates like 2019-01-01 when user asks about older filings)")] = None,
        end_date: Annotated[str | None, Field(description="Optional inclusive end date YYYY-MM-DD")] = None,
    ) -> str:
        """Search official disclosures and recent symbol news via hybrid RAG with optional historical date range."""
        return toolbox.execute(
            "search_announcements",
            {
                "symbol": symbol,
                "query": query,
                "top_k": top_k,
                "start_date": start_date,
                "end_date": end_date,
            },
        ).text

    @mcp.tool()
    def get_watchlist_brief(
        trade_date: Annotated[str | None, Field(description="Optional YYYY-MM-DD trade date")] = None,
    ) -> str:
        """Get the EOD watchlist anomaly attribution brief for the latest or specified trade date."""
        return toolbox.execute("get_watchlist_brief", {"trade_date": trade_date}).text

    @mcp.tool()
    def get_market_news(
        query: Annotated[str | None, Field(description="Optional Chinese/English keyword, sector, or company name (e.g. 光模块, 中际旭创, 红利, 美联储降息) to search recent financial news across Eastmoney & Cailianpress; omit to get latest 7x24 broad market wire headlines")] = None,
        limit: Annotated[int, Field(ge=1, le=25, description="Maximum number of news items, sorted newest first")] = 10,
    ) -> str:
        """Search recent Chinese financial news by keyword/entity (Eastmoney news search + Cailianpress wire, newest first), or fetch latest 7x24 broad market wire headlines when query is omitted."""
        return toolbox.execute("get_market_news", {"query": query, "limit": limit}).text

    return mcp
