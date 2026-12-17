"""Request and response shapes for the authentication API."""
import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

_PHONE = re.compile(r"^\+?[0-9]{10,15}$")


class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=160)
    phone: str | None = Field(default=None, max_length=32)
    password: str = Field(min_length=1, max_length=256)
    accept_terms: bool

    @field_validator("email")
    @classmethod
    def lower_email(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 2:
            raise ValueError("Enter your full name.")
        if not value.isprintable():
            raise ValueError("Name contains invalid characters.")
        return value

    @field_validator("phone")
    @classmethod
    def clean_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = re.sub(r"[\s\-()]", "", value)
        if cleaned == "":
            return None
        if not _PHONE.match(cleaned):
            raise ValueError("Enter a valid phone number, for example +919876543210.")
        return cleaned


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def lower_email(cls, value: str) -> str:
        return value.strip().lower()


class CitizenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    status: str
    created_at: datetime


# ---- password reset / account recovery (§22) -------------------------------
class PasswordResetRequest(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def lower_email(cls, value: str) -> str:
        return value.strip().lower()


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    password: str = Field(min_length=1, max_length=256)


class ResetIssued(BaseModel):
    detail: str
    # Only ever populated when ``password_reset_return_token`` is enabled for a
    # deployment with no mail relay. NULL otherwise.
    token: str | None = None


# ---- sessions (§22 session revocation) -------------------------------------
class SessionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    ip: str | None = None
    user_agent: str | None = None
    current: bool = False


class SessionListOut(BaseModel):
    items: list[SessionOut]


# ---- data governance (§24) -------------------------------------------------
class DataExportOut(BaseModel):
    """A machine-readable copy of everything the portal holds about the account.

    Deliberately excludes any derived intelligence (observations, embeddings,
    correlation) — those are agency analysis, not personal data.
    """

    generated_at: datetime
    account: CitizenOut
    submissions: list[dict]
    evidence: list[dict]
    audit: list[dict]


class DeletionRequestOut(BaseModel):
    detail: str
    requested_at: datetime | None = None
    blocked_by_hold: bool = False
    held_submissions: list[str] = Field(default_factory=list)
