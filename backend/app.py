import asyncio
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .market.adapter import ChinaEtfAdapter, MarketDataSource, UnitedStatesAdapter
from .market.models import Adjustment, MarketError
from .market.service import MarketService
from .market.sources import AKShareSource, BaostockSource
from .market.store import MarketStore

DATE_FORMAT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class SyncRequest(BaseModel):
    market: str = "CN_ETF"
    symbols: list[str] | None = None
    start_date: str
    end_date: str


def date_range(start: str, end: str) -> tuple[date, date]:
    if DATE_FORMAT.fullmatch(start) and DATE_FORMAT.fullmatch(end):
        try:
            first, last = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError:
            pass
        else:
            if first <= last:
                return first, last
    raise MarketError(400, "INVALID_DATE_RANGE", "Use YYYY-MM-DD with start_date <= end_date")


def create_app(
    data_dir: Path | None = None,
    primary: MarketDataSource | None = None,
    fallback: MarketDataSource | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        workspace = data_dir if data_dir is not None else Path(
            os.environ.get("QUANT_AGENT_DATA_DIR", ".quant-agent-data")
        )
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="market-writer") as writer:
            store = await asyncio.get_running_loop().run_in_executor(writer, MarketStore, workspace)
            app.state.store = store
            app.state.writer = writer
            app.state.market = MarketService(store, (
                ChinaEtfAdapter(
                    primary if primary is not None else AKShareSource(),
                    fallback if fallback is not None else BaostockSource(),
                ),
                UnitedStatesAdapter(),
            ))
            yield

    app = FastAPI(title="Quant Agent Market API", lifespan=lifespan)

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        request.state.request_id = request.headers.get("X-Request-Id") or uuid4().hex
        response = await call_next(request)
        response.headers["X-Request-Id"] = request.state.request_id
        return response

    @app.exception_handler(MarketError)
    async def market_error(request: Request, error: MarketError):
        return JSONResponse(
            {"code": error.code, "message": str(error), "details": error.details}, status_code=error.status,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        return JSONResponse({
            "code": "VALIDATION_ERROR",
            "message": "Request validation failed",
            "details": [{"field": list(item["loc"]), "message": item["msg"]} for item in error.errors()],
        }, status_code=422)

    @app.exception_handler(Exception)
    async def internal_error(request: Request, error: Exception):
        return JSONResponse(
            {"code": "INTERNAL_ERROR", "message": "Market service failed", "details": []},
            status_code=500,
            headers={"X-Request-Id": request.state.request_id},
        )

    @app.post("/api/v1/market/sync")
    async def sync(
        payload: SyncRequest,
        request: Request,
        key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ):
        if key is None or not key.strip():
            raise MarketError(400, "MISSING_IDEMPOTENCY_KEY", "Idempotency-Key is required")
        first, last = date_range(payload.start_date, payload.end_date)
        return await asyncio.get_running_loop().run_in_executor(
            request.app.state.writer, request.app.state.market.sync,
            payload.market, payload.symbols, first, last, key.strip(), request.state.request_id,
        )

    @app.get("/api/v1/market/bars")
    def bars(request: Request, symbol: str, start_date: str, end_date: str, adjust: Adjustment = "qfq"):
        first, last = date_range(start_date, end_date)
        symbol = symbol.strip().upper()
        return {
            "symbol": symbol, "market": "CN_ETF", "adjust": adjust,
            "bars": request.app.state.store.bars("CN_ETF", symbol, adjust, first, last),
        }

    return app


app = create_app()
