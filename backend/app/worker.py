"""Background worker entry point (Phase 5 §20).

Run one or more queues with::

    python -m app.worker                 # the default 'ingestion' queue
    python -m app.worker ingestion ocr   # several queues, round-robin

The worker registers itself for health monitoring, beats a heartbeat as it
works, recovers jobs orphaned by a crashed worker, drains delayed retries as
they come due, and dispatches each job to its registered handler. A job that
keeps failing is dead-lettered — never dropped, and never able to delete the
submission or evidence it was working on.
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import socket
import time
import uuid

from app.core.config import settings
from app.observability import metrics
from app.services import jobs
from app.services import job_handlers  # noqa: F401  (registers the handlers)

logger = logging.getLogger("kautilya.worker")

_shutdown = False


def _handle_stop(signum, frame) -> None:  # noqa: ARG001
    global _shutdown
    _shutdown = True
    logger.info("shutdown requested (signal %s); finishing current job", signum)


def _dispatch(queue_obj: jobs.JobQueue, queue: str, job_id: str, worker_id: str) -> None:
    job = queue_obj.get(job_id)
    if job is None:
        logger.warning("job %s vanished before it could run", job_id)
        queue_obj.mark_cancelled(job_id, queue, "missing")
        return

    if queue_obj.is_cancelled(job_id):
        queue_obj.mark_cancelled(job_id, queue, "cancelled before start")
        logger.info("job %s (%s) cancelled before start", job_id, job.kind)
        return

    handler = jobs.handler_for(job.kind)
    attempts = job.attempts + 1
    queue_obj.start(job_id, worker_id, attempts)

    if handler is None:
        queue_obj.mark_failed_or_retry(
            job_id, queue, f"no handler for kind '{job.kind}'", attempts=attempts, max_attempts=1
        )
        logger.error("job %s has no handler for kind '%s'", job_id, job.kind)
        return

    ctx = jobs.JobContext(job_id=job_id, queue_obj=queue_obj, kind=job.kind)
    started = time.perf_counter()
    try:
        result = handler(ctx, job.payload)
    except jobs.JobCancelled:
        queue_obj.mark_cancelled(job_id, queue, "cancelled")
        logger.info("job %s (%s) cancelled", job_id, job.kind)
    except Exception as exc:  # noqa: BLE001 — a worker must never die on one bad job
        status = queue_obj.mark_failed_or_retry(
            job_id, queue, f"{type(exc).__name__}: {exc}", attempts=attempts, max_attempts=job.max_attempts
        )
        logger.exception("job %s (%s) failed -> %s (attempt %s/%s)", job_id, job.kind, status, attempts, job.max_attempts)
    else:
        queue_obj.mark_succeeded(job_id, queue, result)
        logger.info("job %s (%s) succeeded", job_id, job.kind)
    finally:
        metrics.observe_job(queue, job.kind, time.perf_counter() - started)


def run(queues: list[str]) -> int:
    client = jobs.get_client()
    if client is None:
        logger.error("Redis is unavailable at %s:%s — worker cannot start", settings.redis_host, settings.redis_port)
        return 2

    queue_obj = jobs.JobQueue(client)
    worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    queue_obj.register_worker(worker_id, queues)
    logger.info("worker %s serving %s", worker_id, ", ".join(queues))

    recovered = sum(queue_obj.recover_orphans(q) for q in queues)
    if recovered:
        logger.info("recovered %s orphaned job(s)", recovered)

    signal.signal(signal.SIGINT, _handle_stop)
    try:
        signal.signal(signal.SIGTERM, _handle_stop)
    except (ValueError, AttributeError):  # pragma: no cover — not on every platform
        pass

    try:
        while not _shutdown:
            for queue in queues:
                queue_obj.heartbeat(worker_id)
                queue_obj.promote_due_retries(queue)
            for queue in queues:
                job_id = queue_obj.claim(queue, settings.jobs_poll_timeout_seconds)
                if job_id is None:
                    continue
                _dispatch(queue_obj, queue, job_id, worker_id)
                if _shutdown:
                    break
    finally:
        queue_obj.deregister_worker(worker_id)
        logger.info("worker %s stopped", worker_id)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="KAUTILYA background worker")
    parser.add_argument("queues", nargs="*", default=["ingestion"], help="queue names to serve")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    if settings.worker_metrics_port:
        from prometheus_client import start_http_server

        start_http_server(settings.worker_metrics_port)
        logger.info("worker metrics exposed on http://0.0.0.0:%s/metrics", settings.worker_metrics_port)
    return run(args.queues or ["ingestion"])


if __name__ == "__main__":
    raise SystemExit(main())
