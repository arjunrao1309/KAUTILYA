"""Live operational probes and the administrator system snapshot (Phase 7 §26).

Every probe is defensive: an unreachable dependency is reported as a status, not
raised, so the snapshot always renders. The probes are the single source of truth
for both ``GET /health`` (main.py), the Prometheus gauges
(:mod:`app.observability.metrics`) and ``GET /api/v1/operations/snapshot``.
"""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import redis
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import engine

ROOT = Path(__file__).resolve().parents[3]
BACKUP_DIR = ROOT / "backups"
BACKUP_MANIFEST = BACKUP_DIR / "latest.json"

_STARTED_AT = time.time()


def _ok(detail: str, **extra) -> dict:
    return {"status": "ok", "detail": detail, **extra}


def _error(detail: str, **extra) -> dict:
    return {"status": "error", "detail": detail, **extra}


# ---- infrastructure ---------------------------------------------------------
def check_postgres() -> dict:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            version = conn.execute(text("SHOW server_version")).scalar_one()
        return _ok(f"PostgreSQL {version}")
    except Exception as exc:  # pragma: no cover - depends on a live server
        return _error(repr(exc))


def check_redis() -> dict:
    try:
        client = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password,
            socket_connect_timeout=2,
        )
        client.ping()
        return _ok(f"Redis {settings.redis_host}:{settings.redis_port}")
    except Exception as exc:
        return _error(repr(exc))


def check_chroma() -> dict:
    try:
        url = f"http://{settings.chroma_host}:{settings.chroma_port}/api/v2/heartbeat"
        httpx.get(url, timeout=2.0).raise_for_status()
        return _ok(f"ChromaDB {settings.chroma_host}:{settings.chroma_port}")
    except Exception as exc:
        return _error(repr(exc))


def check_storage() -> dict:
    try:
        from app.storage.object_store import get_store

        get_store().ensure_bucket()
        return _ok(f"S3 {settings.s3_endpoint_url}/{settings.s3_bucket}")
    except Exception as exc:
        return _error(repr(exc))


# ---- inventories ------------------------------------------------------------
def storage_usage() -> dict:
    """Object count and total bytes in the evidence bucket (capacity view)."""
    try:
        from app.storage.object_store import get_store

        usage = get_store().usage()
        return {"status": "ok", **usage}
    except Exception as exc:
        return {"status": "error", "objects": 0, "bytes": 0, "detail": repr(exc)}


def disk_usage(path: Path | None = None) -> dict:
    """Free/used/total bytes on the volume that holds the backup directory."""
    target = path or BACKUP_DIR
    probe = target if target.exists() else target.parent
    try:
        total, used, free = shutil.disk_usage(probe)
        return {"status": "ok", "path": str(probe), "total": total, "used": used, "free": free}
    except Exception as exc:
        return {"status": "error", "detail": repr(exc)}


def backup_status() -> dict:
    """Read the latest backup manifest written by ``scripts/backup.py``."""
    if not BACKUP_MANIFEST.exists():
        return {"status": "none", "detail": "no backup manifest found", "verified": False}
    try:
        data = json.loads(BACKUP_MANIFEST.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"status": "error", "detail": repr(exc), "verified": False}
    return {
        "status": "ok",
        "verified": bool(data.get("verified")),
        "created_at": data.get("created_at"),
        "path": data.get("path"),
        "encrypted": bool(data.get("encrypted")),
        "database_bytes": data.get("database_bytes"),
        "objects": data.get("objects"),
        "object_bytes": data.get("object_bytes"),
    }


def audit_status(db: Session) -> dict:
    """Hash-chain integrity and the number of recorded events (§24 auditing)."""
    from app.db.models import AuditEvent
    from app.security.audit import verify_chain

    try:
        intact, checked, bad_seq = verify_chain(db)
        total = db.scalar(select(func.count()).select_from(AuditEvent)) or 0
        return {
            "status": "ok" if intact else "error",
            "intact": bool(intact),
            "checked": checked,
            "total": int(total),
            "first_bad_seq": bad_seq,
        }
    except Exception as exc:
        return {"status": "error", "intact": False, "detail": repr(exc)}


def jobs_status() -> dict:
    """Queue depth, dead-letter counts and worker health (§20)."""
    from app.services import jobs as jobs_service

    unavailable = {"status": "unavailable", "available": False, "queues": [], "workers": []}
    client = jobs_service.get_client()
    if client is None:
        return unavailable
    try:
        queue_obj = jobs_service.JobQueue(client)
        queues = queue_obj.stats()
        workers = queue_obj.workers()
        return {
            "status": "ok",
            "available": True,
            "backend": settings.jobs_backend,
            "registered_kinds": jobs_service.kinds(),
            "queues": queues,
            "workers": workers,
            "workers_alive": sum(1 for w in workers if w["alive"]),
            "pending": sum(q["pending"] for q in queues),
            "processing": sum(q["processing"] for q in queues),
            "retrying": sum(q["retry"] for q in queues),
            "dead": sum(q["dead"] for q in queues),
        }
    except Exception as exc:
        return {**unavailable, "detail": repr(exc)}


def llm_status(probe: bool = False) -> dict:
    """Active provider, availability and, when asked, a live reachability probe."""
    try:
        from app.llm import llm

        return {"status": "ok", **llm.health(probe=probe)}
    except Exception as exc:
        return {"status": "error", "detail": repr(exc)}


def capabilities_status() -> dict:
    """Which real extraction tools (FFmpeg, Tesseract, ASR) are present."""
    try:
        from app.services import capabilities

        return {"status": "ok", **capabilities.report()}
    except Exception as exc:
        return {"status": "error", "detail": repr(exc)}


def service_summary() -> dict:
    """Compact up/down for the four backing services (for gauges)."""
    return {
        "postgres": check_postgres(),
        "redis": check_redis(),
        "chroma": check_chroma(),
        "storage": check_storage(),
    }


def system_snapshot(db: Session | None = None, *, probe_llm: bool = False) -> dict:
    """One JSON document covering every monitored subsystem (§26)."""
    owned = None
    if db is None:
        from app.db.session import SessionLocal

        owned = SessionLocal()
        db = owned
    try:
        services = service_summary()
        audit = audit_status(db)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "uptime_seconds": round(time.time() - _STARTED_AT, 1),
            "services": services,
            "jobs": jobs_status(),
            "llm": llm_status(probe=probe_llm),
            "capabilities": capabilities_status(),
            "storage": storage_usage(),
            "disk": disk_usage(),
            "backup": backup_status(),
            "audit": audit,
        }
    finally:
        if owned is not None:
            owned.close()
