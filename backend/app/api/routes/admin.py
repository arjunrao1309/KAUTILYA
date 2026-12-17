"""Administrator console: accounts, runtime configuration and audit access.

Scope note (report §"three roles"): the administrator manages system
configuration, accounts and audit access. The administrator does *not*
automatically receive unrestricted access to evidence simply because they
administer the application — no route in this module returns field evidence, and
the intelligence routes reject administrator accounts (see
``app.api.deps.current_field_analyst``).
"""
from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_admin, get_db
from app.core.config import settings
from app.db.models import AuditEvent, Citizen, EvidenceItem, Submission, User
from app.llm import llm
from app.schemas.admin import (
    AccessReviewItemOut,
    AccessReviewOut,
    AccountCreateRequest,
    AccountListOut,
    AccountOut,
    AccountUpdateRequest,
    AuditEventOut,
    AuditListOut,
    AuditVerifyOut,
    CitizenDeletionOut,
    GovernanceListOut,
    GovernanceSubmissionOut,
    LegalHoldRequest,
    PendingDeletionListOut,
    PendingDeletionOut,
    RetentionUpdateRequest,
    RevokeSessionsOut,
    SystemConfigOut,
)
from app.security.analyst_sessions import revoke_all_analyst_sessions
from app.security.audit import record_event, verify_chain
from app.security.passwords import hash_password
from app.security.sessions import revoke_all_sessions

router = APIRouter(prefix="/admin", tags=["admin"])


# ---- identity --------------------------------------------------------------
@router.get("/me", response_model=AccountOut)
def me(admin: User = Depends(current_admin)):
    return admin


# ---- accounts --------------------------------------------------------------
def _account_out(account: User) -> AccountOut:
    return AccountOut.model_validate(account)


@router.get("/accounts", response_model=AccountListOut)
def list_accounts(admin: User = Depends(current_admin), db: Session = Depends(get_db)):
    accounts = db.scalars(select(User).order_by(User.created_at)).all()
    return AccountListOut(items=[_account_out(a) for a in accounts], total=len(accounts))


@router.post("/accounts", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
def create_account(
    body: AccountCreateRequest,
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
):
    existing = db.scalar(select(User).where(User.username == body.username))
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="That username is already taken.")

    account = User(
        id=uuid.uuid4(),
        username=body.username,
        display_name=body.display_name,
        role=body.role,
        clearance=body.clearance,
        jurisdiction=body.jurisdiction or None,
        is_active=True,
        password_hash=hash_password(body.password),
    )
    db.add(account)
    db.flush()
    record_event(
        db,
        action="admin.account_created",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="user",
        target_id=str(account.id),
        details={"username": account.username, "role": account.role, "clearance": account.clearance},
    )
    db.commit()
    db.refresh(account)
    return _account_out(account)


@router.patch("/accounts/{account_id}", response_model=AccountOut)
def update_account(
    account_id: uuid.UUID,
    body: AccountUpdateRequest,
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
):
    account = db.get(User, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Account not found.")

    changes: dict[str, object] = {}
    if body.display_name is not None:
        account.display_name = body.display_name
        changes["display_name"] = body.display_name
    if body.role is not None:
        account.role = body.role
        changes["role"] = body.role
    if body.clearance is not None:
        account.clearance = body.clearance
        changes["clearance"] = body.clearance
    if body.jurisdiction is not None:
        account.jurisdiction = body.jurisdiction or None
        changes["jurisdiction"] = account.jurisdiction
    if body.is_active is not None:
        if account.id == admin.id and body.is_active is False:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="You cannot deactivate your own account.")
        account.is_active = body.is_active
        changes["is_active"] = body.is_active
    if body.password is not None:
        account.password_hash = hash_password(body.password)
        changes["password_reset"] = True

    if not changes:
        return _account_out(account)

    # Revoke nothing implicitly: deactivation is enforced at session resolution.
    record_event(
        db,
        action="admin.account_updated",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="user",
        target_id=str(account.id),
        details=changes,
    )
    db.commit()
    db.refresh(account)
    return _account_out(account)


