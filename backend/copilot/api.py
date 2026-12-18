
import logging
from typing import Annotated, Literal

import anyio
import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import AwareDatetime, BaseModel, HttpUrl, StringConstraints
from redis.exceptions import RedisError

from backend.market.models import Adjustment, MarketError
from .catalog import canonical_symbol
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


class ChatStreamRequest(BaseModel):
    message: Annotated[str, StringConstraints(
        min_length=1, max_length=2000, pattern=r"^[^\x00]*[^\s\x00][^\x00]*$",
    )]
    symbol: str | None = None
    session_id: ChatIdentifier | None = None
    conversation_id: ChatIdentifier | None = None
    request_id: ChatIdentifier | None = None


def error_response(status, code, message, details=None):
    return JSONResponse({"error": {"code": code, "message": message, "details": details or []}}, status_code=status)


class ChatStreamingResponse(StreamingResponse):
    def __init__(self, stream):
        super().__init__(
            stream, media_type="text/event-stream; charset=utf-8",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self.stream = stream

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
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
            except (psycopg.OperationalError, RedisError):
                logger.exception("Copilot storage unavailable")
                return error_response(503, "DATA_SOURCE_UNAVAILABLE", "Copilot storage is unavailable")

        return wrapped


def get_service(request: Request) -> CopilotService:
    service = request.app.state.copilot
    if service is None:
        raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "Configure DATABASE_URL for Copilot")
    return service.ready()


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

    @router.post("/chat/stream")
    def chat_stream(payload: ChatStreamRequest, service: Service):
        symbol = canonical_symbol(payload.symbol) if payload.symbol is not None else None
        return ChatStreamingResponse(
            service.agent.stream_chat(
                payload.message, symbol, payload.session_id,
                conversation_id=payload.conversation_id, request_id=payload.request_id,
            ),
        )

    @router.get("/conversations/{conversation_id:path}/messages")
    def conversation_messages(
        conversation_id: ChatIdentifier, service: Service,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        before_seq: Annotated[int | None, Query(ge=1)] = None,
    ):
        return service.chat_store.list_messages(conversation_id, limit=limit, before_seq=before_seq)

    return router
