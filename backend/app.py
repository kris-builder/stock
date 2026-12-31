from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .copilot.api import create_copilot_router
from .copilot.models import MarketError
from .copilot.service import CopilotService


def create_app(
    service_or_path: CopilotService | Path | None = None, /, *, copilot: CopilotService | None = None,
) -> FastAPI:
    # Older fixtures pass a temporary directory before the injected service.
    if service_or_path is not None and not isinstance(service_or_path, Path):
        if copilot is not None:
            raise TypeError("copilot was provided twice")
        copilot = service_or_path

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        service = copilot if copilot is not None else CopilotService.from_environment()
        app.state.copilot = service
        try:
            if copilot is None and service is not None:
                service.start_workers()
            yield
        finally:
            if service is not None:
                service.close()

    app = FastAPI(title="Copilot API", lifespan=lifespan)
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

    return app


app = create_app()
