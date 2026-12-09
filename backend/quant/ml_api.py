import asyncio
from typing import Annotated

from fastapi import APIRouter, Header, Request
from starlette.concurrency import run_in_threadpool

from ..market.models import MarketError
from .backtest import load_history
from .ml_requests import MLCreateRequest, MLEvaluateRequest, MLPromoteRequest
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

    @router.post("/{model_id}/evaluate")
    async def evaluate(model_id: str, request: Request, payload: MLEvaluateRequest | None = None):
        state = request.app.state
        model = await run_in_threadpool(state.ml.detail, model_id)
        if model["status"] == "PAPER_ACTIVE":
            raise MarketError(409, "ALREADY_ACTIVE", "ML model has already been promoted")
        config = MLCreateRequest.model_validate({
            **model["config"], **{field: model[field] for field in (
                "name", "model_type", "universe", "benchmark_symbol", "start_date", "end_date",
            )},
        })
        first, last = date_range(config.start_date, config.end_date)
        market = await asyncio.get_running_loop().run_in_executor(
            state.writer, load_history, state.store, config.universe, config.benchmark_symbol, first, last,
        )

        def evaluate_gate():
            from .ml_gate import evaluate_ml_gate

            return evaluate_ml_gate(market, config)

        gate = await run_in_threadpool(evaluate_gate)
        return await run_in_threadpool(state.ml.save_gate, model_id, gate)

    @router.post("/{model_id}/promote")
    def promote(
        model_id: str,
        payload: MLPromoteRequest,
        request: Request,
        key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ):
        if key is None or not key.strip():
            raise MarketError(400, "MISSING_IDEMPOTENCY_KEY", "Idempotency-Key is required")
        return request.app.state.ml.promote(model_id, payload.initial_cash, key.strip(), request.state.request_id)

    return router
