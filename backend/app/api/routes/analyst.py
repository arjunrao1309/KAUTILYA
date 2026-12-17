"""Analyst workstation: sign-in and the situation overview."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis.gazetteer import CATEGORY_LABELS
from app.api.deps import client_ip, current_admin, current_analyst, current_analyst_session, get_db
from app.core.config import settings
from app.db.models import (
    AnalysisResult,
    AnalystSession,
    Dossier,
    EvidenceItem,
    Submission,
    SubmissionLink,
    User,
)
from app.llm import llm
from app.schemas.analyst import (
    AnalystLoginRequest,
    AnalystOut,
    AnalystResetRequest,
    AnalystSessionListOut,
    AnalystSessionOut,
    MfaConfirmRequest,
    MfaSetupOut,
    MfaStatusOut,
    OverviewCounts,
    OverviewOut,
    PasswordChangeRequest,
)
from app.schemas.auth import PasswordResetConfirm, ResetIssued
from app.security import totp
from app.security import tokens as reset_tokens
from app.security.analyst_sessions import (
    create_analyst_session,
    revoke_all_analyst_sessions,
    revoke_analyst_session,
    rotate_on_password_change,
)
from app.security.audit import record_event
from app.security.passwords import (
    DUMMY_HASH,
    hash_password,
    needs_rehash,
    password_problems,
    verify_password,
)
from app.services import capabilities, rag, vector_index
from app.analysis import embeddings

router = APIRouter(prefix="/analyst", tags=["analyst"])

BAD_LOGIN = "Incorrect username or password."
MFA_REQUIRED = "Enter the code from your authenticator app."


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.analyst_cookie_name,
        value=token,
        max_age=settings.analyst_session_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def _mfa_step_ok(account: User, code: str | None) -> tuple[bool, int]:
    """Validate a TOTP code, rejecting a replay of a previously accepted step.

    Returns ``(accepted, matched_step)``. The matched step — not the wall-clock
    step — is what gets recorded, so a genuinely new code for the next window is
    accepted while the same code cannot be reused.
    """
    now_step = int(time.time() // totp.DEFAULT_STEP)
    if not account.mfa_secret or not code:
        return False, now_step
    matched = totp.matched_step(account.mfa_secret, code)
    if matched is None:
        return False, now_step
    if account.mfa_last_step is not None and matched <= account.mfa_last_step:
        return False, now_step  # a code that was already accepted cannot be reused
    return True, matched


@router.post("/login", response_model=AnalystOut)
def login(body: AnalystLoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    account = db.scalar(select(User).where(User.username == body.username))

    if account is not None and account.locked_until is not None and account.locked_until > now:
        record_event(db, action="analyst.login_blocked", actor_service="analyst-workstation",
                     actor_id=account.id, target_type="user", target_id=str(account.id),
                     details={"reason": "locked"})
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="Too many failed attempts. Please try again later.")

    stored = account.password_hash if account is not None and account.password_hash else DUMMY_HASH
    password_ok = verify_password(stored, body.password)

    if account is None or account.password_hash is None or not password_ok:
        if account is not None:
            account.failed_logins = (account.failed_logins or 0) + 1
            if account.failed_logins >= settings.login_max_failures:
                account.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
                account.failed_logins = 0
                record_event(db, action="analyst.locked", actor_service="analyst-workstation",
                             actor_id=account.id, target_type="user", target_id=str(account.id),
                             details={"minutes": settings.login_lock_minutes})
            else:
                record_event(db, action="analyst.login_failed", actor_service="analyst-workstation",
                             actor_id=account.id, target_type="user", target_id=str(account.id),
                             details={"username": body.username, "failed_logins": account.failed_logins})
        else:
            record_event(db, action="analyst.login_failed", actor_service="analyst-workstation",
                         target_type="user", target_id=None, details={"username": body.username})
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail=BAD_LOGIN)

    if not account.is_active:
        record_event(db, action="analyst.login_blocked", actor_service="analyst-workstation",
                     actor_id=account.id, target_type="user", target_id=str(account.id),
                     details={"reason": "inactive"})
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="This account is not active.")

    # Second factor, when the officer has enrolled.
    if account.mfa_enabled and account.mfa_secret:
        ok, step = _mfa_step_ok(account, body.code)
        if not ok:
            record_event(db, action="analyst.mfa_failed", actor_service="analyst-workstation",
                         actor_id=account.id, target_type="user", target_id=str(account.id),
                         details={"code_supplied": bool(body.code)})
            db.commit()
            raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                detail=MFA_REQUIRED if not body.code else "Incorrect or already-used code.")
        account.mfa_last_step = step

    if needs_rehash(account.password_hash):
        account.password_hash = hash_password(body.password)
    account.failed_logins = 0
    account.locked_until = None
    account.last_login_at = now
    token = create_analyst_session(
        db, account, ip=client_ip(request), user_agent=request.headers.get("user-agent")
    )
    record_event(db, action="analyst.login", actor_service="analyst-workstation",
                 actor_id=account.id, target_type="user", target_id=str(account.id),
                 details={"mfa": bool(account.mfa_enabled)})
    db.commit()
    db.refresh(account)
    _set_cookie(response, token)
    return account


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get(settings.analyst_cookie_name)
    if token:
        analyst_id = revoke_analyst_session(db, token)
        if analyst_id is not None:
            record_event(db, action="analyst.logout", actor_service="analyst-workstation",
                         actor_id=analyst_id, target_type="user", target_id=str(analyst_id))
        db.commit()
    reply = Response(status_code=204)
    reply.delete_cookie(settings.analyst_cookie_name, path="/")
    return reply


@router.get("/me", response_model=AnalystOut)
def me(analyst: User = Depends(current_analyst)):
    return analyst


def _count(db: Session, model, *where) -> int:
    return int(db.scalar(select(func.count()).select_from(model).where(*where)) or 0)


@router.get("/ai/health")
def ai_health(analyst: User = Depends(current_analyst)) -> dict:
    """Live health check of every configured AI provider.

    Probes each provider for reachability and reports whether the configured
    model is actually available — a missing model is surfaced here rather than
    as a failed call later.
    """
    return llm.health(probe=True)


@router.get("/ai/index-status")
def ai_index_status(analyst: User = Depends(current_analyst), db: Session = Depends(get_db)) -> dict:
    """Report which embedding model the retrieve index was built with.

    A non-zero ``stale_model_chunks`` means some chunks were embedded with a
    different model than the one currently active; they are excluded from vector
    comparison until re-indexed.
    """
    return rag.index_status(db)


@router.post("/ai/reindex")
def ai_reindex(analyst: User = Depends(current_admin), db: Session = Depends(get_db)) -> dict:
    """Re-embed every chunk that was built with a superseded embedding model."""
    result = rag.reindex_stale(db)
    record_event(
        db, action="analyst.reindex", actor_service="analyst-workstation", actor_id=analyst.id,
        target_type="index", target_id="evidence_chunks", details=result,
    )
    db.commit()
    return result


@router.get("/overview", response_model=OverviewOut)
def overview(analyst: User = Depends(current_analyst), db: Session = Depends(get_db)):
    counts = OverviewCounts(
        submissions=_count(db, Submission),
        processed=_count(db, Submission, Submission.status == "processed"),
        dossiers=_count(db, Dossier),
        evidence=_count(db, EvidenceItem),
        open_links=_count(
            db, SubmissionLink, SubmissionLink.status.in_(("candidate", "machine_matched"))
        ),
        flood_alerts=_count(db, AnalysisResult, AnalysisResult.analysis_type == "flood_detection"),
        osint_items=_count(db, Submission, Submission.channel == "open_source"),
    )

    recent_dossiers = [
        {
            "id": str(dossier.id),
            "title": dossier.title,
            "status": dossier.status,
            "version": dossier.version,
            "updated_at": dossier.updated_at.isoformat() if dossier.updated_at else None,
        }
        for dossier in db.scalars(
            select(Dossier).order_by(Dossier.updated_at.desc()).limit(5)
        ).all()
    ]
    recent_submissions = [
        {
            "id": str(row.id),
            "reference_code": row.reference_code,
            "title": row.title,
            "category": row.category,
            "category_label": CATEGORY_LABELS.get(row.category or "", row.category),
            "status": row.status,
            "channel": row.channel,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in db.scalars(
            select(Submission).order_by(Submission.created_at.desc()).limit(8)
        ).all()
    ]

    return OverviewOut(
        counts=counts,
        recent_dossiers=recent_dossiers,
        recent_submissions=recent_submissions,
        llm_provider=llm.provider,
        llm_enabled=llm.available,
        llm_model=llm.text_model,
        embedding=embeddings.describe(),
        vector_store=vector_index.describe(),
        capabilities=capabilities.report(),
        providers=llm.status().get("providers"),
    )


# ---- multi-factor authentication (§22) -------------------------------------
@router.get("/mfa", response_model=MfaStatusOut)
def mfa_status(analyst: User = Depends(current_analyst)):
    return MfaStatusOut(enabled=bool(analyst.mfa_enabled), enrolled=bool(analyst.mfa_secret))


@router.post("/mfa/setup", response_model=MfaSetupOut)
def mfa_setup(analyst: User = Depends(current_analyst), db: Session = Depends(get_db)):
    """Begin TOTP enrolment: mint a secret and return its otpauth:// URI.

    The secret is stored but multi-factor stays off until a code from the
    authenticator app is confirmed, so a half-finished enrolment cannot lock an
    officer out.
    """
    if analyst.mfa_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            detail="Multi-factor is already enabled. Disable it first to re-enrol.")
    secret = totp.generate_secret()
    analyst.mfa_secret = secret
    analyst.mfa_last_step = None
    uri = totp.provisioning_uri(secret, account=analyst.username, issuer=settings.mfa_issuer)
    record_event(db, action="analyst.mfa_setup", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="user", target_id=str(analyst.id))
    db.commit()
    return MfaSetupOut(
        secret=secret,
        otpauth_uri=uri,
        enabled=False,
        detail="Add this secret to your authenticator app, then confirm with a code.",
    )


@router.post("/mfa/confirm", response_model=MfaStatusOut)
def mfa_confirm(
    body: MfaConfirmRequest,
    analyst: User = Depends(current_analyst),
    db: Session = Depends(get_db),
):
    if not analyst.mfa_secret:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Start enrolment before confirming.")
    ok, step = _mfa_step_ok(analyst, body.code)
    if not ok:
        record_event(db, action="analyst.mfa_confirm_failed", actor_service="analyst-workstation",
                     actor_id=analyst.id, target_type="user", target_id=str(analyst.id))
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="That code was not accepted. Try again.")
    analyst.mfa_enabled = True
    analyst.mfa_last_step = step
    record_event(db, action="analyst.mfa_enabled", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="user", target_id=str(analyst.id))
    db.commit()
    return MfaStatusOut(enabled=True, enrolled=True)


@router.post("/mfa/disable", response_model=MfaStatusOut)
def mfa_disable(
    body: MfaConfirmRequest,
    analyst: User = Depends(current_analyst),
    db: Session = Depends(get_db),
):
    # Disabling the second factor is itself a sensitive act: it requires a
    # currently valid code when multi-factor is on. Replay bookkeeping is not
    # applied here — this is an already-authenticated session action.
    if analyst.mfa_enabled and not totp.verify(analyst.mfa_secret or "", body.code):
        record_event(db, action="analyst.mfa_disable_failed", actor_service="analyst-workstation",
                     actor_id=analyst.id, target_type="user", target_id=str(analyst.id))
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="A valid code is required to disable multi-factor.")
    analyst.mfa_enabled = False
    analyst.mfa_secret = None
    analyst.mfa_last_step = None
    record_event(db, action="analyst.mfa_disabled", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="user", target_id=str(analyst.id))
    db.commit()
    return MfaStatusOut(enabled=False, enrolled=False)


# ---- password change and reset (§22) ---------------------------------------
@router.post("/password/change", response_model=ResetIssued)
def change_password(
    body: PasswordChangeRequest,
    request: Request,
    analyst: User = Depends(current_analyst),
    db: Session = Depends(get_db),
):
    stored = analyst.password_hash or DUMMY_HASH
    if not verify_password(stored, body.current_password):
        record_event(db, action="analyst.password_change_failed", actor_service="analyst-workstation",
                     actor_id=analyst.id, target_type="user", target_id=str(analyst.id))
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Your current password is incorrect.")
    problems = password_problems(body.new_password, analyst.username)
    if problems:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=[{"loc": ["body", "new_password"], "msg": p,
                                     "type": "value_error.policy"} for p in problems])
    analyst.password_hash = hash_password(body.new_password)
    token = request.cookies.get(settings.analyst_cookie_name)
    revoked = rotate_on_password_change(db, analyst.id, token) if token else 0
    record_event(db, action="analyst.password_change", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="user", target_id=str(analyst.id),
                 details={"other_sessions_revoked": revoked})
    db.commit()
    return ResetIssued(detail="Your password has been changed. Other sessions have been signed out.")


@router.post("/password/forgot", response_model=ResetIssued, status_code=status.HTTP_202_ACCEPTED)
def forgot_password(body: AnalystResetRequest, request: Request, db: Session = Depends(get_db)):
    """Start an officer password reset. The response is identical whether or not
    the username exists, so the endpoint cannot be used to enumerate accounts."""
    account = db.scalar(select(User).where(User.username == body.username))
    issued: str | None = None
    if account is not None and account.password_hash is not None:
        issued = reset_tokens.issue(
            db, subject_type=reset_tokens.SUBJECT_USER, subject_id=account.id, ip=client_ip(request)
        )
        record_event(db, action="analyst.password_reset_requested", actor_service="analyst-workstation",
                     target_type="user", target_id=str(account.id))
    else:
        record_event(db, action="analyst.password_reset_requested", actor_service="analyst-workstation",
                     target_type="user", target_id=None, details={"known_account": False})
    db.commit()
    return ResetIssued(
        detail="If that account exists, a reset instruction has been issued.",
        token=issued if settings.password_reset_return_token else None,
    )


@router.post("/password/reset", response_model=ResetIssued)
def reset_password(body: PasswordResetConfirm, db: Session = Depends(get_db)):
    consumed = reset_tokens.consume(db, body.token)
    if consumed is None or consumed[0] != reset_tokens.SUBJECT_USER:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="This reset link is invalid or has expired.")
    _, account_id = consumed
    account = db.get(User, account_id)
    if account is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="This reset link is invalid or has expired.")
    problems = password_problems(body.password, account.username)
    if problems:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=[{"loc": ["body", "password"], "msg": p,
                                     "type": "value_error.policy"} for p in problems])
    account.password_hash = hash_password(body.password)
    account.failed_logins = 0
    account.locked_until = None
    revoked = revoke_all_analyst_sessions(db, account.id)  # a reset signs the officer out everywhere
    record_event(db, action="analyst.password_reset", actor_service="analyst-workstation",
                 target_type="user", target_id=str(account.id), details={"sessions_revoked": revoked})
    db.commit()
    return ResetIssued(detail="Your password has been reset. Please sign in again.")


# ---- session listing and revocation (§22) ----------------------------------
def _parse_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Session not found.")


def _analyst_session_out(row: AnalystSession, current_id: uuid.UUID) -> AnalystSessionOut:
    return AnalystSessionOut(
        id=row.id,
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        revoked=row.revoked_at is not None,
        current=row.id == current_id,
        ip=row.ip,
        user_agent=row.user_agent,
    )


@router.get("/sessions", response_model=AnalystSessionListOut)
def list_sessions(
    resolved: tuple[AnalystSession, User] = Depends(current_analyst_session),
    db: Session = Depends(get_db),
):
    current_row, analyst = resolved
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(AnalystSession)
        .where(
            AnalystSession.analyst_id == analyst.id,
            AnalystSession.revoked_at.is_(None),
            AnalystSession.expires_at > now,
        )
        .order_by(AnalystSession.last_seen_at.desc())
    ).all()
    return AnalystSessionListOut(items=[_analyst_session_out(row, current_row.id) for row in rows])


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_one_session(
    session_id: str,
    resolved: tuple[AnalystSession, User] = Depends(current_analyst_session),
    db: Session = Depends(get_db),
):
    current_row, analyst = resolved
    target = db.get(AnalystSession, _parse_uuid(session_id))
    if target is None or target.analyst_id != analyst.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Session not found.")
    if target.revoked_at is None:
        target.revoked_at = datetime.now(timezone.utc)
        record_event(db, action="analyst.session_revoked", actor_service="analyst-workstation",
                     actor_id=analyst.id, target_type="analyst_session", target_id=str(target.id))
        db.commit()
    reply = Response(status_code=204)
    if target.id == current_row.id:
        reply.delete_cookie(settings.analyst_cookie_name, path="/")
    return reply


@router.post("/sessions/revoke-all", status_code=204)
def revoke_other_sessions(
    resolved: tuple[AnalystSession, User] = Depends(current_analyst_session),
    db: Session = Depends(get_db),
):
    current_row, analyst = resolved
    revoked = revoke_all_analyst_sessions(db, analyst.id, keep_id=current_row.id)
    record_event(db, action="analyst.sessions_revoked", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="user", target_id=str(analyst.id),
                 details={"revoked": revoked})
    db.commit()
    return Response(status_code=204)
