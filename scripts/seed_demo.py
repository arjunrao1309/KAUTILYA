"""Load a demonstrable KAUTILYA corpus.

Creates a fully-verified demo citizen, then submits a set of reports through the
real ingestion pipeline. The reports are written so the correspondence engine
("the Grinder") has something to find:

* **cluster A** — three independent reports of an armed individual near
  Connaught Place, New Delhi. Near-identical wording, the same entities and the
  same category ⇒ they machine-match and fuse into one dossier.
* **cluster B** — three reports of men photographing buildings near the same
  place, a different category. They also fuse, into a *second* dossier, without
  being pulled into the first.
* **a flood burst** — eight low-quality, mutually unrelated reports from one
  jurisdiction, minutes apart. They share no place and no entities, so they do
  not correlate with one another; only their *volume* is the signal, and that is
  what trips the information-flooding detector.

Every report carries one evidence file so the object store and the evidence
index are exercised too.

Usage (infrastructure must be up and migrations applied):

    cd backend
    $env:PYTHONPATH = (Get-Location).Path
    ..\\.venv\\Scripts\\python.exe ..\\scripts\\seed_demo.py
    ..\\.venv\\Scripts\\python.exe ..\\scripts\\seed_demo.py --reset
"""
from __future__ import annotations

import argparse
import sys
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select

from app.db.models import (
    AnalysisResult,
    Citizen,
    CitizenVerification,
    Claim,
    ClaimEntity,
    DerivedArtefact,
    Dossier,
    DossierVersion,
    EntityRelationship,
    EvidenceItem,
    Submission,
    SubmissionEmbedding,
    SubmissionLink,
)
from app.db.session import SessionLocal
from app.security.audit import record_event
from app.security.passwords import hash_password
from app.services.ingestion import process_submission
from app.storage.media import kind_for_media_type
from app.storage.object_store import evidence_key, get_store

DEMO_EMAIL = "demo.citizen@kautilya.local"
DEMO_PASSWORD = "Kautilya#Demo#2026"
DEMO_NAME = "Demo Citizen"
SEED_MARKER = "seed_demo"

NOW = datetime.now(timezone.utc)


def _report(
    *,
    title: str,
    category: str,
    location: str | None,
    jurisdiction: str | None,
    incident_at: datetime,
    body: str,
    documents: list[tuple[str, str]],
) -> dict:
    return {
        "title": title,
        "category": category,
        "location": location,
        "jurisdiction": jurisdiction,
        "incident_at": incident_at,
        "body": body,
        "documents": documents,
    }


