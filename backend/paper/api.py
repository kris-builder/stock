from datetime import date
from typing import Annotated

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, StringConstraints

from ..market.models import MarketError


class SettlementRequest(BaseModel):
    as_of_date: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]


def create_paper_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/paper/portfolios")

    @router.get("")
    def portfolios(request: Request):
        return request.app.state.paper.list_portfolios()

    @router.get("/{portfolio_id}/dashboard")
    def dashboard(portfolio_id: str, request: Request):
        return request.app.state.paper.dashboard(portfolio_id)

    @router.post("/{portfolio_id}/run-eod")
    def run_eod(
        portfolio_id: str,
        payload: SettlementRequest,
        request: Request,
        key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ):
        if key is None or not key.strip():
            raise MarketError(400, "MISSING_IDEMPOTENCY_KEY", "Idempotency-Key is required")
        try:
            day = date.fromisoformat(payload.as_of_date)
        except ValueError as exc:
            raise MarketError(422, "VALIDATION_ERROR", "as_of_date must be a calendar date") from exc
        return request.app.state.paper.settle(portfolio_id, day, key.strip(), request.state.request_id)

    return router
