"""Citizen registration, login, logout and session lookup."""
import hashlib
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_citizen, current_session, get_db
from app.core.config import settings
from app.db.models import AuditEvent, Citizen, CitizenSession, EvidenceItem, Submission
from app.schemas.auth import (
    CitizenOut,
    DataExportOut,
    DeletionRequestOut,
    LoginRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    RegisterRequest,
    ResetIssued,
    SessionListOut,
    SessionOut,
)
from app.security import tokens as reset_tokens
from app.security.audit import record_event
from app.security.passwords import (
    DUMMY_HASH,
    hash_password,
    needs_rehash,
    password_problems,
    verify_password,
)
from app.security.sessions import create_session, revoke_all_sessions, revoke_session

router = APIRouter(prefix="/auth", tags=["auth"])

CONSENT_VERSION = "2026-12-v1"
BAD_LOGIN = "Incorrect email or password."


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_absolute_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def _field_error(field: str, message: str, kind: str = "value_error") -> dict:
    return {"loc": ["body", field], "msg": message, "type": kind}


@router.post("/register", response_model=CitizenOut, status_code=201)
def register(body: RegisterRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    if not body.accept_terms:
        raise HTTPException(422, detail=[_field_error("accept_terms", "You must accept the terms to register.")])
    problems = password_problems(body.password, body.email)
    if problems:
        raise HTTPException(422, detail=[_field_error("password", p, "value_error.policy") for p in problems])

    now = datetime.now(timezone.utc)
    citizen = Citizen(
        email=body.email,
        phone=body.phone,
        full_name=body.full_name,
        password_hash=hash_password(body.password),
        status="pending_verification",
        consent_version=CONSENT_VERSION,
        consented_at=now,
    )
    db.add(citizen)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, detail="An account with this email already exists.")

    token = create_session(db, citizen, ip=client_ip(request), user_agent=request.headers.get("user-agent"))
    record_event(
        db,
        action="citizen.registered",
        target_type="citizen",
        target_id=str(citizen.id),
        details={"consent_version": CONSENT_VERSION},
    )
    db.commit()
    db.refresh(citizen)
    _set_cookie(response, token)
    return citizen


@router.post("/login", response_model=CitizenOut)
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    citizen = db.scalar(select(Citizen).where(Citizen.email == body.email))

    if citizen is not None and citizen.locked_until is not None and citizen.locked_until > now:
        record_event(db, action="citizen.login_blocked", target_type="citizen",
                     target_id=str(citizen.id), details={"reason": "locked"})
        db.commit()
        raise HTTPException(429, detail="Too many failed attempts. Please try again later.")

    # Always run one hash verification so unknown emails cost the same time as wrong passwords.
    stored = citizen.password_hash if citizen is not None else DUMMY_HASH
    password_ok = verify_password(stored, body.password)

    if citizen is None or not password_ok:
        if citizen is not None:
            citizen.failed_logins = (citizen.failed_logins or 0) + 1
            record_event(db, action="citizen.login_failed", target_type="citizen",
                         target_id=str(citizen.id), details={"failed_logins": citizen.failed_logins})
            if citizen.failed_logins >= settings.login_max_failures:
                citizen.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
                citizen.failed_logins = 0
                record_event(db, action="citizen.locked", target_type="citizen",
                             target_id=str(citizen.id),
                             details={"minutes": settings.login_lock_minutes})
        else:
            record_event(db, action="citizen.login_failed", target_type="citizen", target_id=None,
                         details={"known_account": False,
                                  "email_sha256": hashlib.sha256(body.email.encode("utf-8")).hexdigest()[:16]})
        db.commit()
        raise HTTPException(401, detail=BAD_LOGIN)

    if citizen.status == "suspended":
        record_event(db, action="citizen.login_blocked", target_type="citizen",
                     target_id=str(citizen.id), details={"reason": "suspended"})
        db.commit()
        raise HTTPException(403, detail="This account is suspended.")

    if needs_rehash(citizen.password_hash):
        citizen.password_hash = hash_password(body.password)
    citizen.failed_logins = 0
    citizen.locked_until = None
    citizen.last_login_at = now
    token = create_session(db, citizen, ip=client_ip(request), user_agent=request.headers.get("user-agent"))
    record_event(db, action="citizen.login", target_type="citizen", target_id=str(citizen.id))
    db.commit()
    db.refresh(citizen)
    _set_cookie(response, token)
    return citizen


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        citizen_id = revoke_session(db, token)
        if citizen_id is not None:
            record_event(db, action="citizen.logout", target_type="citizen", target_id=str(citizen_id))
        db.commit()
    reply = Response(status_code=204)
    reply.delete_cookie(settings.session_cookie_name, path="/")
    return reply


