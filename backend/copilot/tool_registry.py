"""Local tool contracts shared by model discovery, progress events and execution."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from inspect import Parameter, signature
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    create_model,
    field_validator,
    model_validator,
)

from . import research_tools
from .catalog import canonical_symbol
from .models import MarketError


def _symbol(value: str) -> str:
    try:
        return canonical_symbol(value)
    except MarketError as exc:
        raise ValueError(str(exc)) from exc


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


def _iso_date(value: str) -> str:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return value


def _reject_nul(value: Any) -> None:
    if isinstance(value, str) and "\x00" in value:
        raise ValueError("Tool arguments must not contain NUL bytes")
    if isinstance(value, dict):
        for key, item in value.items():
            _reject_nul(key)
            _reject_nul(item)
    elif isinstance(value, list):
        for item in value:
            _reject_nul(item)


def _text(length: int):
    return StringConstraints(strip_whitespace=True, min_length=1, max_length=length)


Symbol = Annotated[str, AfterValidator(_symbol), Field(description="A-share or ETF code, e.g. 600519.SH")]
ShortText = Annotated[str, _text(120)]
LongQuery = Annotated[str, _text(500)]
Content = Annotated[str, _text(12000)]
IsoDate = Annotated[str, StringConstraints(strip_whitespace=True), AfterValidator(_iso_date), Field(json_schema_extra={"format": "date"})]
OptionalDate = Annotated[IsoDate | None, BeforeValidator(_blank_to_none)]
Limit = Annotated[int, Field(ge=1, le=50)]
MemoryKind = Literal["profile", "core", "episode"]
MAX_SEQ = 2**63 - 1


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    @field_validator("*", mode="before")
    @classmethod
    def default_integer(cls, value, info):
        # Older callers explicitly send null for optional limits and page offsets.
        default = cls.model_fields[info.field_name].default
        return default if value is None and type(default) is int else value


class SearchSymbol(ToolArgs):
    """Search A-share stocks or ETFs by 6-digit code, Chinese name, or pinyin initials."""

    query: ShortText
    limit: Limit = 10


class MarketSnapshot(ToolArgs):
    """Get cached daily market bars and summary statistics for an A-share stock or ETF."""

    symbol: Symbol
    days: int = Field(30, ge=1, le=365, description="Lookback window in trading days")


class FinancialMetrics(ToolArgs):
    """Get stock financial metrics or ETF top-10 holdings, industry allocation and dividend profile."""

    symbol: Symbol
    periods: int = Field(4, ge=1, le=20, description="Number of reporting periods for stocks")
    year: Annotated[int | None, BeforeValidator(_blank_to_none)] = Field(
        None, ge=2000, le=2100, description="ETF reporting year, omit for the latest available year"
    )


class DateRange(ToolArgs):
    start_date: OptionalDate = Field(None, description="Inclusive start date YYYY-MM-DD")
    end_date: OptionalDate = Field(None, description="Inclusive end date YYYY-MM-DD")

    @model_validator(mode="after")
    def ordered(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date must be <= end_date")
        return self


class Announcements(DateRange):
    """Search official disclosures and recent symbol news, optionally over a historical date range."""

    symbol: Symbol
    query: ShortText
    top_k: int = Field(5, ge=1, le=20, description="Number of distinct parent contexts")


class WatchlistBrief(ToolArgs):
    """Get the EOD watchlist anomaly attribution brief for the latest or specified trade date."""

    trade_date: OptionalDate = None


class MarketNews(ToolArgs):
    """Search Eastmoney and Cailianpress news by keyword, sector or company. Omit query for latest headlines."""

    query: Annotated[ShortText | None, BeforeValidator(_blank_to_none)] = None
    limit: int = Field(10, ge=1, le=25)


class WebSearch(ToolArgs):
    """Search public web sources for a free-form question. Never include private user information."""

    query: LongQuery
    limit: int = Field(5, ge=1, le=20)


class CachedOutput(ToolArgs):
    """Read a tool output by exactly one ID, using next_offset_bytes to continue."""

    artifact_id: Annotated[str, _text(128)] | None = None
    entry_id: Annotated[str, _text(128)] | None = None
    offset_bytes: int = Field(0, ge=0, le=MAX_SEQ)
    limit_bytes: int = Field(8192, ge=1, le=MAX_SEQ)
    section: LongQuery | None = None

    @model_validator(mode="after")
    def exactly_one_id(self):
        if (self.artifact_id is None) == (self.entry_id is None):
            raise ValueError("Specify exactly one of artifact_id or entry_id")
        return self


class SearchHistory(DateRange):
    """Find closed conversation turns by keyword or inclusive Shanghai dates (YYYY-MM-DD)."""

    query: Annotated[LongQuery | None, BeforeValidator(_blank_to_none)] = None
    limit: Limit = 10

    @model_validator(mode="after")
    def has_filter(self):
        if not (self.query or self.start_date or self.end_date):
            raise ValueError("Provide a query or date range")
        return self


class ReadHistory(ToolArgs):
    """Browse earlier messages by closed sequence range (start_seq/end_seq), exact turn_id, or open cursors (after_seq/before_seq)."""

    before_seq: Annotated[int | None, BeforeValidator(_blank_to_none)] = Field(None, ge=1, le=MAX_SEQ)
    after_seq: Annotated[int | None, BeforeValidator(_blank_to_none)] = Field(None, ge=0, le=MAX_SEQ)
    start_seq: Annotated[int | None, BeforeValidator(_blank_to_none)] = Field(None, ge=1, le=MAX_SEQ)
    end_seq: Annotated[int | None, BeforeValidator(_blank_to_none)] = Field(None, ge=1, le=MAX_SEQ)
    turn_id: Annotated[str | None, BeforeValidator(_blank_to_none)] = Field(None, min_length=1, max_length=128)
    limit: Limit = 20

    @model_validator(mode="after")
    def ordered_seq(self):
        if self.start_seq is not None and self.end_seq is not None and self.start_seq > self.end_seq:
            raise ValueError("start_seq must be <= end_seq")
        return self


class MemorySearch(ToolArgs):
    """Search active personal memories (profile/core/episode). 摘要够用即停；仅当用户追问具体原话、反驳细节或摘要缺少精确数字时，再按返回的 seq_ranges 调用 read_chat_history 展开原文。"""

    query: LongQuery | Literal[""] = ""
    kind: MemoryKind | None = None
    category: ShortText | None = None
    limit: Limit = 10

    @field_validator("query", "category", mode="before")
    @classmethod
    def empty_search(cls, value, info):
        if value is None or value == "":
            return cls.model_fields[info.field_name].default
        return value


class MemoryWrite(ToolArgs):
    """Record a durable profile, core rule, or high-value episode memory directly."""

    kind: MemoryKind
    content: Content
    title: ShortText | Literal[""] = ""
    category: ShortText = "general"
    basis: Literal["explicit_user_statement", "inferred"] = "explicit_user_statement"


class MemoryForget(ToolArgs):
    """Delete a memory entry when the user explicitly asks to remove or forget it."""

    memory_id: Annotated[str, _text(36)]
    expected_version: int | None = None


class MemoryUpdate(MemoryForget):
    """Update an existing memory directly (previous content is kept for single-step undo)."""

    content: Content
    title: ShortText | None = None
    category: ShortText | None = None


class GoalList(ToolArgs):
    """List current goals and approval state."""


class GoalFields(ToolArgs):
    task_type: str | None = None
    task_payload: dict | None = None
    schedule_type: str | None = None
    schedule_spec: dict | None = None
    timezone: str | None = None


class GoalCreate(GoalFields):
    """Save a plan requiring explicit user approval."""

    title: str
    objective: str


class GoalUpdate(GoalFields):
    """Edit a plan, requiring renewed user approval."""

    goal_id: str = Field(min_length=1)
    expected_version: int
    title: str | None = None
    objective: str | None = None
    status: str | None = None


class TaskDispatch(ToolArgs):
    """Dispatch an approved end-of-day brief."""

    goal_id: str = Field(min_length=1)
    task_type: Literal["eod_brief"]
    payload: dict


@dataclass(frozen=True)
class Tool:
    model: type[BaseModel]
    label: str
    group: Literal["market", "history", "memory", "goal", "research"] = "market"
    write: bool = False


def _research_tool(fn, label: str) -> Tool:
    # Keep the existing strict research signatures as the only field definitions.
    fields = {
        p.name: (p.annotation, ... if p.default is Parameter.empty else p.default)
        for p in signature(fn).parameters.values()
    }
    model = create_model(fn.__name__, __doc__=fn.__doc__, __base__=ToolArgs, **fields)
    return Tool(model, label, "research", fn.__name__ in research_tools.WRITE)


TOOL_REGISTRY = {
    "search_symbol": Tool(SearchSymbol, "正在检索证券代码与名称..."),
    "get_market_snapshot": Tool(MarketSnapshot, "正在核对历史行情走势..."),
    "get_financial_metrics": Tool(FinancialMetrics, "正在查阅财务指标或基金持仓分布..."),
    "search_announcements": Tool(Announcements, "正在检索公开公告与相关资讯..."),
    "get_watchlist_brief": Tool(WatchlistBrief, "正在整理盘后自选异动简报..."),
    "get_market_news": Tool(MarketNews, "正在查阅最新权威财经快讯..."),
    "web_search": Tool(WebSearch, "正在联网检索公开资料..."),
    "read_cached_output": Tool(CachedOutput, "正在读取缓存结果", "history"),
    "search_chat_history": Tool(SearchHistory, "正在搜索对话记录", "history"),
    "read_chat_history": Tool(ReadHistory, "正在读取对话记录", "history"),
    "memory_search": Tool(MemorySearch, "正在检索个人记忆", "memory"),
    "memory_write": Tool(MemoryWrite, "正在记录个人记忆", "memory", write=True),
    "memory_update": Tool(MemoryUpdate, "正在修订个人记忆", "memory", write=True),
    "memory_forget": Tool(MemoryForget, "正在遗忘个人记忆", "memory", write=True),
    "goal_list": Tool(GoalList, "正在查看目标", "goal"),
    "goal_create": Tool(GoalCreate, "正在创建目标", "goal", write=True),
    "goal_update": Tool(GoalUpdate, "正在修改目标", "goal", write=True),
    "task_dispatch": Tool(TaskDispatch, "正在派发后台任务", "goal", write=True),
    "get_research_status": _research_tool(research_tools.get_research_status, "正在查找研究任务或报告"),
    "read_research_report": _research_tool(research_tools.read_research_report, "正在核验报告章节"),
    "start_stock_research": _research_tool(research_tools.start_stock_research, "正在委派研究"),
}
TOOL_LABELS = {name: tool.label for name, tool in TOOL_REGISTRY.items()}
ALLOWED_TOOLS = frozenset(TOOL_REGISTRY)
WRITE_TOOLS = frozenset(name for name, tool in TOOL_REGISTRY.items() if tool.write)
READ_ONLY_TOOLS = ALLOWED_TOOLS - WRITE_TOOLS
HISTORY_TOOLS = frozenset(name for name, tool in TOOL_REGISTRY.items() if tool.group == "history")
MEMORY_TOOLS = frozenset(name for name, tool in TOOL_REGISTRY.items() if tool.group == "memory")
MEMORY_WRITE_TOOLS = MEMORY_TOOLS & WRITE_TOOLS
PERSONAL_TOOLS = frozenset(name for name, tool in TOOL_REGISTRY.items() if tool.group in {"memory", "goal", "research"})


def validate_tool_args(tool_name: str, args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise TypeError("tool arguments must be a JSON object")
    tool = TOOL_REGISTRY.get(tool_name)
    if tool is None:
        raise ValueError(f"Tool '{tool_name}' is not in the whitelist")
    _reject_nul(args)
    if tool.group == "research":
        return research_tools.arguments(tool_name, args)
    return tool.model.model_validate(args).model_dump(exclude_none=tool.group == "goal")


def export_openai_tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": tool.model.__doc__,
                "parameters": tool.model.model_json_schema(),
            },
        }
        for name, tool in TOOL_REGISTRY.items()
    ]
