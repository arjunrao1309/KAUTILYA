"""Request and response shapes for citizen identity and background verification."""
import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

_ID_DIGITS = re.compile(r"^[0-9]{12}$")
_OTP_DIGITS = re.compile(r"^[0-9]{6}$")


class StartIdentityRequest(BaseModel):
    id_number: str = Field(min_length=12, max_length=16)

    @field_validator("id_number")
    @classmethod
    def normalize_and_validate_id(cls, value: str) -> str:
        digits = re.sub(r"[\s\-]", "", value)
        if not _ID_DIGITS.match(digits):
            raise ValueError("Enter a valid 12-digit numeric ID.")
        if digits[0] in ("0", "1"):
            raise ValueError("Synthetic ID cannot start with 0 or 1.")
        return digits


class ConfirmIdentityRequest(BaseModel):
    otp: str = Field(min_length=6, max_length=6)

    @field_validator("otp")
    @classmethod
    def validate_otp(cls, value: str) -> str:
        cleaned = value.strip()
        if not _OTP_DIGITS.match(cleaned):
            raise ValueError("Enter the 6-digit verification code.")
        return cleaned


class VerificationRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    check_type: str
    provider: str
    status: str
    id_last4: str | None
    provider_ref: str | None
    attempts: int
    completed_at: datetime | None
    created_at: datetime


class StartIdentityResponse(BaseModel):
    verification: VerificationRecordOut
    mock_otp: str
    message: str


class VerificationStatusResponse(BaseModel):
    citizen_id: uuid.UUID
    citizen_status: str
    identity: VerificationRecordOut | None
    background: VerificationRecordOut | None
    can_submit_reports: bool
