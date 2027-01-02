
import asyncio
import logging
from datetime import date
from typing import Annotated, Literal

import anyio
import psycopg
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    Query,
    Request,
    Response,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    HttpUrl,
    StrictBool,
    StrictInt,
    StringConstraints,
)

from backend.copilot.models import Adjustment, MarketError

from .catalog import canonical_symbol
from .chat_store import env_int
from .market import DEFAULT_DAYS, market_listing
from .service import CopilotService

logger = logging.getLogger(__name__)
DisplayText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00]+$")]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=200)]
ChatIdentifier = Annotated[str, StringConstraints(
    min_length=1, max_length=255, pattern=r"^[^\x00]*[^\s\x00][^\x00]*$",
)]


class AnnouncementRequest(BaseModel):
    symbol: str
    title: DisplayText
    published_at: AwareDatetime
    source_name: DisplayText
    source_url: HttpUrl
    content_markdown: Annotated[str, StringConstraints(min_length=1, max_length=250_000)]


class WatchlistRequest(BaseModel):
    symbol: str
    name: DisplayText | None = None
    asset_type: Literal["stock", "etf", "auto"] = "auto"
    group_name: DisplayText = "默认自选"


class WatchlistPatchRequest(BaseModel):
    model_config = {"extra": "forbid"}

    watch_focus: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^[^\x00]*$")] | None = None
    alert_enabled: StrictBool | None = None
    quiet_start: Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")] | None = None
    quiet_end: Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")] | None = None
    daily_limit: Annotated[StrictInt, Field(ge=0, le=50)] | None = None
    anomaly_pct_threshold: Annotated[float, Field(gt=0, le=100)] | None = None
    volume_ratio_threshold: Annotated[float, Field(gt=0, le=100)] | None = None
    group_name: DisplayText | None = None


MemoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]


class MemoryCreate(BaseModel):
    kind: Literal["profile", "core", "episode"]
    content: MemoryText
    category: DisplayText = "general"
    title: DisplayText | Literal[""] = ""
    seq_ranges: list[list[StrictInt]] = []
    day_date: date | None = None


class MemoryVersion(BaseModel):
    expected_version: StrictInt | None = None


class MemoryPatch(MemoryVersion):
    content: MemoryText
    title: DisplayText | Literal[""] | None = None
    category: DisplayText | None = None


class ChatStreamRequest(BaseModel):
    message: Annotated[str, StringConstraints(
        min_length=1, max_length=env_int("COPILOT_CHAT_MAX_MESSAGE_CHARS", 20000), pattern=r"^[^\x00]*[^\s\x00][^\x00]*$",
    )]
    symbol: str | None = None
    session_id: ChatIdentifier | None = None
    conversation_id: ChatIdentifier | None = None
    request_id: ChatIdentifier | None = None


def error_response(status, code, message, details=None):
    return JSONResponse({"error": {"code": code, "message": message, "details": details or []}}, status_code=status)


class ChatStreamingResponse(StreamingResponse):
    def __init__(self, stream, first=None):
        async def frames():
            yield first
            async for frame in stream:
                yield frame

        super().__init__(
            frames() if first is not None else stream, media_type="text/event-stream; charset=utf-8",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self.stream = stream

    async def stream_response(self, send):
        # Starlette's disconnect listener repeatedly cancels its AnyIO scope.
        # Forward one cancellation so LangGraph can await its pending node cleanup.
        task = asyncio.create_task(super().stream_response(send))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            task.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(task, return_exceptions=True)
            raise

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                if hasattr(self.stream, "aclose"):
                    await self.stream.aclose()
                else:
                    await run_in_threadpool(self.stream.close)


class CopilotRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def wrapped(request: Request):
            try:
                return await handle(request)
            except MarketError as exc:
                return error_response(exc.status, exc.code, str(exc), exc.details)
            except RequestValidationError as exc:
                invalid_symbol = any(item["loc"] == ("body", "symbol") for item in exc.errors())
                details = [{"field": list(item["loc"]), "message": item["msg"]} for item in exc.errors()]
                return error_response(400, "INVALID_SYMBOL" if invalid_symbol else "INVALID_REQUEST",
                                      "Request validation failed", details)
            except psycopg.OperationalError:
                logger.exception("Copilot storage unavailable")
                return error_response(503, "DATA_SOURCE_UNAVAILABLE", "Copilot storage is unavailable")

        return wrapped


def get_service(request: Request) -> CopilotService:
    service = request.app.state.copilot
    if service is None:
        raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "Configure DATABASE_URL for Copilot")
    return service.ready()


def get_owner_id(request: Request) -> str:
    return getattr(request.state, "owner_id", "default")


Owner = Annotated[str, Depends(get_owner_id)]


