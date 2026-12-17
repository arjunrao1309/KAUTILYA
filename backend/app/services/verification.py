"""Mock identity and background verification logic (development provider)."""
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Citizen, CitizenVerification
from app.security.audit import record_event

PROVIDER = "mock_v1"
MAX_OTP_ATTEMPTS = 5

# Deterministic synthetic test outcomes keyed by the last 4 digits for local testing.
_REVIEW_LAST4 = {"9901", "9902"}
_FAIL_LAST4 = {"9990", "9999"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _derive_mock_otp(citizen_id: uuid.UUID, id_last4: str) -> str:
    digest = hashlib.sha256(f"{citizen_id}:{id_last4}:kautilya-mock-otp".encode("utf-8")).hexdigest()
    num = int(digest[:8], 16) % 900000 + 100000
    return str(num)


def _get_latest_check(db: Session, citizen_id: uuid.UUID, check_type: str) -> CitizenVerification | None:
    return db.scalar(
        select(CitizenVerification)
        .where(
            CitizenVerification.citizen_id == citizen_id,
            CitizenVerification.check_type == check_type,
        )
        .order_by(CitizenVerification.created_at.desc())
        .limit(1)
    )


def source_vetting(db: Session, citizen: Citizen) -> str:
    """How far the reporter has been vetted: ``vetted``, ``identified``, ``unverified`` or ``flagged``.

    Like a public tip line, intake never refuses a report because vetting is
    incomplete; the vetting level instead feeds the Admiralty source grade.
    """
    identity = _get_latest_check(db, citizen.id, "identity")
    background = _get_latest_check(db, citizen.id, "background")
    if background is not None and background.status in ("failed", "review"):
        return "flagged"
    if identity is None or identity.status != "passed":
        return "unverified"
    if background is not None and background.status == "passed":
        return "vetted"
    return "identified"


def get_verification_summary(db: Session, citizen: Citizen) -> dict:
    identity = _get_latest_check(db, citizen.id, "identity")
    background = _get_latest_check(db, citizen.id, "background")
    can_submit = citizen.status != "suspended" and citizen.deletion_requested_at is None
    return {
        "citizen_id": citizen.id,
        "citizen_status": citizen.status,
        "identity": identity,
        "background": background,
        "can_submit_reports": can_submit,
    }


def start_identity_check(db: Session, citizen: Citizen, raw_id_digits: str) -> tuple[CitizenVerification, str]:
    now = _now()
    last4 = raw_id_digits[-4:]
    mock_otp = _derive_mock_otp(citizen.id, last4)
    otp_hash = hashlib.sha256(mock_otp.encode("utf-8")).hexdigest()

    record = CitizenVerification(
        id=uuid.uuid4(),
        citizen_id=citizen.id,
        check_type="identity",
        provider=PROVIDER,
        status="pending",
        id_last4=last4,
        provider_ref=f"IDM-{uuid.uuid4().hex[:10].upper()}",
        attempts=0,
        expires_at=now + timedelta(minutes=10),
        completed_at=None,
        details={
            "mode": "mock",
            "otp_hash": otp_hash,
            "id_fingerprint": hashlib.sha256(raw_id_digits.encode("utf-8")).hexdigest()[:16],
        },
    )
    db.add(record)
    db.flush()

    record_event(
        db,
        action="citizen.identity_started",
        target_type="citizen_verification",
        target_id=str(record.id),
        details={"citizen_id": str(citizen.id), "id_last4": last4, "provider": PROVIDER},
    )
    db.commit()
    db.refresh(record)
    return record, mock_otp


def confirm_identity_check(db: Session, citizen: Citizen, otp: str) -> tuple[bool, CitizenVerification, str]:
    now = _now()
    record = _get_latest_check(db, citizen.id, "identity")
    if record is None:
        raise LookupError("No identity verification check has been started.")

    if record.status == "passed":
        return True, record, "Identity already verified."

    if record.status == "failed" or (record.attempts or 0) >= MAX_OTP_ATTEMPTS:
        record.status = "failed"
        record.completed_at = record.completed_at or now
        record_event(
            db,
            action="citizen.identity_failed",
            target_type="citizen_verification",
            target_id=str(record.id),
            details={"citizen_id": str(citizen.id), "reason": "max_attempts", "id_last4": record.id_last4},
        )
        db.commit()
        db.refresh(record)
        return False, record, "Maximum verification attempts reached. Start a new check."

    if record.expires_at is not None and record.expires_at <= now:
        record.status = "failed"
        record.completed_at = now
        record_event(
            db,
            action="citizen.identity_failed",
            target_type="citizen_verification",
            target_id=str(record.id),
            details={"citizen_id": str(citizen.id), "reason": "expired", "id_last4": record.id_last4},
        )
        db.commit()
        db.refresh(record)
        return False, record, "Verification code expired. Start a new check."

    expected_hash = (record.details or {}).get("otp_hash", "")
    provided_hash = hashlib.sha256(otp.encode("utf-8")).hexdigest()
    record.attempts = (record.attempts or 0) + 1

    if not expected_hash or provided_hash != expected_hash:
        remaining = max(0, MAX_OTP_ATTEMPTS - record.attempts)
        if remaining == 0:
            record.status = "failed"
            record.completed_at = now
        record_event(
            db,
            action="citizen.identity_failed",
            target_type="citizen_verification",
            target_id=str(record.id),
            details={
                "citizen_id": str(citizen.id),
                "reason": "invalid_otp",
                "attempts": record.attempts,
                "id_last4": record.id_last4,
            },
        )
        db.commit()
        db.refresh(record)
        if record.status == "failed":
            return False, record, "Incorrect code. Maximum attempts reached; start a new check."
        return False, record, f"Incorrect verification code ({remaining} attempt(s) remaining)."

    clean_details = {k: v for k, v in (record.details or {}).items() if k != "otp_hash"}
    clean_details["verified_via"] = "mock_otp"
    record.details = clean_details
    record.status = "passed"
    record.completed_at = now

    record_event(
        db,
        action="citizen.identity_verified",
        target_type="citizen_verification",
        target_id=str(record.id),
        details={"citizen_id": str(citizen.id), "id_last4": record.id_last4, "provider": record.provider},
    )
    db.commit()
    db.refresh(record)
    return True, record, "Identity verified."


def run_background_check(db: Session, citizen: Citizen) -> CitizenVerification:
    now = _now()
    identity = _get_latest_check(db, citizen.id, "identity")
    if identity is None or identity.status != "passed":
        raise PermissionError("Identity verification must pass before running background check.")

    last4 = identity.id_last4 or ""
    if last4 in _FAIL_LAST4:
        outcome = "failed"
        risk_band = "high"
    elif last4 in _REVIEW_LAST4:
        outcome = "review"
        risk_band = "elevated"
    else:
        outcome = "passed"
        risk_band = "clear"

    bg = CitizenVerification(
        id=uuid.uuid4(),
        citizen_id=citizen.id,
        check_type="background",
        provider=PROVIDER,
        status=outcome,
        id_last4=last4 or None,
        provider_ref=f"BGC-{uuid.uuid4().hex[:10].upper()}",
        attempts=1,
        expires_at=None,
        completed_at=now,
        details={
            "mode": "mock",
            "risk_band": risk_band,
            "checked_at": now.isoformat(),
        },
    )
    db.add(bg)
    db.flush()

    record_event(
        db,
        action="citizen.background_completed",
        target_type="citizen_verification",
        target_id=str(bg.id),
        details={"citizen_id": str(citizen.id), "status": outcome, "risk_band": risk_band, "id_last4": last4},
    )

    if outcome == "passed" and citizen.status == "pending_verification":
        citizen.status = "active"
        record_event(
            db,
            action="citizen.activated",
            target_type="citizen",
            target_id=str(citizen.id),
            details={"citizen_id": str(citizen.id), "verification_id": str(bg.id)},
        )

    db.commit()
    db.refresh(bg)
    db.refresh(citizen)
    return bg
