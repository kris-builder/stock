import asyncio
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import contextmanager
from time import monotonic
from typing import Annotated

import httpx
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, Field, StringConstraints, field_validator
from starlette.concurrency import run_in_threadpool

from ..market.store import MarketStore
from ..quant.backtest import BacktestEvaluator
from ..quant.requests import Symbol
from ..quant.sandbox import SandboxRunner
from ..quant.strategy_store import StrategyStore
from .graph import ResearchGraph
from .llm import LLMProvider, OpenAICompatibleProvider
from .store import ResearchStore


class ResearchRequest(BaseModel):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    universe: list[Symbol] = Field(min_length=1)
    model_profile: str | None = None
    max_iterations: int = Field(default=3, strict=True, ge=1, le=3)

    @field_validator("universe")
    @classmethod
    def unique_symbols(cls, symbols):
        if len(set(symbols)) != len(symbols):
            raise ValueError("Universe symbols must be unique")
        return symbols


class ResearchService:
    def __init__(self, store: ResearchStore, graph: ResearchGraph, workers: Executor):
        self.store = store
        self.graph = graph
        self.workers = workers

    def start(self, request: ResearchRequest):
        fields = request.model_dump()
        run_id = self.store.create(**fields)
        self.workers.submit(self.graph.run, {"run_id": run_id, **fields})
        return run_id


def event_stream(page, run_id, cursor):
    async def frames():
        next_sequence = cursor
        last_message = monotonic()
        while True:
            rows, terminal = await run_in_threadpool(page, run_id, next_sequence)
            for row in rows:
                next_sequence = row["sequence"]
                yield f'id: {row["id"]}\nevent: {row["event_type"]}\ndata: {row["data_json"]}\n\n'
                last_message = monotonic()
            if rows:
                continue
            if terminal:
                return
            if monotonic() - last_message >= 15:
                yield ": keep-alive\n\n"
                last_message = monotonic()
            await asyncio.sleep(0.15)

    return StreamingResponse(
        frames(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@contextmanager
def open_research_service(
    market: MarketStore, market_reader: Executor, strategies: StrategyStore, sandbox: SandboxRunner,
    evaluator: BacktestEvaluator, llm_provider: LLMProvider | None,
):
    store = ResearchStore(market.ledger)
    store.fail_interrupted_runs()
    with (
        httpx.Client(timeout=60.0) as client,
        SqliteSaver.from_conn_string(str(market.ledger)) as checkpointer,
        ThreadPoolExecutor(max_workers=2, thread_name_prefix="research") as workers,
    ):
        checkpointer.setup()
        provider = llm_provider if llm_provider is not None else OpenAICompatibleProvider(client)
        graph = ResearchGraph(store, strategies, sandbox, evaluator, provider, market, market_reader, checkpointer)
        yield ResearchService(store, graph, workers)


def create_research_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/research")

    @router.post("/runs", status_code=202)
    def start(payload: ResearchRequest, request: Request):
        run_id = request.app.state.research.start(payload)
        return {"run_id": run_id, "status": "PENDING"}

    @router.get("/runs/{run_id}/stream")
    def stream(
        run_id: str, request: Request, last_event_id: Annotated[str | None, Header()] = None,
    ):
        service = request.app.state.research
        cursor = service.store.cursor(run_id, last_event_id)
        return event_stream(service.store.page, run_id, cursor)

    @router.get("/memory")
    def memory(request: Request, sota_only: bool = False, limit: int = Query(default=20, ge=1, le=100)):
        return {"items": request.app.state.research.store.list_memory(sota_only=sota_only, limit=limit)}

    return router
