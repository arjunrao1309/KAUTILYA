"""Officer (analyst) login sessions.

Mirrors the citizen session design: the browser holds a random token, the
database holds only its SHA-256 hash. A separate cookie name keeps the two
portals from interfering with each other even on the same host.
"""
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import AnalystSession, User


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_analyst_session(
    db: Session, analyst: User, *, ip: str | None, user_agent: str | None
) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    db.add(
        AnalystSession(
            id=uuid.uuid4(),
            analyst_id=analyst.id,
            token_hash=_hash_token(token),
            expires_at=now + timedelta(hours=settings.analyst_session_hours),
            last_seen_at=now,
            ip=ip,
            user_agent=(user_agent or "")[:255] or None,
        )
    )
    return token


def resolve_analyst_session(db: Session, token: str) -> tuple[AnalystSession, User] | None:
    row = db.execute(
        select(AnalystSession, User)
        .join(User, User.id == AnalystSession.analyst_id)
        .where(AnalystSession.token_hash == _hash_token(token))
    ).first()
    if row is None:
        return None
    session_row, analyst = row
    now = _now()
    if session_row.revoked_at is not None or session_row.expires_at <= now:
        return None
    if not analyst.is_active:
        return None
    if now - session_row.last_seen_at > timedelta(seconds=60):
        session_row.last_seen_at = now
        db.commit()
    return session_row, analyst


def revoke_analyst_session(db: Session, token: str) -> uuid.UUID | None:
    session_row = db.scalar(
        select(AnalystSession).where(AnalystSession.token_hash == _hash_token(token))
    )
    if session_row is None or session_row.revoked_at is not None:
        return None
    session_row.revoked_at = _now()
    return session_row.analyst_id


def revoke_all_analyst_sessions(db: Session, analyst_id: uuid.UUID, *, keep_id: uuid.UUID | None = None) -> int:
    """Sign an officer out everywhere (caller commits). Returns how many sessions were revoked.

    ``keep_id`` lets a password change keep the session that performed it alive.
    """
    now = _now()
    rows = db.scalars(
        select(AnalystSession).where(
            AnalystSession.analyst_id == analyst_id, AnalystSession.revoked_at.is_(None)
        )
    ).all()
    count = 0
    for row in rows:
        if keep_id is not None and row.id == keep_id:
            continue
        row.revoked_at = now
        count += 1
    return count


def rotate_on_password_change(db: Session, analyst_id: uuid.UUID, token: str) -> int:
    """Revoke every session for the officer except the one presenting ``token``."""
    current = db.scalar(
        select(AnalystSession).where(AnalystSession.token_hash == _hash_token(token))
    )
    keep = current.id if current is not None else None
    return revoke_all_analyst_sessions(db, analyst_id, keep_id=keep)