def demo_reports() -> list[dict]:
    connaught = "Connaught Place, New Delhi"
    cadre_note = (
        "Field note recorded from a portal submission. This file mirrors the narrative "
        "supplied by the reporting citizen; it contains no material beyond what was submitted."
    )

    cluster_a = [
        _report(
            title="Man with a gun near the outer circle",
            category="armed_individual",
            location=connaught,
            jurisdiction="New Delhi",
            incident_at=NOW - timedelta(hours=30),
            body=(
                "I saw a man holding a gun near the outer circle at Connaught Place in New Delhi. "
                "He was standing near the metro gate and watching the crowd. "
                "He put the gun inside his jacket when a police jeep passed."
            ),
            documents=[("witness-note-a1.txt", "text/plain")],
        ),
        _report(
            title="Armed man at the metro gate",
            category="armed_individual",
            location=connaught,
            jurisdiction="New Delhi",
            incident_at=NOW - timedelta(hours=29),
            body=(
                "I saw a man holding a gun near the outer circle at Connaught Place in New Delhi. "
                "He was standing near the metro gate and watching the crowd. "
                "He hid the gun inside his jacket when a police jeep passed."
            ),
            documents=[("witness-note-a2.txt", "text/plain")],
        ),
        _report(
            title="Pistol seen at the outer circle",
            category="armed_individual",
            location=connaught,
            jurisdiction="New Delhi",
            incident_at=NOW - timedelta(hours=28),
            body=(
                "I saw a man holding a gun near the outer circle at Connaught Place in New Delhi. "
                "He was standing near the metro gate and watching the crowd. "
                "He concealed the gun inside his jacket when a police jeep passed."
            ),
            documents=[("witness-note-a3.md", "text/markdown")],
        ),
    ]

    cluster_b = [
        _report(
            title="Men in black photographing buildings",
            category="hostile_reconnaissance",
            location=connaught,
            jurisdiction="New Delhi",
            incident_at=NOW - timedelta(hours=7),
            body=(
                "I saw two men in black photographing buildings near Connaught Place in New Delhi. "
                "They were recording the main building and taking photographs of the entry gate with a camera. "
                "They left in a car."
            ),
            documents=[("cctv-summary-b1.txt", "text/plain")],
        ),
        _report(
            title="Recording of buildings near the metro gate",
            category="hostile_reconnaissance",
            location=connaught,
            jurisdiction="New Delhi",
            incident_at=NOW - timedelta(hours=6, minutes=30),
            body=(
                "I saw two men in black photographing buildings near Connaught Place in New Delhi. "
                "They were recording the main building and taking photographs of the entry gate with a camera. "
                "They drove away in a car."
            ),
            documents=[("cctv-summary-b2.txt", "text/plain")],
        ),
        _report(
            title="Photographs taken of the entry gate",
            category="hostile_reconnaissance",
            location=connaught,
            jurisdiction="New Delhi",
            incident_at=NOW - timedelta(hours=6),
            body=(
                "I saw two men in black photographing buildings near Connaught Place in New Delhi. "
                "They were recording the main building and taking photographs of the entry gate with a camera. "
                "They departed in a car."
            ),
            documents=[("cctv-summary-b3.txt", "text/plain")],
        ),
    ]

    # A burst of mutually unrelated reports from one jurisdiction: the flooding
    # signal. None of them states a place, and each names a different thing, so
    # their pairwise correlation stays far below the link threshold — their
    # sheer number is the only thing the detector keys on.
    flood_specs = [
        ("suspicious_object", "Suitcase left by the bus shelter",
         "A grey suitcase has been lying beside the bus shelter since early "
         "morning. Nobody has come back for it and the owner is not known."),
        ("surveillance", "Drone hovering over the parking lot",
         "A small drone kept circling above the parking lot for almost an hour "
         "before it drifted away towards the open fields."),
        ("suspicious_vehicle", "Van standing with its engine running",
         "A white van has been standing with its engine running for a long "
         "while, and the driver never once stepped out."),
        ("cyber_threat", "Laptop open beside the free wifi booth",
         "A young man kept a laptop open beside the free wifi booth and "
         "appeared to be probing the network the cafes provide."),
        ("financing_activity", "Parcel handed over at the counter",
         "A sealed parcel was passed across the shop counter in a hurry and "
         "no bill was asked for or given."),
        ("extremist_propaganda", "Camera aimed at the bank entrance",
         "Someone stood across the road with a camera aimed steadily at the "
         "bank entrance and the guard on duty."),
        ("unusual_gathering", "Crowd waiting outside the closed shops",
         "A crowd of people waited outside the closed shops for a long time "
         "even though nothing had been arranged there."),
        ("suspicious_activity", "Stranger counting cash outside the stores",
         "A stranger stood outside the stores counting a thick bundle of cash "
         "and glancing around while doing it."),
    ]
    flood = [
        _report(
            title=title,
            category=category,
            location=None,
            jurisdiction="Panchkula",
            incident_at=NOW,
            body=body,
            documents=[(f"report-{index}.txt", "text/plain")],
        )
        for index, (category, title, body) in enumerate(flood_specs, start=1)
    ]

    for report in cluster_a + cluster_b + flood:
        report["_cadre_note"] = cadre_note
    return cluster_a + cluster_b + flood


def _ensure_citizen(db) -> Citizen:
    citizen = db.scalar(select(Citizen).where(Citizen.email == DEMO_EMAIL))
    if citizen is not None:
        if citizen.status != "active":
            citizen.status = "active"
            db.flush()
        return citizen

    citizen = Citizen(
        id=uuid.uuid4(),
        email=DEMO_EMAIL,
        full_name=DEMO_NAME,
        password_hash=hash_password(DEMO_PASSWORD),
        status="active",
        consent_version="v1",
        consented_at=NOW,
    )
    db.add(citizen)
    db.flush()

    for check_type in ("identity", "background"):
        db.add(
            CitizenVerification(
                id=uuid.uuid4(),
                citizen_id=citizen.id,
                check_type=check_type,
                provider="mock_v1",
                status="passed",
                id_last4="1234",
                provider_ref=f"SEED-{check_type.upper()}",
                attempts=1,
                completed_at=NOW,
                details={"mode": "mock", "seeded": True},
            )
        )
    db.flush()
    return citizen


def _reference_code() -> str:
    return f"KA-{NOW.year}-{uuid.uuid4().hex[:8].upper()}"


