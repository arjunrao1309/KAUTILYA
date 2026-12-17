"""Foundation verification: schema, constraints, audit log and end-to-end report storage.

Safe to re-run: every test row and object it creates is removed afterwards.
Real media files placed in datasets/synthetic_media/ are stored and verified too.
"""
import hashlib
import io
import math
import mimetypes
import os
import struct
import sys
import traceback
import uuid
import wave
import zlib
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db import models
from app.db.models import Citizen, CitizenVerification, EvidenceItem, Submission
from app.db.session import SessionLocal, engine
from app.storage.media import EVIDENCE_KINDS, kind_for_media_type
from app.storage.object_store import ObjectStore, evidence_key

ROOT = Path(__file__).resolve().parents[1]
FAILURES: list[str] = []


def report(ok: bool, label: str, detail: str = "") -> None:
    if ok:
        print(f"PASS  {label}")
    else:
        print(f"FAIL  {label}" + (f": {detail}" if detail else ""))
        FAILURES.append(label)


# ---- synthetic test files ---------------------------------------------------
def make_png(width: int = 64, height: int = 64) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    rows = b"".join(
        b"\x00" + b"".join(bytes(((x * 4) % 256, (y * 4) % 256, 128)) for x in range(width))
        for y in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def make_wav(seconds: int = 1, rate: int = 8000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(
            b"".join(
                struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * n / rate)))
                for n in range(rate * seconds)
            )
        )
    return buffer.getvalue()


def make_mp4_like(payload_mib: int = 12) -> bytes:
    """A real MP4 'ftyp' header followed by random data. Not playable; proves large-file handling."""
    ftyp = struct.pack(">I", 24) + b"ftyp" + b"isom" + struct.pack(">I", 512) + b"isommp41"
    return ftyp + os.urandom(payload_mib * 1024 * 1024)


def make_pdf() -> bytes:
    return (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
        b"trailer<</Root 1 0 R>>\n%%EOF\n"
    )


# ---- helpers ----------------------------------------------------------------
def new_citizen(**over) -> Citizen:
    data = dict(
        id=uuid.uuid4(),
        email=f"selftest+{uuid.uuid4().hex[:10]}@kautilya.invalid",
        full_name="Self Test",
        password_hash="not-a-real-hash",
    )
    data.update(over)
    return Citizen(**data)


def expect_rejected(session, label: str, build) -> None:
    try:
        with session.begin_nested():
            session.add(build())
            session.flush()
    except IntegrityError:
        report(True, f"database rejects {label}")
    else:
        report(False, f"database rejects {label}", "row was accepted")


# ---- checks -----------------------------------------------------------------
def _head_revision() -> str:
    """The latest migration file present on disk, so this check tracks head."""
    versions = ROOT / "backend" / "alembic" / "versions"
    revisions = sorted(path.name.split("_", 1)[0] for path in versions.glob("[0-9]*.py"))
    return revisions[-1] if revisions else ""


def check_schema() -> None:
    expected = set(models.Base.metadata.tables)
    actual = set(inspect(engine).get_table_names())
    missing = sorted(expected - actual)
    report(not missing, f"all {len(expected)} model tables exist in the database", f"missing: {missing}")
    with engine.connect() as conn:
        revisions = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    head = _head_revision()
    report(revisions == [head], f"migration state is {head} (head)", f"found {revisions}")
    report(set(EVIDENCE_KINDS) == set(models.EVIDENCE_KINDS), "storage code and database agree on evidence kinds")


def check_audit_guard() -> None:
    conn = engine.connect()
    trans = conn.begin()
    blocked = False
    try:
        conn.execute(text("TRUNCATE audit_events"))
    except DBAPIError:
        blocked = True
    finally:
        trans.rollback()
        conn.close()
    report(blocked, "audit log refuses TRUNCATE (append-only guard is active)")


def check_constraints() -> None:
    with SessionLocal() as s:
        citizen = new_citizen()
        s.add(citizen)
        s.flush()
        submission = Submission(id=uuid.uuid4(), channel="portal", citizen_id=citizen.id)
        s.add(submission)
        s.flush()
        good_hash = "a" * 64
        s.add(
            EvidenceItem(
                id=uuid.uuid4(), submission_id=submission.id, storage_key="x", sha256=good_hash,
                media_type="image/png", size_bytes=1, kind="image",
            )
        )
        s.flush()

        def evidence(**over) -> EvidenceItem:
            data = dict(
                id=uuid.uuid4(), submission_id=submission.id, storage_key="y", sha256="b" * 64,
                media_type="image/png", size_bytes=1, kind="image",
            )
            data.update(over)
            return EvidenceItem(**data)

        expect_rejected(s, "an unknown submission channel", lambda: Submission(id=uuid.uuid4(), channel="carrier_pigeon"))
        expect_rejected(s, "an upper-case email address", lambda: new_citizen(email="Mixed.Case@Example.com"))
        expect_rejected(s, "a duplicate email address", lambda: new_citizen(email=citizen.email))
        expect_rejected(s, "an unknown citizen status", lambda: new_citizen(status="superuser"))
        expect_rejected(s, "an unknown evidence kind", lambda: evidence(kind="hologram"))
        expect_rejected(s, "a malformed SHA-256 value", lambda: evidence(sha256="abc"))
        expect_rejected(s, "the same file attached twice to one report", lambda: evidence(sha256=good_hash))
        expect_rejected(
            s, "a malformed Aadhaar last-4 value",
            lambda: CitizenVerification(
                id=uuid.uuid4(), citizen_id=citizen.id, check_type="identity", provider="mock", id_last4="12AB"
            ),
        )
        expect_rejected(
            s, "an unknown verification type",
            lambda: CitizenVerification(id=uuid.uuid4(), citizen_id=citizen.id, check_type="polygraph", provider="mock"),
        )
        s.rollback()


