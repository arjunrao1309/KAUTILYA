"""Validated, scanned intake of one evidence file (Phase 5 §21).

Both intake paths — a direct multipart upload and a resumable chunked upload —
funnel through :func:`store_evidence` so a file is checked exactly the same way
no matter how it arrived:

1. **Content validation** — the declared MIME type is checked against the bytes
   (a PNG that is really a script is refused).
2. **Malware scanning** — the assembled bytes are streamed to clamd when it is
   configured. The verdict is always recorded; under the ``reject`` policy an
   infected file is refused and its bytes deleted, under ``quarantine`` the
   bytes are kept but flagged so the pipeline will not enrich them.
3. **Integrity** — the stored object's SHA-256 is compared to the client's
   optional checksum, and the size is re-checked after transfer.

Nothing here trusts the client's filename or content type, and a rejection never
leaves a half-written object behind in storage.
"""
from __future__ import annotations

import uuid
from typing import BinaryIO

from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import EvidenceItem, Submission
from app.services import antivirus, file_validation
from app.storage.media import kind_for_media_type
from app.storage.object_store import evidence_key, get_store

_SNIFF_BYTES = 4096


class EvidenceRejected(Exception):
    """A file that fails validation or scanning (the caller maps it to HTTP 422)."""

    def __init__(self, detail: str, *, code: str) -> None:
        super().__init__(detail)
        self.detail = detail
        self.code = code


def _size(stream: BinaryIO) -> int:
    position = stream.tell()
    stream.seek(0, 2)
    total = stream.tell()
    stream.seek(position)
    return total


def store_evidence(
    db: Session,
    submission: Submission,
    *,
    filename: str,
    declared_type: str,
    stream: BinaryIO,
    origin: str,
    expected_sha256: str | None = None,
) -> EvidenceItem:
    """Validate, scan and store one file as an :class:`EvidenceItem`.

    ``stream`` must be readable and seekable (an ``UploadFile`` spool or an
    assembled temp file both qualify). Raises :class:`EvidenceRejected` when the
    file is refused; on every other failure the object store is left clean.
    """
    declared = (declared_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    stream.seek(0)
    head = stream.read(_SNIFF_BYTES)
    stream.seek(0)
    size = _size(stream)

    verdict = file_validation.validate(
        head, declared, size, max_bytes=settings.evidence_max_bytes
    )
    if not verdict.ok:
        raise EvidenceRejected(verdict.reason or "The uploaded file was rejected.", code="invalid")

    stream.seek(0)
    scan = antivirus.scan_stream(stream)
    quarantined = False
    if scan.is_infected:
        policy = (settings.malware_policy or "reject").lower()
        if policy == "quarantine":
            quarantined = True
        else:
            raise EvidenceRejected(
                f"Malware detected in '{filename}': {scan.signature or 'unknown signature'}.",
                code="malware",
            )

    media_type = verdict.detected_type or declared
    evidence_id = uuid.uuid4()
    key = evidence_key(submission.id, evidence_id)
    store = get_store()
    stream.seek(0)
    try:
        stored = store.put_stream(key, stream, content_type=media_type)
    except Exception as exc:  # storage unavailable — nothing was committed
        raise EvidenceRejected("Evidence storage is unavailable.", code="storage") from exc

    # Post-transfer re-checks; delete the object if either fails so no orphan remains.
    if stored.size_bytes > settings.evidence_max_bytes:
        store.delete(key)
        raise EvidenceRejected(
            f"'{filename}' exceeds the {settings.evidence_max_bytes // (1024 * 1024)} MiB limit.",
            code="too_large",
        )
    if expected_sha256 and stored.sha256.lower() != expected_sha256.lower():
        store.delete(key)
        raise EvidenceRejected(
            f"'{filename}' failed its integrity check (checksum mismatch).", code="integrity"
        )

    item = EvidenceItem(
        id=evidence_id,
        submission_id=submission.id,
        storage_key=stored.key,
        sha256=stored.sha256,
        media_type=media_type,
        size_bytes=stored.size_bytes,
        kind=verdict.detected_kind or kind_for_media_type(media_type),
        original_filename=(filename or str(evidence_id))[:255],
        retention_class="quarantine" if quarantined else "standard",
        source_metadata={
            "uploader": origin,
            "validation": {
                "declared_type": verdict.declared_type,
                "detected_type": verdict.detected_type,
                "detected_kind": verdict.detected_kind,
                "warnings": verdict.warnings,
            },
            "scan": {"status": scan.status, "engine": scan.engine, "signature": scan.signature},
            "quarantined": quarantined,
        },
    )
    db.add(item)
    return item
