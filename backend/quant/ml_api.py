import asyncio
from typing import Annotated

from fastapi import APIRouter, Header, Request
from starlette.concurrency import run_in_threadpool

from ..market.models import MarketError
from .backtest import load_history
from .ml_requests import MLCreateRequest
from .ml_store import create_digest


def create_ml_router(date_range):
    router = APIRouter(prefix="/api/v1/ml/models")

    @router.post("", status_code=201)
    async def create(
        payload: MLCreateRequest,
        request: Request,
        key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ):
        if key is None or not key.strip():
            raise MarketError(400, "MISSING_IDEMPOTENCY_KEY", "Idempotency-Key is required")
        key = key.strip()
        data = payload.model_dump(mode="json")
        digest = create_digest(data)
        state = request.app.state
        if (replayed := await run_in_threadpool(state.ml.replay, key, digest)) is not None:
            return replayed

        first, last = date_range(payload.start_date, payload.end_date)
        market = await asyncio.get_running_loop().run_in_executor(
            state.writer, load_history, state.store, payload.universe, payload.benchmark_symbol, first, last,
        )

        def train():
            # Load the numerical runtimes on the training worker.
            from .ml_engine import run_ml_backtest

            return run_ml_backtest(market, payload)

        result = await run_in_threadpool(train)
        return await run_in_threadpool(state.ml.save, key, digest, request.state.request_id, data, result)

    @router.get("")
    def list_models(request: Request):
        return {"items": request.app.state.ml.list()}

    @router.get("/{model_id}")
    def detail(model_id: str, request: Request):
        return request.app.state.ml.detail(model_id)

    return router
