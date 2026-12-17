"""Citizen identity and background verification endpoints."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import current_citizen, get_db
from app.db.models import Citizen
from app.schemas.verification import (
    ConfirmIdentityRequest,
    StartIdentityRequest,
    StartIdentityResponse,
    VerificationRecordOut,
    VerificationStatusResponse,
)
from app.services.verification import (
    confirm_identity_check,
    get_verification_summary,
    run_background_check,
    start_identity_check,
)

router = APIRouter(prefix="/verification", tags=["verification"])


@router.get("/status", response_model=VerificationStatusResponse)
def verification_status(
    citizen: Citizen = Depends(current_citizen),
    db: Session = Depends(get_db),
):
    return get_verification_summary(db, citizen)


@router.post("/identity/start", response_model=StartIdentityResponse, status_code=status.HTTP_201_CREATED)
def start_identity(
    body: StartIdentityRequest,
    citizen: Citizen = Depends(current_citizen),
    db: Session = Depends(get_db),
):
    if citizen.status == "suspended":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account is suspended.")

    record, mock_otp = start_identity_check(db, citizen, body.id_number)
    return StartIdentityResponse(
        verification=VerificationRecordOut.model_validate(record),
        mock_otp=mock_otp,
        message="Verification code generated for mock check. Confirm code to complete identity step.",
    )


@router.post("/identity/confirm", response_model=VerificationRecordOut)
def confirm_identity(
    body: ConfirmIdentityRequest,
    citizen: Citizen = Depends(current_citizen),
    db: Session = Depends(get_db),
):
    if citizen.status == "suspended":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account is suspended.")

    try:
        ok, record, message = confirm_identity_check(db, citizen, body.otp)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    if not ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": message, "status": record.status, "attempts": record.attempts},
        )
    return record


@router.post("/background/run", response_model=VerificationStatusResponse)
def run_background(
    citizen: Citizen = Depends(current_citizen),
    db: Session = Depends(get_db),
):
    if citizen.status == "suspended":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account is suspended.")

    try:
        run_background_check(db, citizen)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return get_verification_summary(db, citizen)