def check_end_to_end() -> None:
    store = ObjectStore()
    store.ensure_bucket()
    run = uuid.uuid4().hex[:10]

    hindi = "\u0938\u094d\u091f\u0947\u0936\u0928 \u0915\u0947 \u092a\u093e\u0938 \u0938\u0902\u0926\u093f\u0917\u094d\u0927 \u0917\u0924\u093f\u0935\u093f\u0927\u093f"
    text_body = hindi + "\nSuspicious activity near the station platform, around 9 PM."

    files = [
        ("scene_photo.png", "image/png", make_png()),
        ("voice_note.wav", "audio/wav", make_wav()),
        ("clip.mp4", "video/mp4", make_mp4_like()),
        ("statement.pdf", "application/pdf", make_pdf()),
        ("notes.txt", "text/plain; charset=utf-8", hindi.encode("utf-8")),
    ]

    extra_dir = ROOT / "datasets" / "synthetic_media"
    if extra_dir.is_dir():
        seen = {hashlib.sha256(d).hexdigest() for _, _, d in files}
        added = 0
        for path in sorted(extra_dir.iterdir()):
            if added >= 6 or not path.is_file() or path.name.startswith("."):
                continue
            if path.stat().st_size == 0 or path.stat().st_size > 50 * 1024 * 1024:
                continue
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            files.append((path.name, media_type, data))
            added += 1
        if added:
            print(f"INFO  also testing {added} real file(s) from datasets/synthetic_media")

    citizen_id = uuid.uuid4()
    submission_id = uuid.uuid4()
    keys: list[str] = []
    try:
        with SessionLocal() as s:
            s.add(
                new_citizen(
                    id=citizen_id, email=f"selftest+{run}@kautilya.invalid", status="active",
                    consent_version="selftest-v1", consented_at=datetime.now(timezone.utc),
                )
            )
            s.flush()
            for check_type in ("identity", "background"):
                s.add(
                    CitizenVerification(
                        id=uuid.uuid4(), citizen_id=citizen_id, check_type=check_type, provider="mock",
                        status="passed", id_last4="1234" if check_type == "identity" else None,
                        provider_ref=f"MOCK-{run}", attempts=1, details={"note": "synthetic identity"},
                    )
                )
            s.add(
                Submission(
                    id=submission_id, channel="portal", citizen_id=citizen_id,
                    reference_code=f"KTL-TEST-{run.upper()}", title="Suspicious activity near the station",
                    category="suspicious_activity", incident_location="Platform 2, test station",
                    language="hi", text_body=text_body, integrity={"selftest": True},
                )
            )
            s.flush()
            for filename, media_type, data in files:
                evidence_id = uuid.uuid4()
                key = evidence_key(submission_id, evidence_id)
                stored = store.put_bytes(key, data, media_type)
                keys.append(key)
                s.add(
                    EvidenceItem(
                        id=evidence_id, submission_id=submission_id, storage_key=key, sha256=stored.sha256,
                        media_type=media_type, size_bytes=stored.size_bytes, original_filename=filename,
                        kind=kind_for_media_type(media_type), source_metadata={"selftest": True},
                    )
                )
            s.commit()

        with SessionLocal() as s:
            submission = s.get(Submission, submission_id)
            report(
                submission is not None and submission.text_body == text_body and submission.citizen_id == citizen_id,
                "report text (Hindi + English) stored and read back exactly",
            )
            rows = s.scalars(select(EvidenceItem).where(EvidenceItem.submission_id == submission_id)).all()
            report(len(rows) == len(files), f"{len(files)} evidence records stored for the one report", f"found {len(rows)}")
            by_name = {r.original_filename: r for r in rows}
            for filename, media_type, data in files:
                row = by_name.get(filename)
                expected = hashlib.sha256(data).hexdigest()
                ok = (
                    row is not None
                    and row.sha256 == expected
                    and row.size_bytes == len(data)
                    and row.kind == kind_for_media_type(media_type)
                    and store.sha256_of(row.storage_key) == expected
                )
                kind = row.kind if row is not None else "?"
                report(ok, f"{kind} file '{filename}' ({len(data)} bytes): S3 + database + hash verified")
            kinds = sorted(
                v.check_type
                for v in s.scalars(select(CitizenVerification).where(CitizenVerification.citizen_id == citizen_id))
            )
            report(kinds == ["background", "identity"], "identity and background verification records stored")
    finally:
        for key in keys:
            try:
                store.delete(key)
            except Exception:
                pass
        with SessionLocal() as s:
            s.execute(delete(EvidenceItem).where(EvidenceItem.submission_id == submission_id))
            s.execute(delete(Submission).where(Submission.id == submission_id))
            s.execute(delete(CitizenVerification).where(CitizenVerification.citizen_id == citizen_id))
            s.execute(delete(Citizen).where(Citizen.id == citizen_id))
            s.commit()
            left_rows = s.scalar(select(text("count(*)")).select_from(Citizen).where(Citizen.id == citizen_id))
        left_objects = sum(1 for key in keys if store.exists(key))
        report(left_rows == 0 and left_objects == 0, "test data removed from database and storage")


def main() -> int:
    for step in (check_schema, check_audit_guard, check_constraints, check_end_to_end):
        try:
            step()
        except Exception as exc:
            traceback.print_exc()
            report(False, f"{step.__name__} crashed", repr(exc))
    if FAILURES:
        print(f"FOUNDATION FAILED ({len(FAILURES)} problem(s))")
        return 1
    print("FOUNDATION OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
