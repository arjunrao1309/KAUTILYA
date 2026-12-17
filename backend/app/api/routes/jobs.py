"""Background job inspection and worker health (Phase 5 §20).

Operational visibility into the Redis-backed queue: which queues hold work, how
deep they are, which workers are alive, and the state of any individual job. A
job can be cancelled — safely: cancellation is a flag the running handler checks
between stages, so a job is never killed mid-write.
"""
from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import current_admin, current_analyst, get_db
from app.db.models import User
from app.security.audit import record_event
from app.services import jobs as jobs_service

router = APIRouter(prefix="/jobs", tags=["jobs"])

_UNAVAILABLE = {"available": False, "reason": "Redis is not reachable; jobs run inline."}


def _client():
    client = jobs_service.get_client()
    if client is None:
        return None, None
    return client, jobs_service.JobQueue(client)


@router.get("")
def list_jobs(
    status_filter: str | None = Query(default=None, alias="status"),
    queue: str | None = None,
    target_id: str | None = None,
    limit: int = 50,
    analyst: User = Depends(current_analyst),
) -> dict:
    """List queued, running, retrying and dead-lettered jobs."""
    _, queue_obj = _client()
    if queue_obj is None:
        return {**_UNAVAILABLE, "jobs": []}
    limit = max(1, min(limit, 500))
    found = queue_obj.list(status=status_filter, queue=queue, target_id=target_id, limit=limit)
    return {"available": True, "jobs": [asdict(job) for job in found]}


@router.get("/stats")
def job_stats(analyst: User = Depends(current_analyst)) -> dict:
    """Per-queue depth: pending, processing, retrying and dead-lettered counts."""
    _, queue_obj = _client()
    if queue_obj is None:
        return {**_UNAVAILABLE, "queues": []}
    return {
        "available": True,
        "backend": jobs_service.settings.jobs_backend,
        "registered_kinds": jobs_service.kinds(),
        "queues": queue_obj.stats(),
    }


@router.get("/workers")
def job_workers(analyst: User = Depends(current_analyst)) -> dict:
    """Live worker heartbeats, with a staleness flag for each worker."""
    _, queue_obj = _client()
    if queue_obj is None:
        return {**_UNAVAILABLE, "workers": []}
    workers = queue_obj.workers()
    return {
        "available": True,
        "stale_after_seconds": jobs_service.settings.jobs_worker_stale_seconds,
        "workers": workers,
        "alive": sum(1 for worker in workers if worker["alive"]),
    }


@router.get("/kinds")
def job_kinds(analyst: User = Depends(current_analyst)) -> dict:
    """The job kinds this process knows how to run."""
    return {"kinds": jobs_service.kinds()}


@router.get("/{job_id}")
def job_detail(job_id: str, analyst: User = Depends(current_analyst)) -> dict:
    """The full state of one job, including progress and any error."""
    _, queue_obj = _client()
    if queue_obj is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE["reason"])
    job = queue_obj.get(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return asdict(job)


@router.post("/{job_id}/cancel")
def cancel_job(
    job_id: str,
    analyst: User = Depends(current_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Request cancellation of a job; the handler stops at the next stage boundary."""
    _, queue_obj = _client()
    if queue_obj is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE["reason"])
    if not queue_obj.request_cancel(job_id):
        job = queue_obj.get(job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found.")
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail=f"Job is already {job.status} and cannot be cancelled."
        )
    record_event(
        db,
        action="job.cancel_requested",
        actor_service="analyst-workstation",
        actor_id=analyst.id,
        target_type="job",
        target_id=job_id,
        purpose="operator requested job cancellation",
    )
    db.commit()
    return {"ok": True, "job_id": job_id, "status": "cancel_requested"}
