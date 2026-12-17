"""Redis-backed background jobs (Phase 5 §20).

Resource-intensive work — multimodal extraction, embedding, RAG indexing and
dossier clustering — is moved out of the HTTP request path and onto workers that
pull from Redis. The queue is deliberately small and explicit rather than a
framework: one hash per job holds its whole state (status, attempts, progress,
result), one Redis list per named queue holds the pending work, a sorted set
holds delayed retries, a list holds the dead-letter jobs, and a hash holds live
worker heartbeats.

Guarantees that matter for an intelligence platform:

* **A failed job never destroys evidence.** The handlers keep the submission and
  its evidence on disk; a failure only marks the submission ``failed`` with a
  reason. Dead-lettering a job is about the *job*, never the data.
* **Idempotency.** ``enqueue(..., idempotency_key=...)`` returns the existing job
  instead of creating a duplicate, so a retried HTTP request cannot double-ingest.
* **At-least-once with recovery.** A worker claims a job into a processing list;
  if the worker dies, the next worker moves the orphaned job back to the queue.
* **Safe cancellation.** A cancel flag is checked between pipeline stages; a job
  is never killed mid-write.

When Redis is unreachable and ``jobs_backend`` is ``auto`` the caller runs the
job inline (synchronously) so the platform still works with no queue — the
response records which path was taken.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import redis

from app.core.config import settings

_KEY = "kautilya:job"
PENDING_LIST = f"{_KEY}:pending"
PROCESSING_LIST = f"{_KEY}:processing"
RETRY_ZSET = f"{_KEY}:retry"
DEAD_LIST = f"{_KEY}:dead"
WORKERS_HASH = f"{_KEY}:workers"
IDEM_KEY = f"{_KEY}:idem"
QUEUES_SET = f"{_KEY}:queues"

# Job status vocabulary.
QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
DEAD = "dead"
CANCELLED = "cancelled"
TERMINAL = frozenset({SUCCEEDED, FAILED, DEAD, CANCELLED})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _job_key(job_id: str) -> str:
    return f"{_KEY}:{job_id}"


def _cancel_key(job_id: str) -> str:
    return f"{_KEY}:cancel:{job_id}"


def _queue_pending(queue: str) -> str:
    return f"{PENDING_LIST}:{queue}"


def _queue_processing(queue: str) -> str:
    return f"{PROCESSING_LIST}:{queue}"


def _queue_retry(queue: str) -> str:
    return f"{RETRY_ZSET}:{queue}"


def _queue_dead(queue: str) -> str:
    return f"{DEAD_LIST}:{queue}"


def get_client() -> redis.Redis | None:
    """A Redis client, or ``None`` when none is configured/reachable."""
    try:
        client = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password,
            socket_connect_timeout=2,
            decode_responses=True,
        )
        client.ping()
        return client
    except Exception:
        return None


def available() -> bool:
    return get_client() is not None


@dataclass
class Job:
    id: str
    queue: str
    kind: str
    payload: dict[str, Any]
    status: str
    attempts: int
    max_attempts: int
    progress: int
    message: str | None
    error: str | None
    result: dict[str, Any] | None
    idempotency_key: str | None
    worker: str | None
    target_type: str | None
    target_id: str | None
    created_at: str | None
    updated_at: str | None
    started_at: str | None
    finished_at: str | None

    @classmethod
    def from_hash(cls, data: dict[str, str]) -> "Job":
        def _json(value: str | None) -> Any:
            if not value:
                return None
            try:
                return json.loads(value)
            except (TypeError, ValueError):
                return None

        def _int(value: str | None, default: int = 0) -> int:
            try:
                return int(value) if value is not None else default
            except (TypeError, ValueError):
                return default

        return cls(
            id=data.get("id", ""),
            queue=data.get("queue", ""),
            kind=data.get("kind", ""),
            payload=_json(data.get("payload")) or {},
            status=data.get("status", QUEUED),
            attempts=_int(data.get("attempts")),
            max_attempts=_int(data.get("max_attempts"), 1),
            progress=_int(data.get("progress")),
            message=data.get("message") or None,
            error=data.get("error") or None,
            result=_json(data.get("result")),
            idempotency_key=data.get("idempotency_key") or None,
            worker=data.get("worker") or None,
            target_type=data.get("target_type") or None,
            target_id=data.get("target_id") or None,
            created_at=data.get("created_at") or None,
            updated_at=data.get("updated_at") or None,
            started_at=data.get("started_at") or None,
            finished_at=data.get("finished_at") or None,
        )


class JobQueue:
    """Thin, typed wrapper over the Redis structures described above."""

    def __init__(self, client: redis.Redis) -> None:
        self.r = client

    # ---- creation ----------------------------------------------------------
    def enqueue(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        queue: str = "ingestion",
        idempotency_key: str | None = None,
        max_attempts: int | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> str:
        if idempotency_key:
            existing = self.r.get(f"{IDEM_KEY}:{idempotency_key}")
            if existing:
                return existing

        job_id = uuid.uuid4().hex
        self.r.hset(
            _job_key(job_id),
            mapping={
                "id": job_id,
                "queue": queue,
                "kind": kind,
                "payload": json.dumps(payload),
                "status": QUEUED,
                "attempts": "0",
                "max_attempts": str(max_attempts or settings.jobs_max_attempts),
                "progress": "0",
                "message": "",
                "error": "",
                "result": "",
                "idempotency_key": idempotency_key or "",
                "worker": "",
                "target_type": target_type or "",
                "target_id": target_id or "",
                "created_at": _now(),
                "updated_at": _now(),
                "started_at": "",
                "finished_at": "",
            },
        )
        self.r.sadd(QUEUES_SET, queue)
        if idempotency_key:
            self.r.set(
                f"{IDEM_KEY}:{idempotency_key}",
                job_id,
                ex=settings.upload_session_ttl_seconds,
            )
        self.r.rpush(_queue_pending(queue), job_id)
        return job_id

    # ---- reads ------------------------------------------------------------
    def get(self, job_id: str) -> Job | None:
        data = self.r.hgetall(_job_key(job_id))
        return Job.from_hash(data) if data else None

    def list(
        self,
        *,
        status: str | None = None,
        queue: str | None = None,
        target_id: str | None = None,
        limit: int = 50,
    ) -> list[Job]:
        queues = [queue] if queue else sorted(self.r.smembers(QUEUES_SET) or [])
        seen: set[str] = set()
        jobs: list[Job] = []
        for q in queues:
            for key in ("pending", "processing", "dead"):
                raw = (
                    self.r.lrange(_queue_pending(q), 0, -1)
                    if key == "pending"
                    else self.r.lrange(_queue_processing(q), 0, -1)
                    if key == "processing"
                    else self.r.lrange(_queue_dead(q), 0, -1)
                )
                for job_id in raw:
                    if job_id in seen:
                        continue
                    seen.add(job_id)
                    job = self.get(job_id)
                    if job:
                        jobs.append(job)
            for job_id in self.r.zrange(_queue_retry(q), 0, -1):
                if job_id in seen:
                    continue
                seen.add(job_id)
                job = self.get(job_id)
                if job:
                    jobs.append(job)

        if status:
            jobs = [j for j in jobs if j.status == status]
        if target_id:
            jobs = [j for j in jobs if j.target_id == target_id]
        jobs.sort(key=lambda j: j.created_at or "", reverse=True)
        return jobs[:limit]

    def stats(self) -> list[dict[str, Any]]:
        out = []
        for q in sorted(self.r.smembers(QUEUES_SET) or []):
            out.append(
                {
                    "queue": q,
                    "pending": self.r.llen(_queue_pending(q)),
                    "processing": self.r.llen(_queue_processing(q)),
                    "retry": self.r.zcard(_queue_retry(q)),
                    "dead": self.r.llen(_queue_dead(q)),
                }
            )
        return out

    # ---- mutations --------------------------------------------------------
    def request_cancel(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None:
            return False
        if job.status in TERMINAL:
            return False
        self.r.set(_cancel_key(job_id), "1", ex=settings.upload_session_ttl_seconds)
        self.r.hset(_job_key(job_id), mapping={"message": "cancellation requested", "updated_at": _now()})
        return True

    def is_cancelled(self, job_id: str) -> bool:
        return bool(self.r.get(_cancel_key(job_id)))

    def _finish(self, job_id: str, queue: str, status: str, **fields: str) -> None:
        fields.update({"status": status, "finished_at": _now(), "updated_at": _now()})
        self.r.hset(_job_key(job_id), mapping=fields)
        self.r.lrem(_queue_processing(queue), 1, job_id)
        self.r.delete(_cancel_key(job_id))

    def mark_succeeded(self, job_id: str, queue: str, result: dict[str, Any]) -> None:
        self._finish(job_id, queue, SUCCEEDED, progress="100", result=json.dumps(result), error="")

    def mark_cancelled(self, job_id: str, queue: str, message: str = "cancelled") -> None:
        self._finish(job_id, queue, CANCELLED, message=message)

    def mark_failed_or_retry(
        self, job_id: str, queue: str, error: str, *, attempts: int, max_attempts: int
    ) -> str:
        if attempts >= max_attempts:
            self.r.lpush(_queue_dead(queue), job_id)
            self._finish(job_id, queue, DEAD, error=error[:800])
            return DEAD
        delay = settings.jobs_retry_backoff_seconds * (2 ** (attempts - 1))
        self.r.hset(
            _job_key(job_id),
            mapping={
                "status": QUEUED,
                "error": error[:800],
                "message": f"retry {attempts}/{max_attempts} in {delay:.0f}s",
                "updated_at": _now(),
            },
        )
        self.r.lrem(_queue_processing(queue), 1, job_id)
        self.r.zadd(_queue_retry(queue), {job_id: time.time() + delay})
        return QUEUED

    # ---- worker claim loop ------------------------------------------------
    def promote_due_retries(self, queue: str) -> int:
        due = self.r.zrangebyscore(_queue_retry(queue), 0, time.time())
        for job_id in due:
            if self.r.zrem(_queue_retry(queue), job_id):
                self.r.rpush(_queue_pending(queue), job_id)
        return len(due)

    def claim(self, queue: str, timeout: int) -> str | None:
        job_id = self.r.blmove(
            _queue_pending(queue), _queue_processing(queue), timeout, "LEFT", "RIGHT"
        )
        return job_id

    def start(self, job_id: str, worker_id: str, attempts: int) -> None:
        self.r.hset(
            _job_key(job_id),
            mapping={
                "status": RUNNING,
                "worker": worker_id,
                "attempts": str(attempts),
                "started_at": _now(),
                "updated_at": _now(),
                "message": "running",
            },
        )

    def set_progress(self, job_id: str, progress: int, message: str | None = None) -> None:
        fields = {"progress": str(max(0, min(100, int(progress)))), "updated_at": _now()}
        if message is not None:
            fields["message"] = message[:200]
        self.r.hset(_job_key(job_id), mapping=fields)

    # ---- worker health ----------------------------------------------------
    def register_worker(self, worker_id: str, queues: list[str]) -> None:
        self.r.hset(
            WORKERS_HASH,
            worker_id,
            json.dumps({"heartbeat": time.time(), "queues": queues, "started_at": _now()}),
        )

    def heartbeat(self, worker_id: str) -> None:
        raw = self.r.hget(WORKERS_HASH, worker_id)
        data = json.loads(raw) if raw else {"queues": []}
        data["heartbeat"] = time.time()
        self.r.hset(WORKERS_HASH, worker_id, json.dumps(data))

    def deregister_worker(self, worker_id: str) -> None:
        self.r.hdel(WORKERS_HASH, worker_id)

    def workers(self) -> list[dict[str, Any]]:
        now = time.time()
        out = []
        for worker_id, raw in (self.r.hgetall(WORKERS_HASH) or {}).items():
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                data = {}
            last = float(data.get("heartbeat", 0))
            out.append(
                {
                    "worker_id": worker_id,
                    "queues": data.get("queues", []),
                    "started_at": data.get("started_at"),
                    "last_heartbeat_at": datetime.fromtimestamp(last, tz=timezone.utc).isoformat()
                    if last
                    else None,
                    "alive": (now - last) <= settings.jobs_worker_stale_seconds,
                }
            )
        out.sort(key=lambda w: w["worker_id"])
        return out

    def recover_orphans(self, queue: str) -> int:
        """Move jobs whose worker died back to the pending list."""
        alive = {w["worker_id"] for w in self.workers() if w["alive"]}
        recovered = 0
        for job_id in self.r.lrange(_queue_processing(queue), 0, -1):
            job = self.get(job_id)
            if job is None:
                self.r.lrem(_queue_processing(queue), 1, job_id)
                continue
            if job.worker and job.worker in alive:
                continue
            if self.r.lrem(_queue_processing(queue), 1, job_id):
                self.r.hset(
                    _job_key(job_id),
                    mapping={"status": QUEUED, "worker": "", "updated_at": _now(), "message": "recovered"},
                )
                self.r.rpush(_queue_pending(queue), job_id)
                recovered += 1
        return recovered


# ---- handler registry -------------------------------------------------------
JobHandler = Callable[["JobContext", dict[str, Any]], dict[str, Any]]
_HANDLERS: dict[str, JobHandler] = {}


def register(kind: str, handler: JobHandler) -> None:
    _HANDLERS[kind] = handler


def handler_for(kind: str) -> JobHandler | None:
    return _HANDLERS.get(kind)


def kinds() -> list[str]:
    return sorted(_HANDLERS)


class JobContext:
    """Passed to a handler: report progress, check cancellation, see the job id."""

    def __init__(self, job_id: str, queue_obj: JobQueue | None, kind: str) -> None:
        self.job_id = job_id
        self._queue = queue_obj
        self.kind = kind
        self._last_pct = -1

    def progress(self, pct: int, message: str | None = None) -> None:
        if self._queue is None:
            return
        if pct == self._last_pct and message is None:
            return
        self._last_pct = pct
        self._queue.set_progress(self.job_id, pct, message)

    def cancelled(self) -> bool:
        return bool(self._queue and self._queue.is_cancelled(self.job_id))

    def check_cancelled(self) -> None:
        if self.cancelled():
            raise JobCancelled(self.job_id)


class JobCancelled(Exception):
    """Raised by a handler when a cancellation request is observed."""


# ---- public entry point -----------------------------------------------------
def _has_live_worker(queue_obj: JobQueue, queue: str) -> bool:
    """True when at least one worker with a fresh heartbeat serves this queue."""
    try:
        workers = queue_obj.workers()
    except Exception:
        return False
    return any(
        worker.get("alive") and queue in (worker.get("queues") or [])
        for worker in workers
    )


def submit(
    kind: str,
    payload: dict[str, Any],
    *,
    queue: str = "ingestion",
    idempotency_key: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
) -> dict[str, Any]:
    """Queue a job when Redis is available; otherwise run it inline.

    Returns a small dict describing what happened: ``{"mode": "queued"|"inline",
    "job_id": ..., "status": ..., "result": ...}``. A caller decides what to do
    with a failed inline run, but the job never loses the underlying data.
    """
    backend = (settings.jobs_backend or "auto").lower()
    client = None if backend == "inline" else get_client()

    if client is not None:
        queue_obj = JobQueue(client)
        # In auto mode, only queue when a live worker is actually serving this
        # queue. Otherwise a report would sit in Redis forever with nobody to
        # ingest it; run it inline so it reaches its dossier instead.
        if backend != "auto" or _has_live_worker(queue_obj, queue):
            job_id = queue_obj.enqueue(
                kind,
                payload,
                queue=queue,
                idempotency_key=idempotency_key,
                target_type=target_type,
                target_id=target_id,
            )
            return {"mode": "queued", "job_id": job_id, "status": QUEUED}

    if backend == "redis":
        raise RuntimeError("jobs_backend=redis but Redis is unavailable")

    # Inline fallback: run the handler synchronously, no queue, no status.
    handler = handler_for(kind)
    if handler is None:
        raise RuntimeError(f"no handler registered for job kind '{kind}'")
    ctx = JobContext(job_id="inline", queue_obj=None, kind=kind)
    result = handler(ctx, payload)
    return {"mode": "inline", "job_id": None, "status": SUCCEEDED, "result": result}
