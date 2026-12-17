"""Officer account seeding and lookup helpers for the analyst workstation."""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import User
from app.security.passwords import hash_password, needs_rehash

logger = logging.getLogger("kautilya")


def ensure_seed_analyst(db: Session) -> User | None:
    """Create or refresh the development analyst account.

    Runs on startup. When no password is configured nothing is created, so the
    platform never ships a default credential.
    """
    if not settings.analyst_seed_password:
        return None

    account = db.scalar(select(User).where(User.username == settings.analyst_seed_username))
    if account is None:
        account = User(
            username=settings.analyst_seed_username,
            display_name=settings.analyst_seed_display_name,
            role=settings.analyst_seed_role,
            clearance=3,
            jurisdiction="National Capital Region",
            is_active=True,
            password_hash=hash_password(settings.analyst_seed_password),
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        logger.info("Seeded analyst account '%s'.", settings.analyst_seed_username)
        return account

    # Keep the seeded credential in step with configuration, and rehash if the
    # Argon2 parameters have moved on.
    changed = False
    if not account.password_hash or needs_rehash(account.password_hash):
        account.password_hash = hash_password(settings.analyst_seed_password)
        changed = True
    if not account.is_active:
        account.is_active = True
        changed = True
    if changed:
        db.commit()
    return account


def ensure_seed_admin(db: Session) -> User | None:
    """Create or refresh the development administrator account.

    Same contract as the analyst seed: nothing is created unless a password is
    configured, so the platform never ships a default credential.
    """
    if not settings.admin_seed_password:
        return None

    account = db.scalar(select(User).where(User.username == settings.admin_seed_username))
    if account is None:
        account = User(
            username=settings.admin_seed_username,
            display_name=settings.admin_seed_display_name,
            role=settings.admin_role,
            # Administration is not intelligence: no evidence clearance is implied.
            clearance=0,
            jurisdiction=None,
            is_active=True,
            password_hash=hash_password(settings.admin_seed_password),
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        logger.info("Seeded administrator account '%s'.", settings.admin_seed_username)
        return account

    changed = False
    if account.role != settings.admin_role:
        account.role = settings.admin_role
        changed = True
    if not account.password_hash or needs_rehash(account.password_hash):
        account.password_hash = hash_password(settings.admin_seed_password)
        changed = True
    if not account.is_active:
        account.is_active = True
        changed = True
    if changed:
        db.commit()
    return account
