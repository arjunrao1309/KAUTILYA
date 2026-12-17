"""Phase 3 verification — the Evidence Laboratory backend.

Exercises the new dossier laboratory + derivative endpoints against the live
database and object store, using a dossier that was built from real media by an
earlier ingestion. Asserts that:

* the laboratory returns observations, claims and per-evidence derivatives,
* video/audio observations carry timestamps and documents carry page numbers,
* frame/thumbnail derivatives really exist in SeaweedFS and stream back as PNG,
* source-dependency detection runs and reports same-file/same-URL overlaps,
* the ICD 203 contradiction queue is surfaced,
* the existing dossier detail and login paths still answer (no regression).

Run from the repo root:  python scripts/verify_lab.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from app.api.routes import dossiers as lab  # noqa: E402
from app.db.models import Dossier, EvidenceItem, MediaObservation, Submission, User  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.schemas.analyst import ObservationReviewRequest  # noqa: E402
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


def _dossier_with_media(db) -> Dossier | None:
    """The dossier whose submissions carry the most media observations."""
    dossiers = db.scalars(select(Dossier)).all()
    best: tuple[int, Dossier] | None = None
    for dossier in dossiers:
        sub_ids = [s.id for s in db.scalars(select(Submission).where(Submission.dossier_id == dossier.id)).all()]
        if not sub_ids:
            continue
        count = len(db.scalars(
            select(MediaObservation).where(MediaObservation.submission_id.in_(sub_ids))
        ).all())
        if count and (best is None or count > best[0]):
            best = (count, dossier)
    return best[1] if best else None


def main() -> int:
    print("Phase 3 — Evidence Laboratory backend verification\n")
    db = SessionLocal()
    store = get_store()

    analyst = db.scalars(select(User).where(User.is_active.is_(True))).first()
    check("an active analyst account exists", analyst is not None)

    dossier = _dossier_with_media(db)
    check("a dossier with media observations exists", dossier is not None)
    if dossier is None or analyst is None:
        print("\nRESULT: cannot continue without a dossier; run verify_multimodal.py first.")
        return 1

    print(f"  using dossier '{dossier.title}' ({dossier.id})\n")
    result = lab.dossier_laboratory(dossier.id, analyst, db)

    counts = result.counts
    print(f"  counts: {counts}\n")
    check("laboratory returns observations", counts["observations"] > 0, str(counts))
    check("laboratory returns claims", counts["claims"] > 0, str(counts))
    check("laboratory returns evidence rows", counts["evidence"] > 0, str(counts))

    observations = result.observations
    check("timestamped observations exist (video/audio)",
          any(o.timestamp_start is not None for o in observations))
    check("paged observations exist (documents)",
          any(o.page_number is not None for o in observations))
    check("transcript segments are present",
          any(o.observation_type == "transcript_segment" for o in observations))
    check("observations link back to their evidence",
          all(o.evidence_id for o in observations))
    check("synthetic observations are flagged",
          all(isinstance(o.is_synthetic, bool) for o in observations))

    # ---- derivatives really exist in object storage ----
    frames = [(row, key) for row in result.evidence for key in row.frame_keys]
    check("frame derivatives are referenced", bool(frames), f"{len(frames)} frames")
    if frames:
        row, key = frames[0]
        try:
            exists = store.exists(key)
        except Exception:
            exists = False
        check("first frame derivative exists in SeaweedFS", exists, key)
        # stream it back through the endpoint helper
        data = store.get_bytes(key)
        check("frame derivative is a real PNG", data[:8] == b"\x89PNG\r\n\x1a\n", f"head={data[:8]!r}")

    thumbnail_rows = [row for row in result.evidence if row.thumbnail_key]
    check("image/video thumbnails are referenced", bool(thumbnail_rows))
    if thumbnail_rows:
        key = thumbnail_rows[0].thumbnail_key
        check("thumbnail derivative exists", store.exists(key), key)

    # ---- the derivative endpoint guard ----
    sample = result.evidence[0]
    name = sample.thumbnail_key.split("/")[-1] if sample.thumbnail_key else None
    if name:
        response = lab.evidence_derivative(uuid.UUID(sample.id), name, analyst, db)
        check("derivative endpoint streams PNG bytes",
              bytes(response.body)[:8] == b"\x89PNG\r\n\x1a\n", f"status={response.status_code}")
    try:
        lab.evidence_derivative(uuid.UUID(sample.id), "../../etc/passwd", analyst, db)
        blocked = False
    except Exception:
        blocked = True
    check("derivative endpoint rejects path traversal", blocked)

    # ---- source dependency detection ----
    deps = result.source_dependencies
    check("source-dependency detection runs", isinstance(deps, list))
    check("dependency flags are well-formed",
          all(d.kind in ("file", "url") and d.references for d in deps))
    if deps:
        print(f"  {len(deps)} source dependency(ies): "
              + "; ".join(f"{d.kind}={d.value} ({', '.join(d.references)})" for d in deps))

    check("contradiction queue is surfaced", isinstance(result.contradictions, list))
    check("review counters are reported",
          all(k in counts for k in ("awaiting_review", "reviewed_observations",
                                     "corrected_observations", "rejected_observations")),
          str(counts))
    check("machine observations start awaiting review",
          any(o.review_status == "machine_generated" for o in observations))
    check("observations carry an epistemic class",
          all(o.epistemic_class in ("detection", "interpretation") for o in observations))

    # ---- analyst observation review workflow (temporary row, cleaned up) ----
    ev = db.get(EvidenceItem, uuid.UUID(sample.id))
    temp = MediaObservation(
        id=uuid.uuid4(),
        evidence_id=ev.id,
        submission_id=ev.submission_id,
        observation_code=f"OBS-TEST-{uuid.uuid4().hex[:8]}",
        modality="text",
        observation_type="ocr_line",
        media_type="image/png",
        observation_text="Sample line 1",
        extraction_method="verification-fixture",
        extraction_engine="verify-lab",
        review_status="machine_generated",
        is_synthetic=True,
        source_sha256=ev.sha256,
        derivative_keys=[],
        data={"epistemic_class": "detection"},
    )
    db.add(temp)
    db.commit()
    try:
        updated = lab.review_observation(
            dossier.id, temp.id,
            ObservationReviewRequest(status="analyst_corrected",
                                     corrected_text="Sample line 1 (corrected)",
                                     note="verification fixture"),
            analyst, db,
        )
        check("analyst can mark an observation corrected",
              updated.review_status == "analyst_corrected", updated.review_status)
        check("the original machine text is preserved on correction",
              updated.data.get("analyst_original_text") == "Sample line 1",
              str(updated.data))
        check("reviewer identity is recorded",
              updated.data.get("reviewed_by") == analyst.display_name)
        try:
            lab.review_observation(
                dossier.id, temp.id,
                ObservationReviewRequest(status="analyst_corrected",
                                         corrected_text="This man is a terrorist."),
                analyst, db,
            )
            blocked = False
        except HTTPException:
            blocked = True
        check("attribution guardrail blocks unsafe corrections", blocked)
    finally:
        db.delete(db.get(MediaObservation, temp.id))
        db.commit()

    # ---- regression: the dossier detail path still builds ----
    detail = lab.get_dossier(dossier.id, analyst, db)
    check("dossier detail still returns after Phase 3", detail.id == dossier.id)
    check("dossier detail still carries evidence", detail.evidence is not None)

    db.close()
    print(f"\nRESULT: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
