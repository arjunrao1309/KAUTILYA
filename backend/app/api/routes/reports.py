"""Citizen report intake: create a report with evidence, then list and read them.

A report is one ``Submission`` on the ``portal`` channel plus zero or more
``EvidenceItem`` rows whose bytes live in object storage. As soon as a report is
created its ingestion is handed to the background queue, so the request returns
promptly and a report is correlated with everything else the moment a worker
picks it up. When no queue is reachable the ingestion runs inline instead, so the
platform still works on a single machine.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis.gazetteer import CATEGORIES, CATEGORY_LABELS
from app.api.deps import current_citizen, get_db
from app.core.config import settings
from app.db.models import EvidenceItem, Submission
from app.llm import llm
from app.schemas.reports import (
    CategoryListOut,
    CategoryOut,
    EvidenceOut,
    MetaOut,
    ReportCreatedOut,
    ReportDetailOut,
    ReportListOut,
    ReportSummaryOut,
)
from app.security.audit import record_event
from app.services import jobs, uploads
from app.services.evidence_intake import EvidenceRejected, store_evidence
from app.services.verification import get_verification_summary, source_vetting
from app.storage.media import EVIDENCE_KINDS
from app.storage.object_store import get_store

router = APIRouter(prefix="/reports", tags=["reports"])

_MIN_DESCRIPTION = 12


def _reference_code() -> str:
    year = datetime.now(timezone.utc).year
    return f"KA-{year}-{uuid.uuid4().hex[:8].upper()}"


def _parse_incident_at(value: str | None) -> datetime | None:
    if not value or not value.strip():
        return None
    raw = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Incident time is not a valid date and time.",
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _evidence_out(item: EvidenceItem) -> EvidenceOut:
    return EvidenceOut(
        id=item.id,
        kind=item.kind,
        media_type=item.media_type,
        original_filename=item.original_filename,
        size_bytes=item.size_bytes,
        sha256_prefix=item.sha256[:12],
        caption=item.caption,
    )


def _ensure_can_submit(db: Session, citizen) -> None:
    summary = get_verification_summary(db, citizen)
    if not summary["can_submit_reports"]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="This account cannot submit reports (suspended or pending deletion).",
        )


def _accept(
    db: Session, submission: Submission, item: EvidenceItem, created: list[EvidenceItem]
) -> None:
    """Keep a stored item unless the very same bytes were already attached to this report."""
    if any(existing.sha256 == item.sha256 for existing in created):
        get_store().delete(item.storage_key)
        db.expunge(item)  # not yet flushed, so the copy can be dropped cleanly
        return
    created.append(item)


def _store_files(
    db: Session, submission: Submission, files: list[UploadFile]
) -> list[EvidenceItem]:
    created: list[EvidenceItem] = []
    for upload in files:
        if not upload.filename:
            continue
        declared = upload.content_type or "application/octet-stream"
        # Refuse oversize uploads before transferring anything.
        declared_size = getattr(upload, "size", None)
        if declared_size is not None and declared_size > settings.evidence_max_bytes:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"'{upload.filename}' exceeds the {settings.evidence_max_bytes // (1024 * 1024)} MiB limit.",
            )
        try:
            item = store_evidence(
                db,
                submission,
                filename=upload.filename,
                declared_type=declared,
                stream=upload.file,
                origin="citizen-portal",
            )
        except EvidenceRejected as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.detail) from exc
        _accept(db, submission, item, created)
    return created


def _store_staged(
    db: Session, submission: Submission, upload_ids: list[str]
) -> list[EvidenceItem]:
    """Turn finalised resumable uploads into evidence, then drop their staging."""
    created: list[EvidenceItem] = []
    for upload_id in upload_ids:
        try:
            session = uploads.get(upload_id)
            path = uploads.assembled_path(upload_id)
        except uploads.UploadError as exc:
            raise HTTPException(exc.status, detail=exc.detail) from exc
        try:
            with path.open("rb") as stream:
                try:
                    item = store_evidence(
                        db,
                        submission,
                        filename=session.filename,
                        declared_type=session.declared_type,
                        stream=stream,
                        origin="citizen-portal-resumable",
                        expected_sha256=session.checksum,
                    )
                except EvidenceRejected as exc:
                    raise HTTPException(
                        status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.detail
                    ) from exc
                _accept(db, submission, item, created)
        finally:
            # The staged bytes have served their purpose (or were rejected): remove them.
            uploads.abort(upload_id)
    return created


@router.get("/meta", response_model=MetaOut)
def report_meta(citizen=Depends(current_citizen)) -> MetaOut:
    """Form metadata: categories and intake limits."""
    return MetaOut(
        categories=[CategoryOut(value=value, label=CATEGORY_LABELS[value]) for value in CATEGORIES],
        max_files=settings.evidence_max_files,
        max_file_bytes=settings.evidence_max_bytes,
        accepted_kinds=list(EVIDENCE_KINDS),
        llm_enabled=llm.available,
    )


@router.get("/categories", response_model=CategoryListOut)
def report_categories() -> CategoryListOut:
    return CategoryListOut(
        categories=[CategoryOut(value=value, label=CATEGORY_LABELS[value]) for value in CATEGORIES]
    )


@router.post("", response_model=ReportCreatedOut, status_code=status.HTTP_201_CREATED)
def create_report(
    title: str = Form(min_length=4, max_length=200),
    category: str = Form(),
    description: str = Form(min_length=_MIN_DESCRIPTION, max_length=20000),
    incident_location: str = Form(min_length=2, max_length=300),
    incident_at: str | None = Form(default=None),
    jurisdiction: str | None = Form(default=None),
    files: list[UploadFile] = File(default=[]),
    upload_ids: list[str] = Form(default=[]),
    citizen=Depends(current_citizen),
    db: Session = Depends(get_db),
):
    _ensure_can_submit(db, citizen)

    if len(files) + len(upload_ids) > settings.evidence_max_files:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Attach at most {settings.evidence_max_files} files.",
        )

    category = category.strip()
    if category not in CATEGORIES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Choose a valid report category."
        )
    title = " ".join(title.split())
    description = description.strip()
    incident_location = " ".join(incident_location.split())
    when = _parse_incident_at(incident_at)

    submission = Submission(
        id=uuid.uuid4(),
        channel="portal",
        status="received",
        citizen_id=citizen.id,
        reference_code=_reference_code(),
        title=title,
        category=category,
        incident_at=when or datetime.now(timezone.utc),
        incident_location=incident_location,
        jurisdiction=(jurisdiction.strip()[:64] if jurisdiction and jurisdiction.strip() else None),
        text_body=description,
        classification="unclassified",
        integrity={
            "source": "citizen-portal",
            "submitted_by": str(citizen.id),
            "source_vetting": source_vetting(db, citizen),
        },
    )
    db.add(submission)
    db.flush()

    evidence = _store_files(db, submission, files)
    evidence += _store_staged(db, submission, upload_ids)

    record_event(
        db,
        action="report.created",
        actor_id=None,
        target_type="submission",
        target_id=str(submission.id),
        purpose="citizen report intake",
        details={
            "citizen_id": str(citizen.id),
            "reference_code": submission.reference_code,
            "category": category,
            "evidence_count": len(evidence),
        },
    )
    db.commit()

    # Hand ingestion to the background queue; falls back to inline execution when
    # no queue is reachable, so a report is never lost to an unavailable worker.
    outcome = jobs.submit(
        "ingest",
        {"submission_id": str(submission.id)},
        idempotency_key=f"ingest:{submission.id}",
        target_type="submission",
        target_id=str(submission.id),
    )
    db.refresh(submission)
    items = db.scalars(
        select(EvidenceItem).where(EvidenceItem.submission_id == submission.id)
    ).all()

    if outcome.get("mode") == "queued":
        pipeline: dict | None = {
            "mode": "queued",
            "job_id": outcome.get("job_id"),
            "status": outcome.get("status"),
        }
    else:
        result = outcome.get("result") or {}
        pipeline = {k: v for k, v in result.items() if k != "trace"} if result else None

    return ReportCreatedOut(
        id=submission.id,
        reference_code=submission.reference_code,
        status=submission.status,
        title=submission.title,
        category=submission.category,
        incident_at=submission.incident_at,
        incident_location=submission.incident_location,
        created_at=submission.created_at,
        evidence=[_evidence_out(item) for item in items],
        pipeline=pipeline,
    )


@router.get("", response_model=ReportListOut)
def list_reports(citizen=Depends(current_citizen), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(Submission)
        .where(Submission.citizen_id == citizen.id)
        .order_by(Submission.created_at.desc())
    ).all()
    counts = dict(
        db.execute(
            select(EvidenceItem.submission_id, func.count(EvidenceItem.id))
            .where(EvidenceItem.submission_id.in_([row.id for row in rows] or [uuid.uuid4()]))
            .group_by(EvidenceItem.submission_id)
        ).all()
    )
    items = [
        ReportSummaryOut(
            id=row.id,
            reference_code=row.reference_code,
            title=row.title,
            category=row.category,
            status=row.status,
            incident_at=row.incident_at,
            incident_location=row.incident_location,
            created_at=row.created_at,
            evidence_count=counts.get(row.id, 0),
            dossier_id=row.dossier_id,
        )
        for row in rows
    ]
    return ReportListOut(items=items, total=len(items))


@router.get("/{reference_code}", response_model=ReportDetailOut)
def get_report(reference_code: str, citizen=Depends(current_citizen), db: Session = Depends(get_db)):
    submission = db.scalar(
        select(Submission).where(
            Submission.citizen_id == citizen.id,
            Submission.reference_code == reference_code,
        )
    )
    if submission is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Report not found.")

    evidence = db.scalars(
        select(EvidenceItem)
        .where(EvidenceItem.submission_id == submission.id)
        .order_by(EvidenceItem.created_at)
    ).all()
    integrity = submission.integrity or {}
    return ReportDetailOut(
        id=submission.id,
        reference_code=submission.reference_code,
        title=submission.title,
        category=submission.category,
        status=submission.status,
        incident_at=submission.incident_at,
        incident_location=submission.incident_location,
        created_at=submission.created_at,
        evidence_count=len(evidence),
        dossier_id=submission.dossier_id,
        description=submission.text_body,
        evidence=[_evidence_out(item) for item in evidence],
        pipeline=integrity.get("pipeline"),
    )


@router.get("/{reference_code}/evidence/{evidence_id}/content")
def citizen_evidence_content(
    reference_code: str,
    evidence_id: uuid.UUID,
    citizen=Depends(current_citizen),
    db: Session = Depends(get_db),
):
    """Stream a single piece of evidence back to the citizen who filed it."""
    submission = db.scalar(
        select(Submission).where(
            Submission.citizen_id == citizen.id,
            Submission.reference_code == reference_code,
        )
    )
    if submission is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Report not found.")

    item = db.scalar(
        select(EvidenceItem).where(
            EvidenceItem.id == evidence_id,
            EvidenceItem.submission_id == submission.id,
        )
    )
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Evidence not found.")

    try:
        data = get_store().get_bytes(item.storage_key)
    except Exception as exc:  # storage unavailable
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, detail="Evidence storage is unavailable."
        ) from exc

    record_event(
        db,
        action="report.evidence_access",
        target_type="evidence_item",
        target_id=str(item.id),
        details={"citizen_id": str(citizen.id), "sha256_prefix": item.sha256[:12]},
    )
    db.commit()
    filename = item.original_filename or str(item.id)
    return Response(
        content=data,
        media_type=item.media_type,
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )

