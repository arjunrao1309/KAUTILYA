"""Grinder (Phase 3) verification — shared-evidence semantics (§11).

A byte-identical file on two reports means they share a *source*: one is a copy
of, or derived from, the other. That is a dependency, not independent
corroboration, and the platform must never present it as two accounts agreeing.

These checks are pure — no database is required. They exercise the real
``correlation.score_pair`` and ``admiralty.rate_dossier`` code paths.

Run from the repo root:  python scripts/verify_grinder.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import datetime as dt  # noqa: E402

from app.analysis import admiralty, correlation  # noqa: E402
from app.analysis.correlation import SubmissionFeatures, score_pair  # noqa: E402
from app.db.models import Submission, SubmissionLink  # noqa: E402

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


def _features(*, label: str, hashes: set[str], category: str = "sighting") -> SubmissionFeatures:
    return SubmissionFeatures(
        submission_id=uuid.uuid4(),
        doc_text=label,
        vector=[1.0, 0.0, 0.0],
        category=category,
        incident_at=dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc),
        entity_labels={"gate two"},
        evidence_hashes=hashes,
    )


def test_shared_source_is_not_corroboration() -> None:
    print("\n[§11 identical SHA-256 = shared source, not corroboration]")
    a = _features(label="first report", hashes={"SHA_" + "a" * 60})
    b = _features(label="identical copy", hashes={"SHA_" + "a" * 60})
    score, detail, counter = score_pair(a, b)
    check("relationship flagged shared_source", detail["relationship"] == correlation.RELATIONSHIP_SHARED_SOURCE, str(detail))
    check("independent_corroboration is False", detail["independent_corroboration"] is False, str(detail))
    check("evidence signal is 1.0", detail["evidence"] == 1.0, str(detail))
    check("score still meets the candidate floor", score >= correlation.EVIDENCE_OVERLAP_FLOOR, str(score))
    check("shared hashes recorded", detail["shared_evidence_hashes"] == ["SHA_" + "a" * 60], str(detail))
    check("counter-evidence warns they cannot corroborate",
          any("share a source" in note for note in counter), str(counter))

    c = _features(label="independent report", hashes={"SHA_" + "b" * 60})
    _, detail2, counter2 = score_pair(a, c)
    check("distinct files -> independent", detail2["relationship"] == correlation.RELATIONSHIP_INDEPENDENT, str(detail2))
    check("distinct files -> independent_corroboration True", detail2["independent_corroboration"] is True, str(detail2))
    check("no shared-source warning when files differ",
          not any("share a source" in note for note in counter2), str(counter2))


def test_admiralty_excludes_shared_source() -> None:
    print("\n[§11 Admiralty grading does not credit shared-source links]")
    now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)

    def submission(ref: str) -> Submission:
        return Submission(
            id=uuid.uuid4(), reference_code=ref, channel="portal",
            text_body="A witness reported a utility vehicle near the barrier.",
            integrity={}, created_at=now,
        )

    s1, s2, s3 = submission("RPT-1"), submission("RPT-2"), submission("RPT-3")
    # s1 --(shared file)--> s2 --(independent)--> s3
    a_id, b_id = sorted([s1.id, s2.id])
    link_shared = SubmissionLink(
        id=uuid.uuid4(), submission_a_id=a_id, submission_b_id=b_id, score=0.9,
        signals={"relationship": correlation.RELATIONSHIP_SHARED_SOURCE, "independent_corroboration": False},
        counter_evidence=["Both reports attach the identical file(s); they share a source."],
        status="machine_matched",
    )
    a_id, b_id = sorted([s2.id, s3.id])
    link_independent = SubmissionLink(
        id=uuid.uuid4(), submission_a_id=a_id, submission_b_id=b_id, score=0.8,
        signals={"relationship": correlation.RELATIONSHIP_INDEPENDENT, "independent_corroboration": True},
        counter_evidence=[], status="machine_matched",
    )
    ratings = {row["submission_id"]: row for row in admiralty.rate_dossier([s1, s2, s3], [link_shared, link_independent])}

    check("report joined only by a shared file is not upgraded (grade 3)",
          ratings[str(s1.id)]["information_grade"] == "3", str(ratings[str(s1.id)]))
    check("report joined by an independent link is upgraded (grade 2)",
          ratings[str(s3.id)]["information_grade"] == "2", str(ratings[str(s3.id)]))
    # s2 has both: shared-source is skipped, the one independent link counts.
    check("mixed report counts only the independent link (grade 2)",
          ratings[str(s2.id)]["information_grade"] == "2", str(ratings[str(s2.id)]))


def test_admiralty_uses_source_vetting() -> None:
    print("\n[§11 source reliability reflects recorded citizen vetting]")
    now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)

    def submission(ref: str, vetting: str | None) -> Submission:
        return Submission(
            id=uuid.uuid4(), reference_code=ref, channel="portal",
            text_body="A witness reported a utility vehicle near the barrier.",
            integrity=({"source_vetting": vetting} if vetting else {}),
            created_at=now,
        )

    expected = {
        "vetted": "B",
        "identified": "C",
        "unverified": "D",
        "flagged": "E",
        None: "C",
    }
    for vetting, grade in expected.items():
        sub = submission(f"RPT-{vetting}", vetting)
        actual, label = admiralty.grade_source(sub)
        check(f"vetting={vetting!r} -> source grade {grade}", actual == grade, f"{actual} {label}")
        if vetting:
            basis = admiralty.source_basis(sub)
            check(f"vetting={vetting!r} is explained in the source basis",
                  vetting in basis, basis)
    # Source grade is independent of information grade: an unverified report can
    # still earn a strong information grade through independent corroboration.
    unverified = submission("RPT-U", "unverified")
    info, _ = admiralty.grade_information(corroborating=2, contradicted=False, has_content=True)
    check("unverified source can still carry corroborated information", info in ("1", "2"), info)


def test_epistemic_and_guardrail_contract() -> None:
    print("\n[§16 observations separate detection from interpretation]")
    from app.analysis import guardrails

    check("OCR line is a detection", guardrails.classify_epistemic("ocr_line") == "detection")
    check("transcript segment is a detection",
          guardrails.classify_epistemic("transcript_segment") == "detection")
    check("frame caption is an interpretation",
          guardrails.classify_epistemic("frame_caption") == "interpretation")
    machine_types = [
        "container_probe", "scene_change", "transcript_segment", "ocr_line",
        "document_page", "document_text", "image_caption", "frame_caption",
    ]
    check("no machine reading is ever classed as identification",
          all(guardrails.classify_epistemic(t) != "identification" for t in machine_types))
    safe, redacted = guardrails.scrub("This man is a terrorist and should be arrested.")
    check("attribution language is redacted", redacted and "terrorist" not in safe.lower(), safe)
    clean, untouched = guardrails.scrub("Frame 3 shows a white van at 00:12.")
    check("descriptive observation passes untouched", clean == "Frame 3 shows a white van at 00:12." and not untouched)


def main() -> int:
    print("KAUTILYA grinder verification (Phase 3 §11)")
    test_shared_source_is_not_corroboration()
    test_admiralty_excludes_shared_source()
    test_admiralty_uses_source_vetting()
    test_epistemic_and_guardrail_contract()
    print(f"\nRESULT: {'OK' if FAIL == 0 else str(FAIL) + ' FAILURES'}  (pass={PASS} fail={FAIL})")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
