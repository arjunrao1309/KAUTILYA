"""Phase 8 §29 — end-to-end lifecycle verification.

Drives the complete citizen-to-analyst lifecycle through the real HTTP API
(an in-process ``TestClient`` over the live Postgres, SeaweedFS and ingestion
pipeline), in the order the directive specifies:

 1. register a citizen            11. submit another related report
 2. complete mock verification    12. verify relationship proposals
 3. submit a report               13. verify dossier compilation
 4. upload an image               14. open the dossier as an analyst
 5. upload an audio file          15. inspect all evidence
 6. upload a video                16. ask the AI assistant a grounded question
 7. upload a document             17. verify its citations
 8. verify evidence preservation  18. accept/reject a proposed relationship
 9. verify real processing output 19. verify the audit event
10. verify claims and observations 20. export the dossier briefing

It also exercises the non-happy paths the directive names: failures, retries,
unauthorized access and corrupted uploads.

The pipeline is run inline (``jobs_backend = "inline"``) so a single process can
observe the true end-to-end result deterministically. Every row and object this
script creates is removed afterwards; the append-only audit log is never altered.

Run from the repo root:  python scripts/verify_e2e.py
"""
from __future__ import annotations

import hashlib
import io
import struct
import sys
import traceback
import uuid
import zlib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, func, or_, select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db.models import (  # noqa: E402
    AnalysisResult,
    AnalystDecision,
    AnalystNote,
    AnalystSession,
    AuditEvent,
    Citizen,
    CitizenSession,
    CitizenVerification,
    Claim,
    ClaimEntity,
    Dossier,
    DossierVersion,
    DerivedArtefact,
    EntityRelationship,
    EvidenceChunk,
    EvidenceItem,
    MediaObservation,
    Submission,
    SubmissionEmbedding,
    SubmissionLink,
)
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.services import jobs  # noqa: E402
from app.services import job_handlers  # noqa: E402,F401  (registers the ingest handler)
from app.services.analyst_accounts import ensure_seed_admin, ensure_seed_analyst  # noqa: E402
from app.storage.object_store import get_store  # noqa: E402

AUTH = "/api/v1/auth"
VERIF = "/api/v1/verification"
REPORTS = "/api/v1/reports"
DOSSIERS = "/api/v1/dossiers"
ANALYST = "/api/v1/analyst"
ORIGIN = settings.api_allowed_origins[0]
PASSWORD = "Correct-Horse-Battery-9"
INCIDENT_AT = "2026-12-15T09:30:00+00:00"

PASS = 0
FAIL = 0
SKIP = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def skip(name: str, reason: str) -> None:
    global SKIP
    SKIP += 1
    print(f"  SKIP  {name}  ({reason})")


# ---- real sample files (standard library only) -----------------------------
def make_png(width: int = 64, height: int = 64) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    rows = b"".join(
        b"\x00" + b"".join(bytes(((x * 4) % 256, (y * 5) % 256, 96)) for x in range(width))
        for y in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload) + 8) + kind + payload


