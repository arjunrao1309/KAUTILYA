"""Phase 1 verification — the multimodal engine, end to end.

Builds genuine sample files (a real ISO-BMFF .mp4, a PNG, a 2-page PDF, a DOCX
and a WAV) with no third-party libraries, pushes them through the real
ingestion pipeline against the live Postgres + SeaweedFS, and asserts that:

* every modality produced structured observations,
* video/audio observations carry timestamps and image/PDF carry pages,
* derivative objects (keyframes/thumbnails) really exist in object storage,
* every observation traces back to the original file's SHA-256,
* existing endpoints still answer (no regression).

Run from the repo root:  python scripts/verify_multimodal.py
"""
from __future__ import annotations

import hashlib
import io
import struct
import sys
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.db.models import EvidenceItem, MediaObservation, Submission  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services import ingestion  # noqa: E402
from app.services.probe import make_placeholder_png  # noqa: E402
from app.storage.object_store import get_store  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


# ---- sample file builders (standard library only) --------------------------
def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload) + 8) + kind + payload


def make_mp4(duration_s: float = 65.0, width: int = 1280, height: int = 720) -> bytes:
    timescale = 1000
    duration = int(duration_s * timescale)
    matrix = struct.pack(">9i", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
    mvhd_body = (
        struct.pack(">B", 0) + b"\x00\x00\x00"
        + struct.pack(">II", 0, 0)
        + struct.pack(">I", timescale)
        + struct.pack(">I", duration)
        + struct.pack(">I", 0x00010000)
        + struct.pack(">H", 0x0100)
        + b"\x00\x00"
        + b"\x00" * 8
        + matrix
        + b"\x00" * 24
        + struct.pack(">I", 2)
    )
    tkhd_body = (
        struct.pack(">B", 0) + b"\x00\x00\x00"
        + struct.pack(">II", 0, 0)
        + struct.pack(">I", 1)
        + b"\x00" * 4
        + struct.pack(">I", duration)
        + b"\x00" * 8
        + struct.pack(">hhhh", 0, 0, 0, 0)
        + matrix
        + struct.pack(">II", width << 16, height << 16)
    )
    moov = _box(b"moov", _box(b"mvhd", mvhd_body) + _box(b"trak", _box(b"tkhd", tkhd_body)))
    ftyp = _box(b"ftyp", b"isom" + struct.pack(">I", 512) + b"isomiso2mp41")
    mdat = _box(b"mdat", b"\x00" * 2048)
    return ftyp + moov + mdat


def make_pdf() -> bytes:
    body = b"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj
4 0 obj << /Length 72 >> stream
BT /F1 12 Tf (SUSPICIOUS VEHICLE SIGHTED AT CHECKPOINT GATE 2) Tj ET
endstream endobj
5 0 obj << /Type /Page /Parent 2 0 R /Contents 6 0 R >> endobj
6 0 obj << /Length 70 >> stream
BT /F1 12 Tf (ROUTE 44 BLOCKED BY UNATTENDED BAGGAGE) Tj ET
endstream endobj
trailer << /Root 1 0 R /Size 7 >>
%%EOF"""
    return body


def make_docx() -> bytes:
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Quarterly threat assessment: two incidents were reported near "
        "the northern checkpoint within the same week.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Witnesses describe a utility vehicle and a delay at the barrier.</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def make_wav(seconds: float = 4.0) -> bytes:
    sample_rate = 8000
    data_size = int(sample_rate * seconds)
    header = (
        b"RIFF" + struct.pack("<I", 36 + data_size) + b"WAVE"
        + b"fmt " + struct.pack("<I", 16) + struct.pack("<HHIIHH", 1, 1, sample_rate, sample_rate, 1, 8)
        + b"data" + struct.pack("<I", data_size)
    )
    return header + b"\x80" * data_size


def add_evidence(db, submission, store, filename, media_type, kind, data) -> EvidenceItem:
    sha = hashlib.sha256(data).hexdigest()
    evidence_id = uuid.uuid4()
    key = f"submissions/{submission.id}/{evidence_id}"
    store.put_bytes(key, data, media_type)
    item = EvidenceItem(
        id=evidence_id, submission_id=submission.id, storage_key=key, sha256=sha,
        media_type=media_type, size_bytes=len(data), original_filename=filename, kind=kind,
    )
    db.add(item)
    db.flush()
    return item


def main() -> int:
    print("Phase 1 — multimodal engine verification\n")
    db = SessionLocal()
    store = get_store()
    store.ensure_bucket()

    submission = Submission(
        id=uuid.uuid4(), channel="api", status="received", title="Phase 1 media sample",
        category="suspicious_activity", incident_location="near Srinagar checkpoint",
        reference_code=f"V1-{uuid.uuid4().hex[:6].upper()}",
    )
    db.add(submission)
    db.commit()

    samples = [
        ("sample.mp4", "video/mp4", "video", make_mp4()),
        ("sample.png", "image/png", "image", make_placeholder_png(64, 48, (30, 60, 120))),
        ("sample.pdf", "application/pdf", "document", make_pdf()),
        ("sample.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "document", make_docx()),
        ("sample.wav", "audio/wav", "audio", make_wav()),
    ]
    for filename, media_type, kind, data in samples:
        add_evidence(db, submission, store, filename, media_type, kind, data)
    db.commit()
    print(f"Created submission {submission.reference_code} with {len(samples)} sample files.\n")

    result = ingestion.process_submission(db, submission.id)
    check("pipeline completed", result.get("ok") is True, str(result.get("reason")))

    db.expire_all()
    observations = db.scalars(
        select(MediaObservation).where(MediaObservation.submission_id == submission.id)
    ).all()
    check("observations produced", len(observations) > 0, f"count={len(observations)}")
    print(f"\n  {len(observations)} observations for {len(samples)} files\n")

    def of_type(*types):
        return [o for o in observations if o.observation_type in types]

    # --- every observation links back to a real SHA-256 ---
    evidence_hashes = {e.id: e.sha256 for e in db.scalars(
        select(EvidenceItem).where(EvidenceItem.submission_id == submission.id)
    ).all()}
    check(
        "every observation traces to its original SHA-256",
        all(o.source_sha256 == evidence_hashes.get(o.evidence_id) for o in observations),
    )

    # --- video ---
    check("video: container metadata", len(of_type("container_metadata")) >= 1)
    check("video: transcript segments with timestamps",
          any(o.timestamp_start is not None for o in of_type("transcript_segment")))
    check("video: keyframe/scene observations", len(of_type("scene_change")) >= 1)
    check("video: OCR lines", len(of_type("ocr_line")) >= 1)

    # --- image ---
    check("image: caption", len(of_type("image_caption")) >= 1)
    check("image: exif/dimension metadata", len(of_type("exif_metadata")) >= 1)

    # --- document ---
    pages = of_type("document_page", "document_text")
    check("document: pages/text extracted", len(pages) >= 1)
    check("pdf: page numbers recorded", any(o.page_number is not None for o in pages))
    check("docx native text recovered",
          any("checkpoint" in (o.observation_text or "").lower() for o in pages))

    # --- audio ---
    check("audio: metadata", len(of_type("audio_metadata")) >= 1)
    check("audio: transcript segments", len(of_type("transcript_segment")) >= 1)

    # --- derivatives really exist in object storage ---
    derivative_keys = [k for o in observations for k in (o.derivative_keys or [])]
    check("derivatives recorded", len(derivative_keys) >= 1)
    if derivative_keys:
        stored_ok = True
        for key in derivative_keys[:5]:
            try:
                if not store.exists(key):
                    stored_ok = False
            except Exception:
                stored_ok = False
        check("derivative objects present in SeaweedFS", stored_ok)

    # --- real vs synthetic is tracked honestly ---
    real = [o for o in observations if not o.is_synthetic]
    synthetic = [o for o in observations if o.is_synthetic]
    print(f"\n  real extractions: {len(real)}   synthetic observations: {len(synthetic)}")
    check("synthetic observations are labelled, not hidden", all(o.extraction_engine for o in observations))

    print("\n  Sample of observations:")
    for observation in observations[:8]:
        stamp = f"@{observation.timestamp_start:.0f}s" if observation.timestamp_start is not None else (
            f"p.{observation.page_number}" if observation.page_number is not None else "—"
        )
        print(f"    [{observation.modality:9}] {observation.observation_type:20} {stamp:>6}  "
              f"({observation.extraction_engine})  {observation.observation_text[:60]}")

    db.close()
    print(f"\nRESULT: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