@router.get("/me", response_model=CitizenOut)
def me(citizen: Citizen = Depends(current_citizen)):
    return citizen


# ---- password reset / account recovery (§22) -------------------------------
@router.post("/password/forgot", response_model=ResetIssued, status_code=202)
def forgot_password(body: PasswordResetRequest, request: Request, db: Session = Depends(get_db)):
    """Start a reset. The response is identical whether or not the email exists."""
    citizen = db.scalar(select(Citizen).where(Citizen.email == body.email))
    issued: str | None = None
    if citizen is not None:
        issued = reset_tokens.issue(
            db, subject_type=reset_tokens.SUBJECT_CITIZEN, subject_id=citizen.id, ip=client_ip(request)
        )
        record_event(
            db, action="citizen.password_reset_requested", target_type="citizen",
            target_id=str(citizen.id),
        )
    else:
        record_event(
            db, action="citizen.password_reset_requested", target_type="citizen", target_id=None,
            details={"known_account": False},
        )
    db.commit()
    # A real deployment emails the token. Without a mail relay the operator can
    # surface it directly; this is off unless explicitly enabled.
    return ResetIssued(
        detail="If an account exists for that email, a reset link has been sent.",
        token=issued if settings.password_reset_return_token else None,
    )


@router.post("/password/reset", response_model=ResetIssued)
def reset_password(body: PasswordResetConfirm, db: Session = Depends(get_db)):
    consumed = reset_tokens.consume(db, body.token)
    if consumed is None or consumed[0] != reset_tokens.SUBJECT_CITIZEN:
        raise HTTPException(400, detail="This reset link is invalid or has expired.")
    _, citizen_id = consumed
    citizen = db.get(Citizen, citizen_id)
    if citizen is None:
        raise HTTPException(400, detail="This reset link is invalid or has expired.")
    problems = password_problems(body.password, citizen.email)
    if problems:
        raise HTTPException(422, detail=[_field_error("password", p, "value_error.policy") for p in problems])
    citizen.password_hash = hash_password(body.password)
    citizen.failed_logins = 0
    citizen.locked_until = None
    revoke_all_sessions(db, citizen.id)  # a reset signs the account out everywhere
    record_event(db, action="citizen.password_reset", target_type="citizen", target_id=str(citizen.id))
    db.commit()
    return ResetIssued(detail="Your password has been reset. Please sign in again.")


# ---- session listing and revocation (§22) ----------------------------------
def _session_out(row: CitizenSession, current_id) -> SessionOut:
    return SessionOut(
        id=row.id,
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        ip=row.ip,
        user_agent=row.user_agent,
        current=row.id == current_id,
    )


@router.get("/sessions", response_model=SessionListOut)
def list_sessions(
    resolved: tuple[CitizenSession, Citizen] = Depends(current_session),
    db: Session = Depends(get_db),
):
    current_row, citizen = resolved
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(CitizenSession)
        .where(
            CitizenSession.citizen_id == citizen.id,
            CitizenSession.revoked_at.is_(None),
            CitizenSession.expires_at > now,
        )
        .order_by(CitizenSession.last_seen_at.desc())
    ).all()
    return SessionListOut(items=[_session_out(row, current_row.id) for row in rows])


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_one_session(
    session_id: str,
    resolved: tuple[CitizenSession, Citizen] = Depends(current_session),
    db: Session = Depends(get_db),
):
    current_row, citizen = resolved
    target = db.get(CitizenSession, _parse_uuid(session_id))
    if target is None or target.citizen_id != citizen.id:
        raise HTTPException(404, detail="Session not found.")
    if target.revoked_at is None:
        target.revoked_at = datetime.now(timezone.utc)
        record_event(db, action="citizen.session_revoked", target_type="citizen_session",
                     target_id=str(target.id))
        db.commit()
    reply = Response(status_code=204)
    if target.id == current_row.id:
        reply.delete_cookie(settings.session_cookie_name, path="/")
    return reply