class TaskRequest(BaseModel):
    model_config = {"extra": "forbid"}
    task_type: Literal["eod_brief"]
    payload: dict


Service = Annotated[CopilotService, Depends(get_service)]


def idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    key = value.strip()
    if not key or "\x00" in key:
        raise MarketError(400, "INVALID_REQUEST", "Invalid Idempotency-Key")
    return key


def create_copilot_router() -> APIRouter:
    router = APIRouter(prefix="/api/copilot", route_class=CopilotRoute)

    @router.get("/research/plans")
    def research_plans(service: Service, owner: Owner, symbol: str | None = None,
            limit: int = Query(20, ge=1, le=100), page: int = Query(1, ge=1)):
        return service.research.list(owner, "plans", limit, page, symbol)

    @router.get("/research/plans/{id}")
    def research_plans_detail(id: str, service: Service, owner: Owner):
        return service.research.read(owner, "plans", id)

    @router.get("/research/tasks")
    def research_tasks(service: Service, owner: Owner, symbol: str | None = None,
            limit: int = Query(20, ge=1, le=100), page: int = Query(1, ge=1), status: str | None = None):
        return service.research.list(owner, "tasks", limit, page, symbol, status=status)

    @router.get("/research/tasks/{id}")
    def research_tasks_detail(id: str, service: Service, owner: Owner):
        return service.research.read(owner, "tasks", id)

    @router.get("/research/reports")
    def research_reports(service: Service, owner: Owner, symbol: str | None = None,
            limit: int = Query(20, ge=1, le=100), page: int = Query(1, ge=1), from_date: date | None = None, to_date: date | None = None):
        return service.research.list(owner, "reports", limit, page, symbol, from_date=from_date, to_date=to_date)

    @router.post("/research/reports/{id}/watch", status_code=201)
    def watch(id: str, payload: dict, service: Service, owner: Owner):
        return service.proactive.watch_from_report(owner, id, payload)

    @router.get("/research/reports/{id}")
    def research_reports_detail(id: str, service: Service, owner: Owner, section: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
        return service.research.read(owner, "reports", id, section, page, page_size)

    @router.get("/research/reports/{id}/documents/{document_id}")
    def research_attachment(id: str, document_id: str, service: Service, owner: Owner):
        return Response(service.research.attachment(owner,id,document_id),media_type="application/pdf",
                        headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff",
                                 "Content-Disposition":'attachment; filename="disclosure.pdf"'})

    @router.post("/research/plans", status_code=201)
    def research_create(service: Service, owner: Owner, payload: dict | None = None,
            key: IdempotencyKey = None):
        return service.research.write(owner, "create", None, payload or {}, idempotency_key(key))

    @router.patch("/research/plans/{id}", status_code=200)
    def research_edit(id: str, service: Service, owner: Owner, payload: dict | None = None,
            key: IdempotencyKey = None):
        return service.research.write(owner, "edit", id, payload or {}, idempotency_key(key))

    @router.post("/research/plans/{id}/start", status_code=202)
    def research_start(id: str, service: Service, owner: Owner, payload: dict | None = None,
            key: IdempotencyKey = None):
        return service.research.write(owner, "start", id, payload or {}, idempotency_key(key))

    @router.post("/research/tasks/{id}/cancel", status_code=200)
    def research_cancel(id: str, service: Service, owner: Owner, payload: dict | None = None,
            key: IdempotencyKey = None):
        return service.research.write(owner, "cancel", id, payload or {}, idempotency_key(key))

    @router.post("/research/tasks/{id}/retry", status_code=202)
    def research_retry(id: str, service: Service, owner: Owner, payload: dict | None = None,
            key: IdempotencyKey = None):
        return service.research.write(owner, "retry", id, payload or {}, idempotency_key(key))

    @router.post("/research/tasks/{id}/supplements", status_code=200)
    def research_supplement(id: str, service: Service, owner: Owner, payload: dict | None = None,
            key: IdempotencyKey = None):
        return service.research.write(owner, "supplement", id, payload or {}, idempotency_key(key))

    @router.post("/research/reports/{id}/continue", status_code=201)
    def research_continue(id: str, service: Service, owner: Owner, payload: dict | None = None,
            key: IdempotencyKey = None):
        return service.research.write(owner, "continue", id, payload or {}, idempotency_key(key))

    @router.get("/symbols/search")
    def search(
        service: Service, tasks: BackgroundTasks, q: Annotated[DisplayText, Query()],
        limit: Annotated[int, Query(ge=1, le=100)] = 10,
    ):
        result = service.catalog.search(q, limit)
        if result["items"]:
            tasks.add_task(service.catalog.warm)
        return result

    @router.get("/watchlist")
    def watchlist(service: Service):
        return service.watchlist.list()

    @router.post("/watchlist", status_code=201)
    def add_item(payload: WatchlistRequest, service: Service, tasks: BackgroundTasks, key: IdempotencyKey = None):
        result, listing = service.watchlist.add(
            canonical_symbol(payload.symbol), payload.name, payload.asset_type,
            payload.group_name, idempotency_key(key),
        )
        if listing is not None:
            tasks.add_task(service.market.warm, listing)
        service.brief.invalidate()
        return result

    @router.patch("/watchlist/{symbol}")
    def update_watchlist_item(symbol: str, payload: WatchlistPatchRequest, service: Service):
        result = service.watchlist.update_watch(
            canonical_symbol(symbol), payload.model_dump(exclude_none=True)
        )
        service.brief.invalidate()
        return result

    @router.post("/watchlist/check")
    def check_watchlist_alerts(
        service: Service,
        symbol: str | None = None,
        sync: bool = True,
    ):
        if symbol is not None:
            return service.proactive.check_symbol(canonical_symbol(symbol), sync=sync)
        return service.proactive.poll(sync=sync)

    @router.delete("/watchlist/{symbol}")
    def remove_item(symbol: str, service: Service, key: IdempotencyKey = None):
        result = service.watchlist.delete(canonical_symbol(symbol), idempotency_key(key))
        service.brief.invalidate()
        return result

    @router.get("/market/bars/{symbol}")
    def bars(
        symbol: str, service: Service, days: Annotated[int, Query(ge=1, le=1000)] = DEFAULT_DAYS,
        adjust: Adjustment = "qfq",
    ):
        symbol = canonical_symbol(symbol)
        listing = market_listing(symbol, service.catalog.get(symbol), service.watchlist.find(symbol))
        return service.market.bars(listing, days, adjust)

    @router.get("/financials/{symbol}")
    def financials(symbol: str, service: Service, periods: Annotated[int, Query(ge=1, le=40)] = 4):
        result, _ = service.financials.read(canonical_symbol(symbol), periods)
        return result

    @router.post("/announcements/ingest")
    def ingest_announcement(payload: AnnouncementRequest, service: Service, key: IdempotencyKey = None):
        symbol = canonical_symbol(payload.symbol)
        if not payload.content_markdown.strip() or "\x00" in payload.content_markdown:
            raise MarketError(400, "INVALID_REQUEST", "Provide non-empty Markdown without NUL characters")
        result = service.announcements.ingest(
            symbol, payload.title, payload.published_at, payload.source_name, str(payload.source_url),
            payload.content_markdown, idempotency_key(key),
        )
        service.brief.invalidate()
        return result

    @router.get("/announcements/search")
    def search_announcements(
        service: Service, symbol: str, q: Annotated[DisplayText, Query()],
        top_k: Annotated[int, Query(ge=1, le=50)] = 5,
    ):
        return service.announcements.search(canonical_symbol(symbol), q, top_k)

    @router.get("/financials/{symbol}/breakdown")
    def breakdown(symbol: str, service: Service):
        return service.breakdown.read(canonical_symbol(symbol))

    @router.get("/brief/eod")
    def eod_brief(service: Service, trade_date: str | None = None):
        return service.brief.get_brief(trade_date)

    @router.get("/memory")
    def memories(
        service: Service, owner: Owner, q: Annotated[str, Query(max_length=500, pattern=r"^[^\x00]*$")] = "",
        kind: Literal["profile", "core", "episode"] | None = None, category: DisplayText | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ):
        return service.memory_store.search(owner, query=q, kind=kind, category=category, limit=limit)

    @router.post("/memory", status_code=201)
    def create_memory(payload: MemoryCreate, service: Service, owner: Owner, key: IdempotencyKey = None):
        return service.memory_store.write("create", payload.model_dump(), owner=owner, key=idempotency_key(key))

    @router.patch("/memory/{memory_id}")
    def update_memory(memory_id: str, payload: MemoryPatch, service: Service, owner: Owner, key: IdempotencyKey = None):
        return service.memory_store.write("update", payload.model_dump(exclude_none=True), memory_id=memory_id,
                                          owner=owner, key=idempotency_key(key))

    @router.delete("/memory/{memory_id}")
    def delete_memory(memory_id: str, service: Service, owner: Owner, key: IdempotencyKey = None):
        return service.memory_store.write("delete", {}, memory_id=memory_id, owner=owner, key=idempotency_key(key))

    @router.post("/memory/{memory_id}/undo")
    def undo_memory(memory_id: str, service: Service, owner: Owner, key: IdempotencyKey = None):
        return service.memory_store.undo(memory_id, owner=owner, key=idempotency_key(key))

    @router.post("/memory/{memory_id}/forget")
    def forget_memory(memory_id: str, service: Service, owner: Owner, payload: MemoryVersion | None = None,
                      key: IdempotencyKey = None):
        return service.memory_store.write("delete", payload.model_dump(exclude_none=True) if payload else {},
                                          memory_id=memory_id, owner=owner, key=idempotency_key(key))

    @router.post("/memory/dreaming/run")
    def run_dreaming(service: Service, owner: Owner, conversation_id: ChatIdentifier = "main", force: bool = False):
        from .runs import conversation_for, missing
        if owner != "default":
            missing()
        conversation_id = conversation_for(owner, conversation_id)
        return service.memory_store.dreaming(conversation_id, force=force)

    @router.get("/notifications")
    def notifications(
        service: Service, status: str = "delivered", limit: int = Query(20, ge=1, le=100)
    ):
        from .notifications import list_notifications

        return list_notifications(service.database, status=status, limit=limit)

    @router.post("/notifications/{nid}/read")
    def read_notification(nid: str, service: Service):
        from .notifications import mark_read

        return mark_read(service.database, nid)

    @router.post("/notifications/{nid}/dismiss")
    def dismiss_notification(nid: str, service: Service):
        from .notifications import dismiss

        return dismiss(service.database, nid)

    @router.post("/notifications/{nid}/deep-research", status_code=202)
    def deep_research_notification(nid: str, service: Service, owner: Owner, key: IdempotencyKey = None):
        return service.proactive.trigger_deep_research(nid, owner=owner, key=idempotency_key(key))

    @router.get("/artifacts")
    def artifacts(service: Service, owner: Owner, limit: int = Query(20, ge=1, le=100)):
        with service.database.connect() as c:
            return {
                "items": c.execute(
                    """select id as report_id,task_id,symbol,created_at,content->>'summary' summary,null artifact_id
             from research_report where owner_id=%s union all
             select null,id,null,created_at,task_type,result_ref_json->>'artifact_id' from background_task
             where owner_id=%s and status='succeeded' and result_ref_json ? 'artifact_id' order by created_at desc limit %s""",
                    (owner, owner, limit),
                ).fetchall()
            }

    @router.post("/tasks", status_code=202)
    def dispatch(payload: TaskRequest, service: Service, owner: Owner, key: IdempotencyKey = None):
        return service.tasks.dispatch(owner, **payload.model_dump(), key=idempotency_key(key))

    @router.get("/tasks")
    def tasks(service: Service, owner: Owner):
        return service.tasks.read(owner)

    @router.get("/tasks/{tid}")
    def task(tid: str, service: Service, owner: Owner):
        return service.tasks.read(owner, tid)

    @router.post("/tasks/{tid}/cancel")
    def cancel_task(tid: str, service: Service, owner: Owner, response: Response):
        task = service.tasks.read(owner, tid, "cancel")
        response.status_code = 202 if task["status"] == "running" else 200
        return task

    @router.get("/tasks/{tid}/callbacks")
    def callbacks(tid: str, service: Service, owner: Owner):
        return service.tasks.read(owner, tid, "callbacks")

    @router.post("/tasks/{tid}/callbacks/redrive", status_code=202)
    def redrive(tid: str, service: Service, owner: Owner):
        return service.tasks.read(owner, tid, "redrive")

    @router.get("/tasks/{tid}/artifact")
    def artifact(tid: str, service: Service, owner: Owner):
        return service.tasks.read(owner, tid, "artifact")

    @router.post("/chat/cancel/{run_id}")
    def cancel_chat(run_id: str, service: Service, owner: Owner, response: Response):
        run = service.runs.cancel(owner, run_id)
        response.status_code = 202 if run["status"] == "running" else 200
        return run

    @router.post("/chat/stream")
    async def chat_stream(payload: ChatStreamRequest, service: Service, owner: Owner):
        symbol = canonical_symbol(payload.symbol) if payload.symbol is not None else None
        stream = service.agent.astream_chat(
            payload.message, symbol, payload.session_id,
            conversation_id=payload.conversation_id, request_id=payload.request_id, owner_id=owner,
        )
        # Acquire the lease before sending HTTP 200 so busy/duplicate requests still return 409.
        return ChatStreamingResponse(stream, await anext(stream))

    @router.get("/conversations/{conversation_id:path}/messages")
    def conversation_messages(
        conversation_id: ChatIdentifier, service: Service, owner: Owner,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        before_seq: Annotated[int | None, Query(ge=1)] = None,
    ):
        from .runs import conversation_for
        result = service.chat_store.list_messages(
            conversation_for(owner, conversation_id), limit=limit, before_seq=before_seq)
        return {**result, "conversation_id": conversation_id}

    return router
