"""Typed argument builders shared by FastMCP and the graph guardrail."""

import json
import re
from datetime import date
from functools import wraps
from typing import Annotated, Literal

from pydantic import Field, validate_call

CANCEL_REQUEST = re.compile("取消|停掉|停止|终止|别跑")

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
) -> dict:
    """委派复杂个股研究。服务端先查在途和报告，自动匹配复用。普通行情不要调用。默认快速调研，只传 symbol、objective、questions，未经用户明确要求不传其他参数。"""
    return locals()


def continue_research(
    parent_report_id: str,
    questions: list[str],
    objective: str | None = None,
    focus_areas: list[str] | None = None,
    scope: list[Source] | None = None,
    as_of: str | None = None,
    depth: Depth = "quick",
) -> dict:
    """有新问题时基于报告续研，默认继承截止，新公告重查须显式给新截止。"""
    return locals()


def cancel_research(task_id: str) -> dict:
    """只在用户明确要求且唯一定位活跃任务后停止。"""
    return locals()


def get_research_status(
    task_id: str | None = None,
    symbol: str | None = None,
    status: str | None = None,
    page: Page = 1,
    limit: Size = 10,
) -> dict:
    """查询任务详情或按证券代码和状态发现页面和聊天任务。"""
    return locals()


def list_research_reports(
    symbol: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    page: Page = 1,
    limit: Size = 10,
) -> dict:
    """按证券代码和日期查报告摘要。"""
    return locals()


def read_research_report(
    report_id: str, section: Section | None = None, page: Page = 1, page_size: Size = 5
) -> dict:
    """回读本人报告。原表和页码用 key_findings，反证用 questions 和 gaps，跟踪假设变化用 hypothesis_updates。"""
    return locals()


READ = {
    f.__name__: f
    for f in (get_research_status, list_research_reports, read_research_report)
}
WRITE = {
    f.__name__: f for f in (start_stock_research, continue_research, cancel_research)
}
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


def register(mcp, toolbox, context):
    def bind(fn):
        @wraps(fn)
        def invoke(**kwargs):
            return toolbox.execute(fn.__name__, kwargs, context=context).data

        return invoke

    for fn in (READ | WRITE).values():
        mcp.tool()(bind(fn))


def batch_receipt(slot_messages, message):
    receipt = {}
    for msg in slot_messages:
        if not msg or msg["name"] not in VALIDATORS:
            continue
        data = json.loads(msg["content"])
        if data.get("code") in {"DAILY_BUDGET_EXHAUSTED", "BUDGET_EXHAUSTED"}:
            receipt = {"status": "budget_exhausted"}
            break
        if data.get("code") == "AMBIGUOUS_SYMBOL":
            return {"status": "clarify"}
        if data.get("status") in ("blocked", "error"):
            continue
        if msg["name"] in WRITE or msg["name"] == "read_research_report":
            receipt = data
        elif not receipt:
            if CANCEL_REQUEST.search(message):
                live = [
                    x
                    for x in data.get("items", [data])
                    if x.get("status") in ("pending", "running")
                ]
                if len(live) > 1:
                    receipt = data
                continue
            # Discovery is an intermediate step unless the user asks only for a listing or status.
            if re.search(
                r"(?:进度|状态|任务列表|报告列表|有哪些报告|有哪些任务|查看任务|列出报告|做完了吗|完成了吗|到哪了|怎么样了)[？?。！! ]*$",
                message,
            ) and not re.search(
                "顺便|同时|然后|再帮|续研|重查|分析|反证|章节", message
            ):
                receipt = data
    return receipt


def receipt(data, message):
    if data.get("freshness") == "local_only":
        return (
            (
                "已有部分报告，仍有缺口，资料截止 "
                if data.get("delivery_status") == "partial"
                else "已有报告，资料截止 "
            )
            + str(data["as_of"])
            + "，仅核对了本地资料，外部更新未核实。"
        )
    if data.get("section") or data.get("sections"):
        text = "已读取报告" + (
            "，报告仅部分完成" if data["delivery_status"] == "partial" else ""
        )
        if data["stop_reason"] == "conflicted":
            text += "，存在冲突"
        if "反证" in message and data["stop_reason"] != "conflicted":
            text += "，当前章节未单独证实反证"
        if data.get("section") == "hypothesis_updates":
            for item in data.get("items", []):
                if item["evidence_ids"]:
                    text += (
                        "，"
                        + {"supported": "获支持", "weakened": "被削弱", "uncertain": "仍存疑"}[item["status"]]
                        + "（"
                        + item["reason"]
                        + "）"
                    )
        if data.get("section") == "gaps":
            text += f"，共 {data['total_items']} 项缺口"
        if data.get("truncated"):
            text += "，该条过长，请打开原报告"
        return text + "。"
    if "items" in data:
        if sum(x.get("status") in ("pending", "running") for x in data["items"]) > 1:
            return "找到多项在途研究，请选择任务编号。"
        return f"本页找到 {len(data['items'])} 条研究记录。"
    if data.get("cancel_requested_at") and data["status"] == "running":
        return "正在停止研究，请以最终状态为准。"
    return {
        "needs_confirmation": "方案待确认，尚未启动。",
        "pending": "研究已排队，可以继续提问。",
        "running": "研究进行中，可以继续提问。",
        "succeeded": "研究已完成，可打开报告。",
        "failed": "研究失败，未生成报告。",
        "cancelled": "研究已停止。",
        "budget_exhausted": "研究预算不足，未启动新任务。",
        "ordinary": "该问题请使用普通查询。",
        "clarify": "请明确证券代码、任务或报告编号。",
    }.get(data.get("status"), "研究记录不可用，请核对编号。")