def _create_submission(db, citizen: Citizen, report: dict) -> Submission:
    submission = Submission(
        id=uuid.uuid4(),
        channel="portal",
        status="received",
        citizen_id=citizen.id,
        reference_code=_reference_code(),
        title=report["title"],
        category=report["category"],
        incident_at=report["incident_at"],
        incident_location=report["location"],
        jurisdiction=report["jurisdiction"],
        text_body=report["body"],
        classification="unclassified",
        integrity={"source": "seed_demo", "seed": SEED_MARKER, "submitted_by": str(citizen.id)},
    )
    db.add(submission)
    db.flush()

    store = get_store()
    for filename, content_type in report["documents"]:
        evidence_id = uuid.uuid4()
        key = evidence_key(submission.id, evidence_id)
        payload = f"{report['_cadre_note']}\n\n{report['body']}\n".encode("utf-8")
        stored = store.put_bytes(key, payload, content_type)
        db.add(
            EvidenceItem(
                id=evidence_id,
                submission_id=submission.id,
                storage_key=stored.key,
                sha256=stored.sha256,
                media_type=content_type,
                size_bytes=stored.size_bytes,
                kind=kind_for_media_type(content_type),
                original_filename=filename,
                source_metadata={"uploader": "seed_demo"},
                retention_class="standard",
            )
        )
    db.flush()

    record_event(
        db,
        action="report.created",
        actor_service="seed_demo",
        target_type="submission",
        target_id=str(submission.id),
        purpose="demonstration corpus",
        details={
            "reference_code": submission.reference_code,
            "category": submission.category,
            "evidence_count": len(report["documents"]),
        },
    )
    db.commit()
    return submission


def reset_corpus(db) -> int:
    """Clear the report corpus (identity, sessions and the audit log are untouched)."""
    keys = list(db.scalars(select(EvidenceItem.storage_key)).all())
    # Children before parents, so no foreign key is ever violated.
    for model in (
        SubmissionLink,
        EntityRelationship,
        AnalysisResult,
        DossierVersion,
        Dossier,
        SubmissionEmbedding,
        DerivedArtefact,
        ClaimEntity,
        Claim,
        EvidenceItem,
        Submission,
    ):
        db.execute(delete(model))
    db.commit()

    store = get_store()
    removed = 0
    for key in keys:
        try:
            store.delete(key)
            removed += 1
        except Exception:  # already gone, or storage unreachable — the DB is clean regardless
            pass
    return removed


def _existing_reports(db) -> int:
    citizen = db.scalar(select(Citizen).where(Citizen.email == DEMO_EMAIL))
    if citizen is None:
        return 0
    return db.scalar(
        select(func.count()).select_from(Submission).where(Submission.citizen_id == citizen.id)
    ) or 0


def _print_summary(db) -> None:
    submissions = db.scalar(select(func.count()).select_from(Submission)) or 0
    evidence = db.scalar(select(func.count()).select_from(EvidenceItem)) or 0
    links = db.scalar(select(func.count()).select_from(SubmissionLink)) or 0
    alerts = db.scalar(
        select(func.count()).select_from(AnalysisResult).where(
            AnalysisResult.analysis_type == "flood_detection"
        )
    ) or 0

    print()
    print(f"  submissions : {submissions}")
    print(f"  evidence    : {evidence}")
    print(f"  links       : {links}")
    print(f"  flood alerts: {alerts}")
    print()
    print("  dossiers (unified reports):")
    dossiers = db.scalars(select(Dossier).order_by(Dossier.created_at)).all()
    if not dossiers:
        print("    (none — reports did not reach the machine-match threshold)")
    for dossier in dossiers:
        latest = db.scalar(
            select(DossierVersion)
            .where(DossierVersion.dossier_id == dossier.id)
            .order_by(DossierVersion.version.desc())
            .limit(1)
        )
        content = (latest.content if latest else None) or {}
        counts = content.get("counts", {})
        print(f"    · {dossier.title} — {counts.get('submissions', '?')} reports, version {dossier.version}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load a demonstrable KAUTILYA corpus.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="clear the existing report corpus before seeding (identity and audit log are kept)",
    )
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        if args.reset:
            removed = reset_corpus(db)
            print(f"Reset the corpus ({removed} stored evidence object(s) removed).")
        elif _existing_reports(db) > 0:
            print(
                "The demonstration corpus is already loaded. "
                "Re-run with --reset for a clean corpus, or leave it as is."
            )
            _print_summary(db)
            return 0

        get_store().ensure_bucket()
        citizen = _ensure_citizen(db)
        db.commit()

        results = []
        for report in demo_reports():
            submission = _create_submission(db, citizen, report)
            outcome = process_submission(db, submission.id)
            results.append((report, outcome))
            flag = "ok " if outcome.get("ok") else "ERR"
            print(
                f"  [{flag}] {report['title'][:46]:<46} "
                f"links={outcome.get('links', 0)} dossiers={outcome.get('dossiers', 0)}"
                f"{' flood' if outcome.get('flood_detected') else ''}"
            )

        failed = [r for r, outcome in results if not outcome.get("ok")]
        print()
        print(f"Seeded {len(results)} reports ({len(failed)} failed).")
        print(f"Demo citizen login : {DEMO_EMAIL} / {DEMO_PASSWORD}")
        _print_summary(db)

    return 0


if __name__ == "__main__":
    sys.exit(main())
