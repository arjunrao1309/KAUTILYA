"""Append-only, hash-chained audit log: writer and verifier.

Each event stores the hash of the previous event, so changing or removing any past
event breaks every hash after it. The database also refuses UPDATE, DELETE and TRUNCATE.
"""
import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import AuditEvent

GENESIS_HASH = "0" * 64
_CHAIN_LOCK_KEY = 7_302_026_001  # arbitrary constant: serialises audit writers


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=True)


def _fields(prev_hash, occurred_at, actor_id, actor_service, action, target_type, target_id,
            purpose, details, correlation_id) -> dict:
    return {
        "prev_hash": prev_hash,
        "occurred_at": occurred_at.astimezone(timezone.utc).isoformat(),
        "actor_id": str(actor_id) if actor_id else None,
        "actor_service": actor_service,
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "purpose": purpose,
        "details": details,
        "correlation_id": str(correlation_id) if correlation_id else None,
    }


def _digest(fields: dict) -> str:
    return hashlib.sha256(_canonical(fields).encode("utf-8")).hexdigest()


def record_event(
    session: Session,
    *,
    action: str,
    actor_service: str = "citizen-portal",
    actor_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    purpose: str | None = None,
    details: dict | None = None,
    correlation_id: uuid.UUID | None = None,
) -> AuditEvent:
    """Add one event to the caller's transaction; it commits or rolls back with the caller's work."""
    session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CHAIN_LOCK_KEY})
    prev_hash = (
        session.scalar(select(AuditEvent.event_hash).order_by(AuditEvent.seq.desc()).limit(1))
        or GENESIS_HASH
    )
    occurred_at = datetime.now(timezone.utc)
    clean_details = json.loads(_canonical(details or {}))
    fields = _fields(prev_hash, occurred_at, actor_id, actor_service, action, target_type,
                     target_id, purpose, clean_details, correlation_id)
    event = AuditEvent(
        occurred_at=occurred_at,
        actor_id=actor_id,
        actor_service=actor_service,
        action=action,
        target_type=target_type,
        target_id=target_id,
        purpose=purpose,
        details=clean_details,
        correlation_id=correlation_id,
        prev_hash=prev_hash,
        event_hash=_digest(fields),
    )
    session.add(event)
    session.flush()
    return event


def verify_chain(session: Session) -> tuple[bool, int, int | None]:
    """Recompute the whole chain. Returns (intact, events_checked, first_bad_seq)."""
    prev_hash = GENESIS_HASH
    count = 0
    for event in session.scalars(select(AuditEvent).order_by(AuditEvent.seq)):
        fields = _fields(prev_hash, event.occurred_at, event.actor_id, event.actor_service,
                         event.action, event.target_type, event.target_id, event.purpose,
                         event.details, event.correlation_id)
        if event.prev_hash != prev_hash or event.event_hash != _digest(fields):
            return False, count, event.seq
        prev_hash = event.event_hash
        count += 1
    return True, count, None
