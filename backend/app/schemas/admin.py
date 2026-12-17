"""Request and response shapes for the administrator console API.

The administrator manages accounts, runtime configuration and audit access.
There is deliberately no shape here that exposes evidence or dossier content:
administering the application never implies intelligence access.
"""
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    display_name: str
    role: str
    jurisdiction: str | None
    clearance: int
    is_active: bool
    created_at: datetime
    # authentication posture (§22)
    mfa_enabled: bool = False
    last_login_at: datetime | None = None
    failed_logins: int = 0
    locked_until: datetime | None = None


class AccountListOut(BaseModel):
    items: list[AccountOut]
    total: int


class AccountCreateRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8, max_length=256)
    role: str = Field(min_length=2, max_length=32)
    clearance: int = Field(default=0, ge=0, le=5)
    jurisdiction: str | None = Field(default=None, max_length=64)


class AccountUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: str | None = Field(default=None, min_length=2, max_length=32)
    clearance: int | None = Field(default=None, ge=0, le=5)
    jurisdiction: str | None = Field(default=None, max_length=64)
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=256)


class AuditEventOut(BaseModel):
    seq: int
    occurred_at: datetime
    actor_id: uuid.UUID | None
    actor_service: str | None
    action: str
    target_type: str | None
    target_id: str | None
    purpose: str | None
    details: dict


class AuditListOut(BaseModel):
    items: list[AuditEventOut]
    total: int
    limit: int
    offset: int
    # Audit access itself is audited; this echoes the fact back to the caller.
    access_recorded: bool = True


class AuditVerifyOut(BaseModel):
    intact: bool
    events_checked: int
    first_bad_seq: int | None
    verified_at: datetime


class SystemConfigOut(BaseModel):
    """A non-secret snapshot of runtime configuration for the console."""

    llm_provider: str
    llm_enabled: bool
    embedding_dim: int
    link_candidate_threshold: float
    link_machine_threshold: float
    correlation_time_window_hours: int
    flood_window_minutes: int
    flood_burst_count: int
    osint_enabled: bool
    evidence_max_bytes: int
    evidence_max_files: int
    analyst_session_hours: int
    cookie_secure: bool
    admin_role: str
    mfa_issuer: str = "KAUTILYA"
    default_retention_days: int = 365


# ---- session and account administration (§22) ------------------------------
class RevokeSessionsOut(BaseModel):
    detail: str
    revoked: int = 0


# ---- data governance (§24) -------------------------------------------------
class LegalHoldRequest(BaseModel):
    hold: bool
    rationale: str = Field(min_length=3, max_length=2000)


class RetentionUpdateRequest(BaseModel):
    retention_class: str | None = Field(default=None, max_length=32)
    retention_until: datetime | None = None
    rationale: str = Field(min_length=3, max_length=2000)


class GovernanceSubmissionOut(BaseModel):
    id: uuid.UUID
    reference_code: str | None
    title: str | None
    status: str
    legal_hold: bool
    retention_class: str
    retention_until: datetime | None
    citizen_id: uuid.UUID | None


class GovernanceListOut(BaseModel):
    items: list[GovernanceSubmissionOut]
    total: int
    holds: int
    overdue: int


class AccessReviewItemOut(BaseModel):
    actor_id: uuid.UUID | None
    username: str | None
    action: str
    target_type: str | None
    target_id: str | None
    events: int
    last_at: datetime | None
    days: int


class AccessReviewOut(BaseModel):
    generated_at: datetime
    window_days: int
    items: list[AccessReviewItemOut]
    total: int


class CitizenDeletionOut(BaseModel):
    """The outcome of an administrator actioning (or refusing) a citizen request."""

    detail: str
    citizen_id: uuid.UUID
    anonymized: bool
    held_submissions: list[str] = Field(default_factory=list)


class PendingDeletionOut(BaseModel):
    """A portal account awaiting action on its self-service deletion request."""

    citizen_id: uuid.UUID
    email: str
    requested_at: datetime | None = None
    submissions: int
    held_submissions: list[str] = Field(default_factory=list)


class PendingDeletionListOut(BaseModel):
    items: list[PendingDeletionOut]
    total: int
