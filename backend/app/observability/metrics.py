"""Prometheus instrumentation for KAUTILYA (Phase 7 §26).

A single module owns every metric family so instrumentation call-sites stay one
line. Series fall into three groups:

* **request/processing** — API requests, latency, LLM calls, token and cost
  consumption, OCR/ASR outcomes and background-job durations, incremented by the
  code that actually does the work;
* **live gauges** — service up/down, queue depth, worker count, storage usage,
  backup status and audit-chain integrity, refreshed from
  :mod:`app.observability.health` on each scrape (throttled);
* **process** — the standard Python/process collectors shipped by
  ``prometheus_client`` (CPU, memory, GC), registered in the default registry.

``GET /metrics`` renders this registry in the Prometheus text exposition format.
"""
from __future__ import annotations

import time

from prometheus_client import CONTENT_TYPE_LATEST, Gauge, Counter, Histogram, generate_latest
from prometheus_client import REGISTRY

# ---- request & processing ---------------------------------------------------
API_REQUESTS = Counter(
    "kautilya_api_requests_total",
    "HTTP requests handled by the API, by route template and status.",
    ["method", "endpoint", "status"],
)
API_LATENCY = Histogram(
    "kautilya_api_request_duration_seconds",
    "End-to-end API request latency in seconds.",
    ["method", "endpoint"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

LLM_CALLS = Counter(
    "kautilya_llm_calls_total",
    "LLM/ASR/vision provider calls, by provider, model and outcome.",
    ["provider", "model", "outcome"],
)
LLM_LATENCY = Histogram(
    "kautilya_llm_latency_seconds",
    "LLM provider call latency in seconds.",
    ["provider", "model"],
    buckets=(0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
LLM_TOKENS = Counter(
    "kautilya_llm_tokens_total",
    "Tokens billed/estimated, by kind (prompt|completion).",
    ["provider", "model", "kind"],
)
LLM_COST = Counter(
    "kautilya_llm_cost_usd_total",
    "Estimated provider cost in USD where pricing is known.",
    ["provider", "model"],
)

OCR_RUNS = Counter(
    "kautilya_ocr_operations_total",
    "OCR operations, by outcome (success|error|unavailable).",
    ["outcome"],
)
ASR_RUNS = Counter(
    "kautilya_asr_operations_total",
    "ASR operations, by outcome (success|error|unavailable).",
    ["outcome"],
)
JOB_DURATION = Histogram(
    "kautilya_job_duration_seconds",
    "Background job handler duration in seconds.",
    ["queue", "kind"],
    buckets=(0.1, 0.5, 1.0, 5.0, 15.0, 30.0, 60.0, 300.0),
)

# ---- live gauges ------------------------------------------------------------
SERVICE_UP = Gauge(
    "kautilya_service_up",
    "1 when a backing service answers its probe, else 0.",
    ["service"],
)
JOBS_PENDING = Gauge("kautilya_jobs_pending", "Pending jobs per queue.", ["queue"])
JOBS_PROCESSING = Gauge("kautilya_jobs_processing", "Jobs being processed per queue.", ["queue"])
JOBS_RETRY = Gauge("kautilya_jobs_retrying", "Jobs awaiting retry per queue.", ["queue"])
JOBS_DEAD = Gauge("kautilya_jobs_dead", "Dead-lettered jobs per queue.", ["queue"])
WORKERS_ALIVE = Gauge("kautilya_workers_alive", "Background workers with a fresh heartbeat.")
WORKERS_TOTAL = Gauge("kautilya_workers_total", "Background workers seen (alive or stale).")
STORAGE_OBJECTS = Gauge("kautilya_storage_objects", "Objects in the evidence bucket.")
STORAGE_BYTES = Gauge("kautilya_storage_bytes", "Total bytes in the evidence bucket.")
DISK_FREE_BYTES = Gauge("kautilya_disk_free_bytes", "Free bytes on the backup volume.", ["path"])
BACKUP_LAST_SUCCESS = Gauge(
    "kautilya_backup_last_success_timestamp_seconds",
    "Unix time of the newest backup described by the manifest (0 if none).",
)
BACKUP_VERIFIED = Gauge(
    "kautilya_backup_verified", "1 when the newest backup has been restore-verified, else 0."
)
AUDIT_CHAIN_INTACT = Gauge("kautilya_audit_chain_intact", "1 when the audit hash chain verifies.")
AUDIT_EVENTS = Gauge("kautilya_audit_events", "Total audit events recorded.")
LLM_PROVIDER_AVAILABLE = Gauge(
    "kautilya_llm_provider_available",
    "1 when an AI provider is configured and reachable, else 0.",
    ["provider"],
)

_LIVE_TTL_SECONDS = 5.0
_live_refreshed_at = 0.0


# ---- recording helpers ------------------------------------------------------
def observe_http(method: str, endpoint: str, status_code: int, seconds: float) -> None:
    API_REQUESTS.labels(method, endpoint, str(status_code)).inc()
    API_LATENCY.labels(method, endpoint).observe(seconds)


def observe_llm_generation(generation) -> None:
    """Record one traced generation (provider, model, latency, tokens, cost)."""
    provider = getattr(generation, "provider", "unknown") or "unknown"
    model = getattr(generation, "model_id", "") or "unknown"
    LLM_CALLS.labels(provider, model, "success").inc()
    LLM_LATENCY.labels(provider, model).observe((getattr(generation, "latency_ms", 0) or 0) / 1000.0)
    prompt_tokens = getattr(generation, "prompt_tokens", None)
    completion_tokens = getattr(generation, "completion_tokens", None)
    if prompt_tokens:
        LLM_TOKENS.labels(provider, model, "prompt").inc(prompt_tokens)
    if completion_tokens:
        LLM_TOKENS.labels(provider, model, "completion").inc(completion_tokens)
    cost = getattr(generation, "cost_usd", None)
    if cost:
        LLM_COST.labels(provider, model).inc(cost)


def observe_llm_failure(provider: str = "unknown", model: str = "unknown") -> None:
    LLM_CALLS.labels(provider or "unknown", model or "unknown", "error").inc()


def observe_ocr(ok: bool, *, unavailable: bool = False) -> None:
    outcome = "unavailable" if unavailable else ("success" if ok else "error")
    OCR_RUNS.labels(outcome).inc()


def observe_asr(ok: bool, *, unavailable: bool = False) -> None:
    outcome = "unavailable" if unavailable else ("success" if ok else "error")
    ASR_RUNS.labels(outcome).inc()


def observe_job(queue: str, kind: str, seconds: float) -> None:
    JOB_DURATION.labels(queue or "ingestion", kind or "unknown").observe(seconds)


# ---- live gauge refresh -----------------------------------------------------
def refresh_live_gauges(force: bool = False) -> bool:
    """Pull current values from the health probes into the gauges (throttled)."""
    global _live_refreshed_at
    now = time.monotonic()
    if not force and (now - _live_refreshed_at) < _LIVE_TTL_SECONDS:
        return False
    _live_refreshed_at = now

    from app.observability import health

    for name, probe in health.service_summary().items():
        SERVICE_UP.labels(name).set(1 if probe.get("status") == "ok" else 0)

    jobs = health.jobs_status()
    JOBS_PENDING.clear()
    JOBS_PROCESSING.clear()
    JOBS_RETRY.clear()
    JOBS_DEAD.clear()
    for queue in jobs.get("queues", []):
        q = queue["queue"]
        JOBS_PENDING.labels(q).set(queue["pending"])
        JOBS_PROCESSING.labels(q).set(queue["processing"])
        JOBS_RETRY.labels(q).set(queue["retry"])
        JOBS_DEAD.labels(q).set(queue["dead"])
    workers = jobs.get("workers", [])
    WORKERS_TOTAL.set(len(workers))
    WORKERS_ALIVE.set(sum(1 for w in workers if w.get("alive")))

    usage = health.storage_usage()
    STORAGE_OBJECTS.set(usage.get("objects", 0))
    STORAGE_BYTES.set(usage.get("bytes", 0))

    disk = health.disk_usage()
    if disk.get("status") == "ok":
        DISK_FREE_BYTES.labels(disk["path"]).set(disk["free"])

    backup = health.backup_status()
    verified = bool(backup.get("verified"))
    BACKUP_VERIFIED.set(1 if verified else 0)
    created = backup.get("created_at")
    if created:
        try:
            from datetime import datetime

            stamp = datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()
            BACKUP_LAST_SUCCESS.set(stamp)
        except Exception:
            pass

    from app.db.session import SessionLocal

    with SessionLocal() as db:
        audit = health.audit_status(db)
    AUDIT_CHAIN_INTACT.set(1 if audit.get("intact") else 0)
    AUDIT_EVENTS.set(audit.get("total", 0))

    llm = health.llm_status(probe=False)
    LLM_PROVIDER_AVAILABLE.labels(llm.get("provider", "offline")).set(
        1 if llm.get("available") else 0
    )
    return True


def render() -> tuple[bytes, str]:
    """Refresh the live gauges and render the whole registry, Prometheus-formatted."""
    try:
        refresh_live_gauges()
    except Exception:
        # A scrape must never fail because a probe did; the counters still render.
        pass
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
