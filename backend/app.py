import asyncio
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .agent.api import create_research_router, open_research_service
from .agent.evidence import EvidenceProvider
from .agent.llm import LLMProvider
from .agent.risk_api import create_risk_router, open_risk_service
from .copilot.api import create_copilot_router
from .copilot.service import CopilotService
from .market.adapter import ChinaEtfAdapter, MarketDataSource, UnitedStatesAdapter
from .market.models import Adjustment, MarketError
from .market.service import MarketService
from .market.sources import AKShareSource, BaostockSource
from .market.store import MarketStore
from .paper.api import create_paper_router
from .paper.service import PaperTradingService
from .quant.backtest import BacktestEvaluator, EvaluationInput, WalkForwardBacktestEvaluator, load_history
from .quant.factors import list_factor_catalog
from .quant.matching import ExecutionTerms
from .quant.ml_api import create_ml_router
from .quant.ml_store import MLStore
from .quant.requests import BacktestRequest, PromoteRequest, StrategyRequest, StrategyVersionRequest
from .quant.sandbox import SubprocessSandbox
from .quant.strategy_store import StrategyStore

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
    *,
    backtest_evaluator: BacktestEvaluator | None = None,
    llm_provider: LLMProvider | None = None,
    evidence_provider: EvidenceProvider | None = None,
    paper_execution_terms: ExecutionTerms = ExecutionTerms(),
    copilot: CopilotService | None = None,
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
            app.state.strategies = await run_in_threadpool(StrategyStore, store.ledger)
            app.state.ml = await run_in_threadpool(MLStore, store.ledger)
            sandbox = SubprocessSandbox()
            app.state.paper = await run_in_threadpool(
                PaperTradingService, store, writer, sandbox, paper_execution_terms,
            )
            app.state.backtest = (
                backtest_evaluator if backtest_evaluator is not None else WalkForwardBacktestEvaluator(sandbox)
            )
            app.state.market = MarketService(store, (
                ChinaEtfAdapter(
                    primary if primary is not None else AKShareSource(),
                    fallback if fallback is not None else BaostockSource(),
                ),
                UnitedStatesAdapter(),
            ))
            with (
                open_research_service(store, writer, app.state.strategies, sandbox, app.state.backtest, llm_provider) as research,
                open_risk_service(store, writer, evidence_provider, llm_provider) as risk,
            ):
                app.state.research = research
                app.state.risk = risk
                app.state.copilot = copilot if copilot is not None else CopilotService.from_environment()
                if copilot is None and app.state.copilot is not None:
                    app.state.copilot.start_workers()
                try:
                    yield
                finally:
                    if app.state.copilot is not None:
                        app.state.copilot.close()

    app = FastAPI(title="Quant Agent Market API", lifespan=lifespan)
    app.include_router(create_research_router())
    app.include_router(create_risk_router())
    app.include_router(create_paper_router())
    app.include_router(create_copilot_router())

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

    @app.get("/api/v1/market/anomalies")
    async def anomalies(
        request: Request,
        symbols: str | None = None,
        as_of_date: str | None = None,
        portfolio_id: str | None = None,
    ):
        from .market.anomalies import scan_anomalies

        target = date_range(as_of_date, as_of_date)[0] if as_of_date is not None else None
        selected = symbols.split(",") if symbols is not None else None
        state = request.app.state
        return await asyncio.get_running_loop().run_in_executor(
            state.writer, scan_anomalies, state.store, selected, target, portfolio_id,
        )

    @app.post("/api/v1/strategies", status_code=201)
    def create_strategy(payload: StrategyRequest, request: Request):
        return request.app.state.strategies.create(
            payload.name, payload.description, payload.universe, payload.benchmark_symbol,
            payload.code, payload.params,
        )

    @app.get("/api/v1/strategies")
    def list_strategies(request: Request):
        return {"items": request.app.state.strategies.list()}

    @app.get("/api/v1/strategies/{strategy_id}")
    def get_strategy(strategy_id: str, request: Request):
        return request.app.state.strategies.detail(strategy_id)

    @app.post("/api/v1/strategies/{strategy_id}/versions", status_code=201)
    def create_strategy_version(strategy_id: str, payload: StrategyVersionRequest, request: Request):
        return request.app.state.strategies.add_version(strategy_id, payload.code, payload.params)

    @app.post("/api/v1/strategies/{strategy_id}/backtest")
    async def backtest(strategy_id: str, payload: BacktestRequest, request: Request):
        first, last = date_range(payload.start_date, payload.end_date)
        cash = Decimal(payload.initial_cash)
        rate = Decimal(payload.commission_rate)
        if cash <= 0 or rate > 1:
            raise MarketError(422, "VALIDATION_ERROR", "initial_cash must be positive and commission_rate at most one")

        state = request.app.state
        strategies = state.strategies
        universe, benchmark, code, params = await run_in_threadpool(
            strategies.backtest_input, strategy_id, payload.version_id,
        )
        market = await asyncio.get_running_loop().run_in_executor(
            state.writer, load_history, state.store, universe, benchmark, first, last,
        )
        if payload.walk_forward:
            WalkForwardBacktestEvaluator.validate_history(market)
        terms = ExecutionTerms(rate, Decimal(payload.min_commission), payload.slippage_bps)
        inputs = EvaluationInput(code, params, universe, market, cash, terms, walk_forward=payload.walk_forward)

        def evaluate_and_save():
            trials = strategies.start_trial(strategy_id, payload.version_id, payload.walk_forward)
            try:
                result = state.backtest.evaluate(inputs)
                return strategies.save_report(strategy_id, payload.version_id, trials, result)
            except Exception:
                if payload.walk_forward:
                    strategies.abort_trial(strategy_id, trials)
                raise

        return await run_in_threadpool(evaluate_and_save)

    @app.get("/api/v1/factors/catalog")
    def factor_catalog(family: Literal["kbar", "rolling"] | None = None):
        return {"items": list_factor_catalog(family)}

    @app.post("/api/v1/strategies/{strategy_id}/promote")
    def promote(
        strategy_id: str,
        payload: PromoteRequest,
        request: Request,
        key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ):
        if key is None or not key.strip():
            raise MarketError(400, "MISSING_IDEMPOTENCY_KEY", "Idempotency-Key is required")
        if Decimal(payload.initial_cash) <= 0:
            raise MarketError(422, "VALIDATION_ERROR", "initial_cash must be positive")
        return request.app.state.strategies.promote(
            strategy_id, payload.version_id, payload.initial_cash, key.strip(), request.state.request_id,
        )

    app.include_router(create_ml_router(date_range))
    return app


app = create_app()
