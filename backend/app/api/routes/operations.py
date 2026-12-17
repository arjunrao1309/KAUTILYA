"""Operations console API (Phase 7 §26).

A single, administrator-gated endpoint that returns the whole monitored system as
one JSON document — services, jobs, workers, LLM provider, capabilities, storage
capacity, disk, backup status and audit-chain integrity. It is the JSON view that
backs an operations dashboard; the same probes feed the Prometheus gauges at
``GET /metrics``.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import current_admin, get_db
from app.db.models import User
from app.observability import health

router = APIRouter(prefix="/operations", tags=["operations"])


@router.get("/snapshot")
def operations_snapshot(
    probe_llm: bool = Query(False, description="Also probe AI providers for reachability."),
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Every monitored subsystem in one document (administrator only)."""
    return health.system_snapshot(db=db, probe_llm=probe_llm)
