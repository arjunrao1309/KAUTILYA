"""Wires the KAUTILYA API into the FastAPI app."""
import logging
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.core.config import settings
from app.observability import metrics

logger = logging.getLogger("kautilya")


def install_portal_api(app: FastAPI) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.api_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )

    @app.middleware("http")
    async def record_request_metrics(request: Request, call_next):
        """Time every request and count it by route template and status (§26)."""
        started = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        endpoint = getattr(route, "path", request.url.path)
        metrics.observe_http(
            request.method, endpoint, response.status_code, time.perf_counter() - started
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Never echo submitted values back: they can contain passwords.
        detail = [{"loc": list(err["loc"]), "msg": err["msg"], "type": err["type"]} for err in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": detail})

    app.include_router(api_router, prefix="/api/v1")

    @app.on_event("startup")
    def seed_officer_accounts() -> None:
        """Create the development analyst and administrator accounts when passwords are configured."""
        from app.db.session import SessionLocal
        from app.services.analyst_accounts import ensure_seed_admin, ensure_seed_analyst

        try:
            with SessionLocal() as db:
                ensure_seed_analyst(db)
                ensure_seed_admin(db)
        except Exception:  # never let seeding stop the API from serving
            logger.exception("Officer account seeding failed")
