"""Shared FastAPI dependencies for the portal and analyst APIs."""
from collections.abc import Iterator

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import AnalystSession, Citizen, CitizenSession, User
from app.db.session import SessionLocal
from app.security.analyst_sessions import resolve_analyst_session
from app.security.sessions import resolve_session

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def get_db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


def enforce_origin(request: Request) -> None:
    """Refuse browser requests that change data when they come from an origin we do not serve."""
    if request.method in UNSAFE_METHODS:
        origin = request.headers.get("origin")
        if origin is not None and origin not in settings.api_allowed_origins:
            raise HTTPException(status_code=403, detail="Request origin not allowed.")


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def current_session(request: Request, db: Session = Depends(get_db)) -> tuple[CitizenSession, Citizen]:
    token = request.cookies.get(settings.session_cookie_name)
    resolved = resolve_session(db, token) if token else None
    if resolved is None:
        raise HTTPException(status_code=401, detail="Not signed in.")
    return resolved


def current_citizen(resolved: tuple[CitizenSession, Citizen] = Depends(current_session)) -> Citizen:
    return resolved[1]


def current_analyst_session(
    request: Request, db: Session = Depends(get_db)
) -> tuple[AnalystSession, User]:
    token = request.cookies.get(settings.analyst_cookie_name)
    resolved = resolve_analyst_session(db, token) if token else None
    if resolved is None:
        raise HTTPException(status_code=401, detail="Analyst sign-in required.")
    return resolved


def current_analyst(
    resolved: tuple[AnalystSession, User] = Depends(current_analyst_session),
) -> User:
    return resolved[1]


def current_admin(
    resolved: tuple[AnalystSession, User] = Depends(current_analyst_session),
) -> User:
    """An officer whose role is the administrator role.

    Administrators manage configuration, accounts and audit access. This
    dependency deliberately lives on top of the officer session but grants no
    implicit evidence access: the dossier and evidence routes continue to
    require the analyst dependency and its clearance checks.
    """
    _, account = resolved
    if account.role != settings.admin_role:
        raise HTTPException(status_code=403, detail="Administrator privileges required.")
    return account


def current_field_analyst(
    account: User = Depends(current_analyst),
) -> User:
    """An intelligence officer, as opposed to an application administrator.

    The report is explicit that an administrator "should not automatically have
    unrestricted access to all evidence simply because they administer the
    application". Every route that reaches evidence or dossier content depends
    on this, so an administrator account cannot read it by default.
    """
    if account.role == settings.admin_role:
        raise HTTPException(
            status_code=403,
            detail="Administrator accounts have no intelligence access; sign in as an analyst.",
        )
    return account
