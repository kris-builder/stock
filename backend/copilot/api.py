
import logging
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, StringConstraints
from redis.exceptions import RedisError

from backend.market.models import Adjustment, MarketError
from .catalog import canonical_symbol
from .market import DEFAULT_DAYS, market_listing
from .service import CopilotService

logger = logging.getLogger(__name__)
DisplayText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00]+$")]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=200)]


class WatchlistRequest(BaseModel):
    symbol: str
    name: DisplayText | None = None
    asset_type: Literal["stock", "etf", "auto"] = "auto"
    group_name: DisplayText = "默认自选"


def error_response(status, code, message, details=None):
    return JSONResponse({"error": {"code": code, "message": message, "details": details or []}}, status_code=status)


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
        raise MarketError(503, "DATA_SOURCE_UNAVAILABLE", "Configure DATABASE_URL and REDIS_URL for Copilot")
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
        return result

    @router.delete("/watchlist/{symbol}")
    def remove_item(symbol: str, service: Service, key: IdempotencyKey = None):
        return service.watchlist.delete(canonical_symbol(symbol), idempotency_key(key))

    @router.get("/market/bars/{symbol}")
    def bars(
        symbol: str, service: Service, days: Annotated[int, Query(ge=1, le=1000)] = DEFAULT_DAYS,
        adjust: Adjustment = "qfq",
    ):
        symbol = canonical_symbol(symbol)
        listing = market_listing(symbol, service.catalog.get(symbol), service.watchlist.find(symbol))
        return service.market.bars(listing, days, adjust)

    return router