@router.post("/sessions/revoke-all", status_code=204)
def revoke_other_sessions(
    resolved: tuple[CitizenSession, Citizen] = Depends(current_session),
    db: Session = Depends(get_db),
):
    current_row, citizen = resolved
    now = datetime.now(timezone.utc)
    for row in db.scalars(
        select(CitizenSession).where(
            CitizenSession.citizen_id == citizen.id,
            CitizenSession.revoked_at.is_(None),
            CitizenSession.id != current_row.id,
        )
    ):
        row.revoked_at = now
    record_event(db, action="citizen.sessions_revoked", target_type="citizen", target_id=str(citizen.id))
    db.commit()
    return Response(status_code=204)


def _parse_uuid(value: str):
    import uuid as _uuid

    try:
        return _uuid.UUID(value)
    except (ValueError, TypeError):
        raise HTTPException(404, detail="Session not found.")


# ---- data governance (§24) -------------------------------------------------
@router.get("/data-export", response_model=DataExportOut)
def data_export(
    resolved: tuple[CitizenSession, Citizen] = Depends(current_session),
    db: Session = Depends(get_db),
):
    """A copy of the account holder's own data. Access to it is audited."""
    _, citizen = resolved
    submissions = db.scalars(
        select(Submission).where(Submission.citizen_id == citizen.id).order_by(Submission.created_at)
    ).all()
    submission_ids = [s.id for s in submissions]
    evidence = (
        db.scalars(select(EvidenceItem).where(EvidenceItem.submission_id.in_(submission_ids))).all()
        if submission_ids
        else []
    )
    audit = db.scalars(
        select(AuditEvent)
        .where(AuditEvent.target_type == "citizen", AuditEvent.target_id == str(citizen.id))
        .order_by(AuditEvent.seq.desc())
        .limit(200)
    ).all()
    record_event(db, action="citizen.data_export", target_type="citizen", target_id=str(citizen.id))
    db.commit()
    return DataExportOut(
        generated_at=datetime.now(timezone.utc),
        account=CitizenOut.model_validate(citizen),
        submissions=[
            {
                "id": str(s.id),
                "reference_code": s.reference_code,
                "title": s.title,
                "status": s.status,
                "submitted_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in submissions
        ],
        evidence=[
            {
                "id": str(e.id),
                "submission_id": str(e.submission_id),
                "filename": e.original_filename,
                "media_type": e.media_type,
                "size_bytes": e.size_bytes,
                "sha256": e.sha256,
                "kind": e.kind,
            }
            for e in evidence
        ],
        audit=[
            {
                "seq": a.seq,
                "occurred_at": a.occurred_at.isoformat() if a.occurred_at else None,
                "action": a.action,
                "details": a.details or {},
            }
            for a in audit
        ],
    )


@router.post("/deletion-request", response_model=DeletionRequestOut)
def deletion_request(
    resolved: tuple[CitizenSession, Citizen] = Depends(current_session),
    db: Session = Depends(get_db),
):
    """Record a self-service deletion/anonymisation request.

    The request is always recorded, but a submission under legal hold (or a
    retention rule that has not elapsed) blocks actual erasure. The caller is
    told exactly which reports are held so the outcome is never silent.
    """
    _, citizen = resolved
    held = [
        s.reference_code or str(s.id)
        for s in db.scalars(select(Submission).where(Submission.citizen_id == citizen.id)).all()
        if s.legal_hold
    ]
    citizen.deletion_requested_at = datetime.now(timezone.utc)
    record_event(
        db, action="citizen.deletion_requested", target_type="citizen", target_id=str(citizen.id),
        details={"held_submissions": held, "blocked_by_hold": bool(held)},
    )
    db.commit()
    return DeletionRequestOut(
        detail=(
            "Your deletion request has been recorded. A report under legal hold cannot be erased."
            if held
            else "Your deletion request has been recorded and will be actioned by an administrator."
        ),
        requested_at=citizen.deletion_requested_at,
        blocked_by_hold=bool(held),
        held_submissions=held,
    )
