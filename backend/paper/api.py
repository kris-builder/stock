from datetime import date
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, StringConstraints

from ..market.models import MarketError


class SettlementRequest(BaseModel):
    as_of_date: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
    apply_risk_overlay: bool = False


def create_paper_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/paper/portfolios")

    @router.get("")
    def portfolios(request: Request):
        return request.app.state.paper.list_portfolios()

    @router.get("/{portfolio_id}/dashboard")
    def dashboard(portfolio_id: str, request: Request):
        return request.app.state.paper.dashboard(portfolio_id)

    @router.get("/{portfolio_id}/reviews")
    def reviews(portfolio_id: str, request: Request, limit: Annotated[int, Query(ge=1, le=100)] = 20):
        return request.app.state.paper.reviews(portfolio_id, limit)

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
        return request.app.state.paper.settle(
            portfolio_id, day, key.strip(), request.state.request_id, apply_risk_overlay=payload.apply_risk_overlay,
        )

    return router
