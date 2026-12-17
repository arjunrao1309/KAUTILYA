"""Single-use password-reset / account-recovery tokens.

The token that is emailed (or, in development, returned to the caller) is random;
only its SHA-256 hash is stored. A token is single-use and time-boxed, and it is
invalidated the moment it is consumed or a newer one is issued for the same
subject. The same primitive serves both portal citizens and officer accounts.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import PasswordResetToken

SUBJECT_CITIZEN = "citizen"
SUBJECT_USER = "user"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue(
    db: Session,
    *,
    subject_type: str,
    subject_id: uuid.UUID,
    ip: str | None = None,
    ttl_minutes: int | None = None,
) -> str:
    """Invalidate any outstanding token for the subject and return a fresh raw token.

    The caller commits. Returning the raw token lets the surrounding workflow hand
    it to the delivery mechanism (email in production, an audited response in a
    deployment without a mail relay).
    """
    now = datetime.now(timezone.utc)
    # Only one live token per subject: issuing a new one retires the old.
    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.subject_type == subject_type,
            PasswordResetToken.subject_id == subject_id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    token = secrets.token_urlsafe(32)
    db.add(
        PasswordResetToken(
            id=uuid.uuid4(),
            subject_type=subject_type,
            subject_id=subject_id,
            token_hash=_hash(token),
            expires_at=now + timedelta(minutes=ttl_minutes or settings.password_reset_ttl_minutes),
            requested_ip=ip,
        )
    )
    return token


def consume(db: Session, token: str) -> tuple[str, uuid.UUID] | None:
    """Validate and burn a token. Returns ``(subject_type, subject_id)`` or None.

    The caller commits.
    """
    row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == _hash(token)))
    now = datetime.now(timezone.utc)
    if row is None or row.used_at is not None or row.expires_at <= now:
        return None
    row.used_at = now
    return row.subject_type, row.subject_id