# ---- session and lockout administration (§22) ------------------------------
@router.post("/accounts/{account_id}/revoke-sessions", response_model=RevokeSessionsOut)
def revoke_account_sessions(
    account_id: uuid.UUID,
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
):
    """Sign an officer out everywhere (e.g. a suspected compromise)."""
    account = db.get(User, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Account not found.")
    revoked = revoke_all_analyst_sessions(db, account.id)
    record_event(
        db,
        action="admin.sessions_revoked",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="user",
        target_id=str(account.id),
        details={"revoked": revoked},
    )
    db.commit()
    return RevokeSessionsOut(detail="All sessions for this account have been revoked.", revoked=revoked)


@router.post("/accounts/{account_id}/unlock", response_model=AccountOut)
def unlock_account(
    account_id: uuid.UUID,
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
):
    """Clear an account lockout ahead of the automatic expiry."""
    account = db.get(User, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Account not found.")
    account.failed_logins = 0
    account.locked_until = None
    record_event(
        db,
        action="admin.account_unlocked",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="user",
        target_id=str(account.id),
    )
    db.commit()
    db.refresh(account)
    return _account_out(account)


# ---- audit access ----------------------------------------------------------
@router.get("/audit", response_model=AuditListOut)
def list_audit(
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
    action: str | None = Query(default=None, max_length=96),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    where = [AuditEvent.action == action] if action else []
    total = int(db.scalar(select(func.count()).select_from(AuditEvent).where(*where)) or 0)
    events = db.scalars(
        select(AuditEvent).where(*where).order_by(AuditEvent.seq.desc()).limit(limit).offset(offset)
    ).all()
    items = [
        AuditEventOut(
            seq=event.seq,
            occurred_at=event.occurred_at,
            actor_id=event.actor_id,
            actor_service=event.actor_service,
            action=event.action,
            target_type=event.target_type,
            target_id=event.target_id,
            purpose=event.purpose,
            details=event.details or {},
        )
        for event in events
    ]
    # Reading the audit trail is itself an audited act.
    record_event(
        db,
        action="admin.audit_access",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="audit_log",
        details={"action_filter": action, "limit": limit, "offset": offset, "returned": len(items)},
    )
    db.commit()
    return AuditListOut(items=items, total=total, limit=limit, offset=offset)


@router.post("/audit/verify", response_model=AuditVerifyOut)
def verify_audit(admin: User = Depends(current_admin), db: Session = Depends(get_db)):
    intact, checked, first_bad = verify_chain(db)
    record_event(
        db,
        action="admin.audit_verified",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="audit_log",
        details={"intact": intact, "events_checked": checked, "first_bad_seq": first_bad},
    )
    db.commit()
    return AuditVerifyOut(
        intact=intact,
        events_checked=checked,
        first_bad_seq=first_bad,
        verified_at=datetime.now(timezone.utc),
    )


# ---- data governance (§24) -------------------------------------------------
def _governance_out(row: Submission) -> GovernanceSubmissionOut:
    return GovernanceSubmissionOut(
        id=row.id,
        reference_code=row.reference_code,
        title=row.title,
        status=row.status,
        legal_hold=bool(row.legal_hold),
        retention_class=row.retention_class,
        retention_until=row.retention_until,
        citizen_id=row.citizen_id,
    )


@router.get("/governance/submissions", response_model=GovernanceListOut)
def governance_submissions(
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
    holds_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """Retention and legal-hold posture of stored reports.

    ``overdue`` counts submissions whose retention window has elapsed but which
    are *not* under legal hold; a hold is never silently superseded by a
    retention deadline.
    """
    where = [Submission.legal_hold.is_(True)] if holds_only else []
    total = int(db.scalar(select(func.count()).select_from(Submission).where(*where)) or 0)
    rows = db.scalars(
        select(Submission).where(*where).order_by(Submission.created_at.desc()).limit(limit).offset(offset)
    ).all()
    now = datetime.now(timezone.utc)
    holds = int(db.scalar(
        select(func.count()).select_from(Submission).where(Submission.legal_hold.is_(True))
    ) or 0)
    overdue = int(db.scalar(
        select(func.count()).select_from(Submission).where(
            Submission.legal_hold.is_(False),
            Submission.retention_until.is_not(None),
            Submission.retention_until < now,
        )
    ) or 0)
    return GovernanceListOut(
        items=[_governance_out(row) for row in rows], total=total, holds=holds, overdue=overdue
    )


@router.post("/governance/submissions/{submission_id}/legal-hold", response_model=GovernanceSubmissionOut)
def set_legal_hold(
    submission_id: uuid.UUID,
    body: LegalHoldRequest,
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
):
    """Place or release a legal hold on a report and, in step, its evidence.

    While a hold is in force the report and its original evidence are exempt from
    any retention-based deletion.
    """
    submission = db.get(Submission, submission_id)
    if submission is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Submission not found.")
    submission.legal_hold = body.hold
    for item in db.scalars(select(EvidenceItem).where(EvidenceItem.submission_id == submission.id)):
        item.legal_hold = body.hold
    record_event(
        db,
        action="admin.legal_hold_set" if body.hold else "admin.legal_hold_released",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="submission",
        target_id=str(submission.id),
        details={"hold": body.hold, "rationale": body.rationale},
    )
    db.commit()
    db.refresh(submission)
    return _governance_out(submission)


@router.post("/governance/submissions/{submission_id}/retention", response_model=GovernanceSubmissionOut)
def set_retention(
    submission_id: uuid.UUID,
    body: RetentionUpdateRequest,
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
):
    submission = db.get(Submission, submission_id)
    if submission is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Submission not found.")
    if body.retention_class is not None:
        submission.retention_class = body.retention_class
    if body.retention_until is not None:
        submission.retention_until = body.retention_until
    elif body.retention_class is not None:
        # A class change without an explicit date re-derives the deadline from
        # the configured default window.
        submission.retention_until = datetime.now(timezone.utc) + timedelta(days=settings.default_retention_days)
    record_event(
        db,
        action="admin.retention_updated",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="submission",
        target_id=str(submission.id),
        details={
            "retention_class": submission.retention_class,
            "retention_until": submission.retention_until.isoformat() if submission.retention_until else None,
            "rationale": body.rationale,
        },
    )
    db.commit()
    db.refresh(submission)
    return _governance_out(submission)


@router.get("/governance/access-review", response_model=AccessReviewOut)
def access_review(
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
    window_days: int = Query(default=30, ge=1, le=365),
):
    """Who accessed or changed what, within a review window.

    Derived entirely from the append-only audit trail; reading it is itself
    recorded.
    """
    since = datetime.now(timezone.utc) - timedelta(days=window_days)
    rows = db.execute(
        select(
            AuditEvent.actor_id,
            AuditEvent.action,
            AuditEvent.target_type,
            AuditEvent.target_id,
            func.count().label("events"),
            func.max(AuditEvent.occurred_at).label("last_at"),
        )
        .where(AuditEvent.occurred_at >= since)
        .group_by(AuditEvent.actor_id, AuditEvent.action, AuditEvent.target_type, AuditEvent.target_id)
        .order_by(func.count().desc())
        .limit(500)
    ).all()
    actor_ids = {row.actor_id for row in rows if row.actor_id is not None}
    usernames: dict[uuid.UUID, str] = {}
    if actor_ids:
        usernames = {
            uid: name
            for uid, name in db.execute(
                select(User.id, User.username).where(User.id.in_(actor_ids))
            ).all()
        }
    items = [
        AccessReviewItemOut(
            actor_id=row.actor_id,
            username=usernames.get(row.actor_id) if row.actor_id else None,
            action=row.action,
            target_type=row.target_type,
            target_id=row.target_id,
            events=int(row.events),
            last_at=row.last_at,
            days=window_days,
        )
        for row in rows
    ]
    record_event(
        db,
        action="admin.access_review",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="audit_log",
        details={"window_days": window_days, "groups": len(items)},
    )
    db.commit()
    return AccessReviewOut(
        generated_at=datetime.now(timezone.utc), window_days=window_days, items=items, total=len(items)
    )


@router.get("/governance/deletion-requests", response_model=PendingDeletionListOut)
def deletion_requests(
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
):
    """Portal accounts that have asked to be deleted or anonymised."""
    citizens = db.scalars(
        select(Citizen)
        .where(Citizen.deletion_requested_at.is_not(None), Citizen.anonymized_at.is_(None))
        .order_by(Citizen.deletion_requested_at.desc())
    ).all()
    items: list[PendingDeletionOut] = []
    for citizen in citizens:
        subs = db.scalars(select(Submission).where(Submission.citizen_id == citizen.id)).all()
        held = [s.reference_code or str(s.id) for s in subs if s.legal_hold]
        items.append(
            PendingDeletionOut(
                citizen_id=citizen.id,
                email=citizen.email,
                requested_at=citizen.deletion_requested_at,
                submissions=len(subs),
                held_submissions=held,
            )
        )
    return PendingDeletionListOut(items=items, total=len(items))


@router.post("/governance/citizens/{citizen_id}/anonymize", response_model=CitizenDeletionOut)
def anonymize_citizen(
    citizen_id: uuid.UUID,
    admin: User = Depends(current_admin),
    db: Session = Depends(get_db),
):
    """Action a deletion request by anonymising the account.

    Personal identifiers on the account are replaced and its sessions revoked,
    but a report under legal hold is never erased — in that case the action is
    refused and the held reports are named. Stored evidence is retained as an
    agency record; only the account identity is anonymised.
    """
    citizen = db.get(Citizen, citizen_id)
    if citizen is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Citizen not found.")

    subs = db.scalars(select(Submission).where(Submission.citizen_id == citizen.id)).all()
    held = [s.reference_code or str(s.id) for s in subs if s.legal_hold]
    if held:
        record_event(
            db,
            action="admin.citizen_anonymize_blocked",
            actor_service="admin-console",
            actor_id=admin.id,
            target_type="citizen",
            target_id=str(citizen.id),
            details={"held_submissions": held},
        )
        db.commit()
        return CitizenDeletionOut(
            detail="Anonymisation refused: a report under legal hold cannot be erased.",
            citizen_id=citizen.id,
            anonymized=False,
            held_submissions=held,
        )

    if citizen.anonymized_at is None:
        citizen.email = f"deleted+{citizen.id}@anonymised.invalid"
        citizen.full_name = "Anonymised account"
        citizen.phone = None
        citizen.password_hash = hash_password(secrets.token_urlsafe(32))
        citizen.status = "suspended"
        citizen.anonymized_at = datetime.now(timezone.utc)
        revoke_all_sessions(db, citizen.id)
    record_event(
        db,
        action="admin.citizen_anonymized",
        actor_service="admin-console",
        actor_id=admin.id,
        target_type="citizen",
        target_id=str(citizen.id),
    )
    db.commit()
    return CitizenDeletionOut(
        detail="The account has been anonymised; retained evidence is unaffected.",
        citizen_id=citizen.id,
        anonymized=True,
        held_submissions=[],
    )


# ---- runtime configuration -------------------------------------------------
@router.get("/config", response_model=SystemConfigOut)
def system_config(admin: User = Depends(current_admin)):
    return SystemConfigOut(
        llm_provider=llm.provider,
        llm_enabled=llm.available,
        embedding_dim=settings.embedding_dim,
        link_candidate_threshold=settings.link_candidate_threshold,
        link_machine_threshold=settings.link_machine_threshold,
        correlation_time_window_hours=settings.correlation_time_window_hours,
        flood_window_minutes=settings.flood_window_minutes,
        flood_burst_count=settings.flood_burst_count,
        osint_enabled=settings.osint_enabled,
        evidence_max_bytes=settings.evidence_max_bytes,
        evidence_max_files=settings.evidence_max_files,
        analyst_session_hours=settings.analyst_session_hours,
        cookie_secure=settings.cookie_secure,
        admin_role=settings.admin_role,
        mfa_issuer=settings.mfa_issuer,
        default_retention_days=settings.default_retention_days,
    )
