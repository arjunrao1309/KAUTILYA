"""Top-level router for the KAUTILYA API (mounted under /api/v1)."""
from fastapi import APIRouter, Depends

from app.api.deps import enforce_origin, no_store
from app.api.routes import (
    admin,
    analyst,
    auth,
    dossiers,
    jobs,
    operations,
    reports,
    uploads,
    verification,
)
from app.services import job_handlers  # noqa: F401  — registers the job handlers in this process

api_router = APIRouter(dependencies=[Depends(enforce_origin), Depends(no_store)])
api_router.include_router(auth.router)
api_router.include_router(verification.router)
api_router.include_router(reports.router)
api_router.include_router(uploads.router)
api_router.include_router(analyst.router)
api_router.include_router(dossiers.router)
api_router.include_router(jobs.router)
api_router.include_router(operations.router)
api_router.include_router(admin.router)
