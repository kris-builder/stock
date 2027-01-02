"""Strict arguments for the three chat research tools."""

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, validate_call

Source = Literal[
    "get_market_snapshot",
    "get_financial_metrics",
    "search_announcements",
    "get_market_news",
    "public_web_search",
]
Depth = Literal["quick", "deep", "custom"]
Section = Literal["summary", "key_findings", "questions", "gaps", "evidence_refs", "hypothesis_updates"]
Page = Annotated[int, Field(ge=1, le=100000)]
Size = Annotated[int, Field(ge=1, le=20)]


def start_stock_research(
    symbol: str,
    objective: str,
    questions: list[str] | None = None,
    focus_areas: list[str] | None = None,
    depth: Depth = "quick",
    scope: list[Source] | None = None,
    as_of: str | None = None,
    force_refresh: bool = False,
    parent_report_id: str | None = None,
) -> dict:
    """委派个股研究，自动复用在途任务和报告。续研传 parent_report_id，默认继承原截止时间。"""
    return locals()


def get_research_status(
    task_id: str | None = None,
    symbol: str | None = None,
    status: str | None = None,
    kind: Literal["tasks", "reports"] = "tasks",
    from_date: str | None = None,
    to_date: str | None = None,
    page: Page = 1,
    limit: Size = 10,
) -> dict:
    """用 task_id 查进度，或按证券代码列出任务（可筛 status）或报告（kind=reports，可筛日期）。"""
    return locals()


def read_research_report(
    report_id: str, section: Section | None = None, page: Page = 1, page_size: Size = 5
) -> dict:
    """回读本人报告。原表和页码用 key_findings，反证用 questions 和 gaps，跟踪假设变化用 hypothesis_updates。"""
    return locals()


READ = {f.__name__: f for f in (get_research_status, read_research_report)}
WRITE = {"start_stock_research": start_stock_research}
VALIDATORS = {
    name: validate_call(config={"strict": True})(fn)
    for name, fn in (READ | WRITE).items()
}


def arguments(name, args):
    values = VALIDATORS[name](**args)
    for key in ("from_date", "to_date"):
        if values.get(key):
            date.fromisoformat(values[key])
    return {k: v for k, v in values.items() if v is not None}
