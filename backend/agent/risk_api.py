import re
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from typing import Annotated

import httpx
from fastapi import APIRouter, Header, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ..market.models import MarketError
from ..market.store import MarketStore
from ..quant.requests import Symbol
from .api import event_stream
from .evidence import EvidenceProvider, MarketWarehouseEvidenceProvider
from .llm import LLMProvider, OpenAICompatibleProvider
from .risk_debate import RiskDebate
from .risk_store import RiskDebateStore


def validate_date(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Use YYYY-MM-DD")
    return date.fromisoformat(value).isoformat()


AsOfDate = Annotated[str, AfterValidator(validate_date)]


class DebateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: list[Symbol] = Field(min_length=1)
    as_of_date: AsOfDate
    portfolio_id: str | None = None
    horizon_days: int = Field(default=30, strict=True, ge=1)


class RiskService:
    def __init__(self, debate: RiskDebate, workers: Executor):
        self.debate = debate
        self.store = debate.store
        self.workers = workers

    def start(self, key: str, payload: DebateRequest):
        fields = payload.model_dump()
        response, created = self.store.reserve(key, fields)
        if created:
            self.workers.submit(self.debate.run, response["debate_id"], fields)
        return response


@contextmanager
def open_risk_service(
    market: MarketStore, market_reader: Executor,
    evidence_provider: EvidenceProvider | None, llm_provider: LLMProvider | None,
):
    store = RiskDebateStore(market.ledger)
    store.fail_interrupted()
    provider = evidence_provider if evidence_provider is not None else MarketWarehouseEvidenceProvider(market)
    reader = market_reader if evidence_provider is None else None
    with httpx.Client(timeout=60.0) as client, ThreadPoolExecutor(max_workers=2, thread_name_prefix="risk") as workers:
        llm = llm_provider if llm_provider is not None else OpenAICompatibleProvider(client, max_tokens=4096)
        yield RiskService(RiskDebate(store, provider, reader, llm), workers)


def create_risk_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/risk")

    @router.post("/debates", status_code=202)
    def start(
        payload: DebateRequest, request: Request,
        key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ):
        if key is None or not key.strip():
            raise MarketError(400, "MISSING_IDEMPOTENCY_KEY", "Idempotency-Key is required")
        return request.app.state.risk.start(key.strip(), payload)

    @router.get("/debates/{debate_id}/stream")
    def stream(debate_id: str, request: Request, last_event_id: Annotated[str | None, Header()] = None):
        store = request.app.state.risk.store
        return event_stream(store.page, debate_id, store.cursor(debate_id, last_event_id))

    @router.get("/overlays/latest")
    def latest(request: Request, symbol: Symbol | None = None, as_of_date: AsOfDate | None = None):
        target = date.fromisoformat(as_of_date) if as_of_date is not None else None
        return request.app.state.risk.store.latest(symbol, target)

    return router
