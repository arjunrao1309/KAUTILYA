"""Server-side login sessions. The browser holds a random token; the database holds only its hash."""
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import Citizen, CitizenSession


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(db: Session, citizen: Citizen, *, ip: str | None, user_agent: str | None) -> str:
    """Add a session to the caller's transaction and return the raw token for the cookie."""
    token = secrets.token_urlsafe(32)
    now = _now()
    db.add(
        CitizenSession(
            id=uuid.uuid4(),
            citizen_id=citizen.id,
            token_hash=_hash_token(token),
            expires_at=now + timedelta(hours=settings.session_absolute_hours),
            last_seen_at=now,
            ip=ip,
            user_agent=(user_agent or "")[:255] or None,
        )
    )
    return token


def resolve_session(db: Session, token: str) -> tuple[CitizenSession, Citizen] | None:
    row = db.execute(
        select(CitizenSession, Citizen)
        .join(Citizen, Citizen.id == CitizenSession.citizen_id)
        .where(CitizenSession.token_hash == _hash_token(token))
    ).first()
    if row is None:
        return None
    session_row, citizen = row
    now = _now()
    if session_row.revoked_at is not None or session_row.expires_at <= now:
        return None
    if now - session_row.last_seen_at > timedelta(minutes=settings.session_idle_minutes):
        return None
    if citizen.status == "suspended":
        return None
    if now - session_row.last_seen_at > timedelta(seconds=60):
        session_row.last_seen_at = now
        db.commit()
    return session_row, citizen


def revoke_session(db: Session, token: str) -> uuid.UUID | None:
    """Mark a session revoked (caller commits). Returns the citizen id, or None if nothing to revoke."""
    session_row = db.scalar(select(CitizenSession).where(CitizenSession.token_hash == _hash_token(token)))
    if session_row is None or session_row.revoked_at is not None:
        return None
    session_row.revoked_at = _now()
    return session_row.citizen_id


def revoke_all_sessions(db: Session, citizen_id: uuid.UUID) -> None:
    """Sign a citizen out everywhere (caller commits). Used after password changes."""
    now = _now()
    for row in db.scalars(
        select(CitizenSession).where(
            CitizenSession.citizen_id == citizen_id, CitizenSession.revoked_at.is_(None)
        )
    ):
        row.revoked_at = now