def make_mp4(duration_s: float = 6.0, width: int = 1280, height: int = 720) -> bytes:
    timescale = 1000
    duration = int(duration_s * timescale)
    matrix = struct.pack(">9i", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
    mvhd = (
        struct.pack(">B", 0) + b"\x00\x00\x00" + struct.pack(">II", 0, 0)
        + struct.pack(">I", timescale) + struct.pack(">I", duration)
        + struct.pack(">I", 0x00010000) + struct.pack(">H", 0x0100) + b"\x00\x00"
        + b"\x00" * 8 + matrix + b"\x00" * 24 + struct.pack(">I", 2)
    )
    tkhd = (
        struct.pack(">B", 0) + b"\x00\x00\x00" + struct.pack(">II", 0, 0)
        + struct.pack(">I", 1) + b"\x00" * 4 + struct.pack(">I", duration) + b"\x00" * 8
        + struct.pack(">hhhh", 0, 0, 0, 0) + matrix + struct.pack(">II", width << 16, height << 16)
    )
    moov = _box(b"moov", _box(b"mvhd", mvhd) + _box(b"trak", _box(b"tkhd", tkhd)))
    ftyp = _box(b"ftyp", b"isom" + struct.pack(">I", 512) + b"isomiso2mp41")
    mdat = _box(b"mdat", b"\x00" * 2048)
    return ftyp + moov + mdat


def make_wav(seconds: float = 2.0) -> bytes:
    sample_rate = 8000
    data_size = int(sample_rate * seconds)
    header = (
        b"RIFF" + struct.pack("<I", 36 + data_size) + b"WAVE"
        + b"fmt " + struct.pack("<I", 16) + struct.pack("<HHIIHH", 1, 1, sample_rate, sample_rate, 1, 8)
        + b"data" + struct.pack("<I", data_size)
    )
    return header + b"\x80" * data_size


def make_pdf() -> bytes:
    return (
        b"%PDF-1.4\n1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        b"3 0 obj<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>endobj\n"
        b"4 0 obj<< /Length 74 >>stream\n"
        b"BT /F1 12 Tf (SUSPICIOUS VEHICLE PARKED OUTSIDE THE CUSTOMS GATE) Tj ET\n"
        b"endstream endobj\ntrailer<< /Root 1 0 R /Size 5 >>\n%%EOF\n"
    )


def make_docx() -> bytes:
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>A utility vehicle with no plates was parked outside the "
        "customs gate for two hours; two people loaded a sealed crate.</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    import zipfile

    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def browser() -> TestClient:
    return TestClient(app, base_url="http://testserver", headers={"Origin": ORIGIN})


def _multipart(files: list[tuple[str, str, bytes, str]]):
    return [(field, (name, data, ctype)) for field, name, data, ctype in files]


# ---- cleanup ---------------------------------------------------------------
def cleanup(citizen_ids, submission_ids, dossier_ids, link_ids, session_ids) -> tuple[int, int]:
    """Remove everything this script created. Returns (rows_left, objects_left)."""
    keys: set[str] = set()
    try:
        store = get_store()
    except Exception:
        store = None

    with SessionLocal() as db:
        for sid in submission_ids:
            for key in db.scalars(select(EvidenceItem.storage_key).where(EvidenceItem.submission_id == sid)):
                keys.add(key)
            for derivative_keys in db.scalars(
                select(MediaObservation.derivative_keys).where(MediaObservation.submission_id == sid)
            ):
                keys.update(derivative_keys or [])

        for sid in submission_ids:
            claim_ids = db.scalars(select(Claim.id).where(Claim.submission_id == sid)).all()
            if claim_ids:
                db.execute(delete(ClaimEntity).where(ClaimEntity.claim_id.in_(claim_ids)))
            evidence_ids = db.scalars(select(EvidenceItem.id).where(EvidenceItem.submission_id == sid)).all()
            db.execute(delete(EvidenceChunk).where(EvidenceChunk.submission_id == sid))
            db.execute(delete(MediaObservation).where(MediaObservation.submission_id == sid))
            if evidence_ids:
                db.execute(delete(DerivedArtefact).where(DerivedArtefact.evidence_id.in_(evidence_ids)))
            db.execute(delete(Claim).where(Claim.submission_id == sid))
            db.execute(delete(SubmissionEmbedding).where(SubmissionEmbedding.submission_id == sid))
            db.execute(delete(EvidenceItem).where(EvidenceItem.submission_id == sid))
            db.execute(
                delete(SubmissionLink).where(
                    or_(SubmissionLink.submission_a_id == sid, SubmissionLink.submission_b_id == sid)
                )
            )
            db.execute(delete(Submission).where(Submission.id == sid))

        if dossier_ids:
            db.execute(delete(AnalysisResult).where(AnalysisResult.dossier_id.in_(dossier_ids)))
            db.execute(delete(EntityRelationship).where(EntityRelationship.dossier_id.in_(dossier_ids)))
            db.execute(delete(AnalystNote).where(AnalystNote.dossier_id.in_(dossier_ids)))
            db.execute(delete(DossierVersion).where(DossierVersion.dossier_id.in_(dossier_ids)))
        if link_ids:
            db.execute(delete(AnalystDecision).where(AnalystDecision.target_id.in_(link_ids)))
        db.flush()
        for did in dossier_ids:
            remaining = db.scalar(
                select(func.count()).select_from(Submission).where(Submission.dossier_id == did)
            )
            if not remaining:
                db.execute(delete(Dossier).where(Dossier.id == did))

        if session_ids:
            db.execute(delete(AnalystSession).where(AnalystSession.id.in_(session_ids)))
        if citizen_ids:
            db.execute(delete(CitizenVerification).where(CitizenVerification.citizen_id.in_(citizen_ids)))
            db.execute(delete(CitizenSession).where(CitizenSession.citizen_id.in_(citizen_ids)))
            db.execute(delete(Citizen).where(Citizen.id.in_(citizen_ids)))
        db.commit()

        left_rows = 0
        if submission_ids:
            left_rows += db.scalar(
                select(func.count()).select_from(Submission).where(Submission.id.in_(submission_ids))
            ) or 0
        if citizen_ids:
            left_rows += db.scalar(
                select(func.count()).select_from(Citizen).where(Citizen.id.in_(citizen_ids))
            ) or 0

    left_objects = 0
    if store is not None:
        for key in keys:
            try:
                store.delete(key)
            except Exception:
                pass
        for key in keys:
            try:
                if store.exists(key):
                    left_objects += 1
            except Exception:
                pass
    return int(left_rows), int(left_objects)


def run(run_id: str) -> None:
    # The pipeline runs inline so one process observes the true end result.
    original_backend = settings.jobs_backend
    settings.jobs_backend = "inline"

    citizen_ids: list[uuid.UUID] = []
    submission_ids: list[uuid.UUID] = []
    dossier_ids: list[uuid.UUID] = []
    link_ids: list[uuid.UUID] = []
    session_ids: list[uuid.UUID] = []

    try:
        # Make sure the development officer accounts exist (normally seeded on startup).
        with SessionLocal() as db:
            analyst_account = ensure_seed_analyst(db)
            admin_account = ensure_seed_admin(db)

        portal = browser()

        # ---- §1 register a citizen ----
        print("[§1 register a citizen]")
        email = f"e2e.{run_id}@portal-selftest.in"
        reg = portal.post(
            f"{AUTH}/register",
            json={"email": email, "full_name": "E2E Citizen", "password": PASSWORD, "accept_terms": True},
        )
        check("a citizen registers (201) and is signed in", reg.status_code == 201, f"{reg.status_code}: {reg.text[:160]}")
        if reg.status_code != 201:
            return
        citizen_id = uuid.UUID(reg.json()["id"])
        citizen_ids.append(citizen_id)

        # ---- §2 complete mock verification ----
        print("\n[§2 complete mock verification]")
        bg_early = portal.post(f"{VERIF}/background/run")
        check("a background check before identity verification is refused (409)", bg_early.status_code == 409, str(bg_early.status_code))

        full_test_id = "541289634821"
        start = portal.post(f"{VERIF}/identity/start", json={"id_number": full_test_id})
        check("an identity check can be started (201)", start.status_code == 201, f"{start.status_code}: {start.text[:160]}")
        if start.status_code != 201:
            return
        start_data = start.json()
        check("only the last 4 ID digits are returned", start_data["verification"]["id_last4"] == "4821")
        check("the full ID number never appears in the response", full_test_id not in start.text)

        bad = portal.post(f"{VERIF}/identity/confirm", json={"otp": "000000"})
        check("a wrong verification code is refused (400)", bad.status_code == 400, str(bad.status_code))
        ok = portal.post(f"{VERIF}/identity/confirm", json={"otp": start_data["mock_otp"]})
        check("the correct code passes the identity check", ok.status_code == 200 and ok.json()["status"] == "passed")
        bg = portal.post(f"{VERIF}/background/run")
        check(
            "the background check activates the account and clears report submission",
            bg.status_code == 200 and bg.json()["citizen_status"] == "active" and bg.json()["can_submit_reports"] is True,
            f"{bg.status_code}: {bg.text[:160]}",
        )

        # ---- §21 unauthorized access (unauthenticated) ----
        print("\n[§21 unauthorized access]")
        anon = TestClient(app, base_url="http://testserver", headers={"Origin": ORIGIN})
        check("an unauthenticated verification status returns 401", anon.get(f"{VERIF}/status").status_code == 401)
        check("an unauthenticated dossier list returns 401", anon.get(DOSSIERS).status_code == 401)
        check("an unauthenticated report list returns 401", anon.get(REPORTS).status_code == 401)

        # ---- §3-§7 submit a report with image, audio, video and document ----
        print("\n[§3–§7 submit a report with every media kind]")
        image = make_png()
        report_one = {
            "title": "Suspicious vehicle outside the customs gate",
            "category": "suspicious_vehicle",
            "description": "A utility vehicle with no plates was parked outside the customs gate for two hours while two people loaded a sealed crate.",
            "incident_location": "Kandahar customs yard",
            "incident_at": INCIDENT_AT,
        }
        files = _multipart([
            ("files", "scene.png", image, "image/png"),
            ("files", "voice.wav", make_wav(), "audio/wav"),
            ("files", "clip.mp4", make_mp4(), "video/mp4"),
            ("files", "statement.pdf", make_pdf(), "application/pdf"),
        ])
        created = portal.post(REPORTS, data=report_one, files=files)
        check("the report is accepted (201)", created.status_code == 201, f"{created.status_code}: {created.text[:200]}")
        if created.status_code != 201:
            return
        created_data = created.json()
        ref_one = created_data["reference_code"]
        sub_one = uuid.UUID(created_data["id"])
        submission_ids.append(sub_one)
        kinds = sorted(item["kind"] for item in created_data["evidence"])
        check("all four files are stored (image, audio, video, document)", kinds == ["audio", "document", "image", "video"], str(kinds))

        # ---- §9 verify real processing outputs ----
        print("\n[§9 verify real processing outputs]")
        pipeline = created_data.get("pipeline")
        check("the ingestion pipeline ran and reported success", bool(pipeline) and pipeline.get("ok") is True, str(pipeline))
        with SessionLocal() as db:
            refreshed = db.get(Submission, sub_one)
            check("the submission reached 'processed'", refreshed is not None and refreshed.status == "processed",
                  refreshed.status if refreshed else "missing")
            pipeline_record = (refreshed.integrity or {}).get("pipeline") if refreshed else None
            check("the pipeline recorded its stage summary on the submission", bool(pipeline_record), str(pipeline_record))

        # ---- §8 verify original evidence preservation ----
        print("\n[§8 verify original evidence preservation]")
        detail = portal.get(f"{REPORTS}/{ref_one}")
        check("the report can be read back (200) with all evidence", detail.status_code == 200 and detail.json()["evidence_count"] == 4,
              f"{detail.status_code}: {detail.text[:160]}")
        image_evidence = next(item for item in detail.json()["evidence"] if item["kind"] == "image")
        content = portal.get(f"{REPORTS}/{ref_one}/evidence/{image_evidence['id']}/content")
        check("the stored image is byte-identical to what was uploaded",
              content.status_code == 200 and content.content == image, f"{content.status_code} size={len(content.content)}")
        check("the stored evidence hash matches the original",
              image_evidence["sha256_prefix"] == hashlib.sha256(image).hexdigest()[:12], image_evidence["sha256_prefix"])

        # ---- §10 verify claims and observations ----
        print("\n[§10 verify claims and observations]")
        with SessionLocal() as db:
            observations = db.scalar(
                select(func.count()).select_from(MediaObservation).where(MediaObservation.submission_id == sub_one)
            ) or 0
            claims = db.scalar(select(func.count()).select_from(Claim).where(Claim.submission_id == sub_one)) or 0
            chunks = db.scalar(
                select(func.count()).select_from(EvidenceChunk).where(EvidenceChunk.submission_id == sub_one)
            ) or 0
        check("machine observations were produced from the media", observations > 0, f"count={observations}")
        check("claims were extracted from the report", claims > 0, f"count={claims}")
        check("retrievable RAG chunks were indexed", chunks > 0, f"count={chunks}")

        # ---- §11 submit another related report ----
        print("\n[§11 submit another related report]")
        with SessionLocal() as db:
            first = db.get(Submission, sub_one)
            first_dossier_id = first.dossier_id if first else None
            check("the first report already sits in its own dossier before any related report arrives",
                  first_dossier_id is not None, str(first_dossier_id))
            dossier_count_before = db.scalar(select(func.count()).select_from(Dossier)) or 0
        report_two = {
            "title": "Utility vehicle loading a crate at the customs gate",
            "category": "suspicious_vehicle",
            "description": "Witnesses again describe an unplated utility vehicle outside the customs yard loading a sealed crate in the same window.",
            "incident_location": "Kandahar customs yard",
            "incident_at": INCIDENT_AT,
        }
        created_two = portal.post(
            REPORTS, data=report_two,
            files=_multipart([("files", "scene.png", image, "image/png")]),  # identical bytes -> a real relationship
        )
        check("the second, related report is accepted (201)", created_two.status_code == 201, f"{created_two.status_code}: {created_two.text[:200]}")
        if created_two.status_code != 201:
            return
        ref_two = created_two.json()["reference_code"]
        sub_two = uuid.UUID(created_two.json()["id"])
        submission_ids.append(sub_two)

        # ---- §12 verify relationship proposals ----
        print("\n[§12 verify relationship proposals]")
        with SessionLocal() as db:
            pair = (sub_one, sub_two) if sub_one < sub_two else (sub_two, sub_one)
            link = db.scalar(
                select(SubmissionLink).where(
                    SubmissionLink.submission_a_id == pair[0], SubmissionLink.submission_b_id == pair[1]
                )
            )
            check("the correlation engine proposed a link between the related reports", link is not None)
            if link is not None:
                link_ids.append(link.id)
                check("the proposal clears the machine threshold", link.score >= settings.link_machine_threshold,
                      f"score={link.score:.3f} threshold={settings.link_machine_threshold}")
                check("the proposal is stored as a machine proposal, never auto-accepted",
                      link.status in ("candidate", "machine_matched"), link.status)
                check("the link carries the signals behind it", bool(link.signals) and "score" in link.signals)

        # ---- §13 verify dossier compilation ----
        print("\n[§13 verify dossier compilation]")
        with SessionLocal() as db:
            one = db.get(Submission, sub_one)
            two = db.get(Submission, sub_two)
            dossier_id = two.dossier_id if two else None
            check("both reports were compiled into one dossier",
                  dossier_id is not None and one is not None and one.dossier_id == dossier_id, str(dossier_id))
            check("the related report joined the existing dossier instead of creating a new one",
                  dossier_id == first_dossier_id
                  and (db.scalar(select(func.count()).select_from(Dossier)) or 0) == dossier_count_before,
                  f"{dossier_id} vs {first_dossier_id}, count={db.scalar(select(func.count()).select_from(Dossier))}/{dossier_count_before}")
            if dossier_id is not None:
                dossier_ids.append(dossier_id)
                members = db.scalar(
                    select(func.count()).select_from(Submission).where(Submission.dossier_id == dossier_id)
                ) or 0
                check("the dossier contains at least the two related reports", members >= 2, f"members={members}")

        if not dossier_ids:
            print("\n  cannot continue without a compiled dossier")
            return
        dossier = dossier_ids[0]

        # ---- §14-§20 the analyst workstation ----
        print("\n[§14 open the dossier as an authorised analyst]")
        if analyst_account is None or not settings.analyst_seed_password:
            skip("analyst lifecycle (dossier, chat, decisions, export)", "no analyst seed account configured")
            return
        officer = browser()
        login = officer.post(
            f"{ANALYST}/login",
            json={"username": settings.analyst_seed_username, "password": settings.analyst_seed_password},
        )
        check("an analyst signs in (officer session cookie set)", login.status_code == 200, f"{login.status_code}: {login.text[:160]}")
        if login.status_code != 200:
            return
        analyst_id = uuid.UUID(login.json()["id"])
        with SessionLocal() as db:
            session_ids += list(db.scalars(
                select(AnalystSession.id).where(AnalystSession.analyst_id == analyst_id)
                .order_by(AnalystSession.created_at.desc()).limit(1)
            ))

        opened = officer.get(f"{DOSSIERS}/{dossier}")
        check("the authorised analyst can open the dossier (200)", opened.status_code == 200, f"{opened.status_code}: {opened.text[:160]}")
        if opened.status_code == 200:
            check("the dossier detail lists its reports", len(opened.json()["submissions"]) >= 2,
                  str(len(opened.json().get("submissions", []))))

        print("\n[§15 inspect all evidence]")
        lab = officer.get(f"{DOSSIERS}/{dossier}/laboratory")
        check("the evidence laboratory opens (200)", lab.status_code == 200, f"{lab.status_code}: {lab.text[:160]}")
        if lab.status_code == 200:
            lab_data = lab.json()
            check("the laboratory lists observations", lab_data["counts"]["observations"] > 0, str(lab_data["counts"]))
            check("the laboratory lists claims", lab_data["counts"]["claims"] > 0, str(lab_data["counts"]))
            readable = 0
            for row in lab_data["evidence"]:
                response = officer.get(f"/api/v1/evidence/{row['id']}/content")
                if response.status_code == 200 and len(response.content) == row["size_bytes"]:
                    readable += 1
            check("every evidence item's original bytes are retrievable by the analyst",
                  readable == len(lab_data["evidence"]) and readable >= 1, f"{readable}/{len(lab_data['evidence'])}")

        print("\n[§16 ask the AI assistant a source-grounded question]")
        chat = officer.post(
            f"{DOSSIERS}/{dossier}/chat",
            json={"message": "What do the reports say about the vehicle at the customs yard?"},
        )
        check("the assistant answers (200)", chat.status_code == 200, f"{chat.status_code}: {chat.text[:160]}")
        sources: list = []
        validation: dict = {}
        if chat.status_code == 200:
            chat_data = chat.json()
            check("the assistant returns a non-empty answer", bool(chat_data["reply"].strip()))
            sources = chat_data.get("sources") or []
            check("the answer is grounded in retrieved passages", len(sources) >= 1, f"sources={len(sources)}")

            print("\n[§17 verify its citations]")
            validation = chat_data.get("citation_validation") or {}
            check("the assistant never fabricates a citation", validation.get("invalid") == [], str(validation.get("invalid")))
            check("the answer cites at least one retrieved passage", len(validation.get("citations") or []) >= 1,
                  str(validation.get("citations")))
            check("every citation resolves to a retrieved chunk", validation.get("all_valid") is True and not validation.get("uncited"))

        print("\n[§18 accept a proposed relationship]")
        decision = officer.post(
            f"{DOSSIERS}/{dossier}/links/{link_ids[0]}/decision",
            json={"decision": "accepted", "rationale": "Both reports share the identical image; treated as related by the analyst."},
        )
        check("the analyst can accept a proposed relationship (200)", decision.status_code == 200, f"{decision.status_code}: {decision.text[:160]}")
        if decision.status_code == 200:
            check("the link is recorded as accepted by the analyst",
                  decision.json()["status"] == "accepted" and decision.json()["decided_by"] == str(analyst_id))
            with SessionLocal() as db:
                stored = db.get(SubmissionLink, link_ids[0])
                check("the accepted decision is persisted on the link", stored is not None and stored.status == "accepted")

        print("\n[§19 verify the audit event]")
        with SessionLocal() as db:
            audit = db.scalar(
                select(AuditEvent).where(
                    AuditEvent.action == "analyst.link_decision",
                    AuditEvent.target_id == str(link_ids[0]),
                )
            )
            check("the relationship decision is written to the append-only audit log", audit is not None)
            if audit is not None:
                check("the audit event records the decision", (audit.details or {}).get("decision") == "accepted", str(audit.details))

        print("\n[§20 export the dossier briefing]")
        export = officer.get(f"{DOSSIERS}/{dossier}/export.pdf")
        check("the briefing exports as a PDF (200)", export.status_code == 200, f"{export.status_code}: {export.text[:160]}")
        if export.status_code == 200:
            pdf = export.content
            check("the export is real PDF bytes", pdf[:5] == b"%PDF-", f"head={pdf[:8]!r}")
            check("the export is a non-trivial document", len(pdf) > 1500, f"{len(pdf)} bytes")
            check("the export sets a PDF content type and download filename",
                  export.headers.get("content-type") == "application/pdf"
                  and "attachment" in (export.headers.get("content-disposition") or ""))

        # ---- §21 unauthorized access (least privilege) ----
        print("\n[§21 unauthorized access: least privilege]")
        if admin_account is not None and settings.admin_seed_password:
            admin = browser()
            admin_login = admin.post(
                f"{ANALYST}/login",
                json={"username": settings.admin_seed_username, "password": settings.admin_seed_password},
            )
            check("the administrator can sign in", admin_login.status_code == 200, str(admin_login.status_code))
            if admin_login.status_code == 200:
                admin_id = uuid.UUID(admin_login.json()["id"])
                with SessionLocal() as db:
                    session_ids += list(db.scalars(
                        select(AnalystSession.id).where(AnalystSession.analyst_id == admin_id)
                        .order_by(AnalystSession.created_at.desc()).limit(1)
                    ))
                check("an administrator is refused dossier evidence access (403)", admin.get(f"{DOSSIERS}/{dossier}").status_code == 403)
        else:
            skip("administrator least-privilege check", "no administrator seed account configured")

        # ---- §21 failures, retries and corrupted uploads ----
        print("\n[§21 failures, retries and corrupted uploads]")
        other = browser()
        other_email = f"e2e-unverified.{run_id}@portal-selftest.in"
        other_reg = other.post(
            f"{AUTH}/register",
            json={"email": other_email, "full_name": "Unverified Citizen", "password": PASSWORD, "accept_terms": True},
        )
        if other_reg.status_code == 201:
            citizen_ids.append(uuid.UUID(other_reg.json()["id"]))
        unverified_report = other.post(
            REPORTS,
            data={**report_one, "title": "Unverified citizen tip-line submission"},
            files=_multipart([("files", "note.txt", b"hello", "text/plain")]),
        )
        check("an unverified citizen can still submit a report (201)",
              unverified_report.status_code == 201, f"{unverified_report.status_code}: {unverified_report.text[:160]}")
        if unverified_report.status_code == 201:
            unverified_id = uuid.UUID(unverified_report.json()["id"])
            submission_ids.append(unverified_id)
            with SessionLocal() as db:
                unverified_row = db.get(Submission, unverified_id)
                vetting = (unverified_row.integrity or {}).get("source_vetting") if unverified_row else None
            check("the unverified submission is labelled unverified in its provenance",
                  vetting == "unverified", f"source_vetting={vetting!r}")

        before = portal.get(REPORTS).json()["total"]
        corrupt = portal.post(
            REPORTS,
            data={**report_one, "title": "Corrupted upload probe attempt"},
            files=_multipart([("files", "scene.png", make_pdf(), "image/png")]),  # PDF bytes declared as a PNG
        )
        check("a corrupted (mislabelled) upload is refused (422)", corrupt.status_code == 422, f"{corrupt.status_code}: {corrupt.text[:160]}")
        check("a refused upload leaves no report behind", portal.get(REPORTS).json()["total"] == before)

        retry = portal.post(
            REPORTS,
            data={
                "title": "Retry after a refused upload",
                "category": "other",
                "description": "A clean follow-up note that retries the submission after the earlier mislabelled upload was refused.",
                "incident_location": "Remote roadside checkpoint",
                "incident_at": INCIDENT_AT,
            },
            files=_multipart([("files", "note.txt", f"unique retry body {run_id}".encode(), "text/plain")]),
        )
        check("retrying with a valid file after the refusal succeeds (201)", retry.status_code == 201, f"{retry.status_code}: {retry.text[:160]}")
        if retry.status_code == 201:
            submission_ids.append(uuid.UUID(retry.json()["id"]))

        # Retry guarantee: the queue returns the same job for a repeated idempotency key.
        queue_obj = None
        client = jobs.get_client()
        if client is not None:
            queue_obj = jobs.JobQueue(client)
            queue_name = "verify-e2e"
            idem = f"verify-e2e:{run_id}"
            try:
                first = queue_obj.enqueue("ingest", {"submission_id": "probe"}, queue=queue_name, idempotency_key=idem)
                again = queue_obj.enqueue("ingest", {"submission_id": "probe"}, queue=queue_name, idempotency_key=idem)
                check("re-submitting the same ingest job returns the same job (idempotent retry)", first == again)
            finally:
                for jid in {first, again}:
                    queue_obj.r.delete(jobs._job_key(jid))
                queue_obj.r.delete(f"{jobs.PENDING_LIST}:{queue_name}")
                queue_obj.r.srem(jobs.QUEUES_SET, queue_name)
        else:
            skip("job idempotency check", "Redis is not reachable")

    finally:
        settings.jobs_backend = original_backend
        left_rows, left_objects = cleanup(citizen_ids, submission_ids, dossier_ids, link_ids, session_ids)
        print("\n[cleanup]")
        check("test rows removed from the database", left_rows == 0, f"rows left={left_rows}")
        check("test objects removed from object storage", left_objects == 0, f"objects left={left_objects}")


def main() -> int:
    print("Phase 8 §29 — end-to-end lifecycle verification\n")
    try:
        run(uuid.uuid4().hex[:10])
    except Exception as exc:  # never leave a silent crash
        traceback.print_exc()
        check("end-to-end run completed without crashing", False, repr(exc))
    print(f"\nRESULT: {PASS} passed, {FAIL} failed, {SKIP} skipped")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
