"""Phase 3 verification — claim-level reconciliation (§13) and contradiction
management (§14).

Two layers are exercised:

* the pure pair classifier (``reconciliation._classify``) — repeat, agree,
  conflict (opposing terms and polarity flip), complementary and unrelated;
* the end-to-end reconciliation over a synthetic dossier (a fake session feeds
  it in-memory ``Claim``/``EvidenceItem`` rows, so no database is required) and
  the structured contradiction records built from it.

Run from the repo root:  python scripts/verify_reconciliation.py
"""
from __future__ import annotations

import datetime as dt
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.analysis import contradictions as contradiction_engine  # noqa: E402
from app.analysis import reconciliation  # noqa: E402
from app.analysis.reconciliation import _ClaimRow, _classify, _negated, _opposing_terms  # noqa: E402
from app.db.models import Claim, EvidenceItem, Submission  # noqa: E402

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


# ---- synthetic in-memory data ---------------------------------------------
def _submission(ref: str, category: str) -> Submission:
    return Submission(
        id=uuid.uuid4(),
        reference_code=ref,
        channel="portal",
        text_body="synthetic",
        category=category,
        integrity={},
        created_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
    )


def _claim(submission: Submission, text: str) -> Claim:
    return Claim(
        id=uuid.uuid4(),
        submission_id=submission.id,
        text=text,
        claim_type="statement",
        source_modality="text",
        stated_certainty="asserted",
        extraction_version="test",
    )


def _evidence(submission: Submission, sha: str) -> EvidenceItem:
    return EvidenceItem(
        id=uuid.uuid4(),
        submission_id=submission.id,
        storage_key="k",
        sha256=sha,
        media_type="text/plain",
        size_bytes=1,
        original_filename="f.txt",
        kind="text",
    )


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeDB:
    """Serves the two sequential queries ``reconcile`` makes: claims then evidence."""

    def __init__(self, claims, evidence):
        self._queue = [_Result(claims), _Result(evidence)]

    def scalars(self, _stmt):
        return self._queue.pop(0)


def _row(text: str, ref: str = "RPT-1") -> _ClaimRow:
    return _ClaimRow(
        claim_id=uuid.uuid4(),
        submission_id=uuid.uuid4(),
        reference_code=ref,
        text=text,
        category="sighting",
        modality="text",
        certainty="asserted",
        vector=[],
    )


# ---- §13 pure classifier ---------------------------------------------------
def test_classifier() -> None:
    print("\n[§13 pair classification]")
    a = _row("The northern checkpoint was blocked by a fallen tree.")
    same = _row("The northern checkpoint was blocked by a fallen tree.", "RPT-2")
    kind, _ = _classify(a, same, similarity=0.99, overlap=1.0)
    check("identical wording -> repeat", kind == "repeat", kind)

    opposite = _row("The northern checkpoint is clear and traffic is moving.", "RPT-3")
    kind, reason = _classify(a, opposite, similarity=0.6, overlap=0.5)
    check("blocked vs clear -> conflict", kind == "conflict", f"{kind} {reason}")
    check("conflict reason names the opposition", "blocked" in reason and "clear" in reason, reason)

    asserted = _row("A white utility vehicle entered the north gate.", "RPT-4")
    negated = _row("A white utility vehicle did not enter the north gate.", "RPT-5")
    kind, reason = _classify(asserted, negated, similarity=0.9, overlap=0.9)
    check("polarity flip on same subject -> conflict", kind == "conflict", f"{kind} {reason}")

    agree_a = _row("A white utility vehicle was seen near the market.", "RPT-6")
    agree_b = _row("A white utility vehicle was observed near the market.", "RPT-7")
    kind, _ = _classify(agree_a, agree_b, similarity=0.8, overlap=0.6)
    check("consistent statements -> agree", kind == "agree", kind)

    related = _row("The engineer reported a fault at the substation.", "RPT-8")
    kind, _ = _classify(a, related, similarity=0.6, overlap=0.1)
    check("weakly related -> complementary", kind == "complementary", kind)

    unrelated = _row("Coastal weather was calm throughout the afternoon.", "RPT-9")
    check("unrelated -> None", _classify(a, unrelated, similarity=0.1, overlap=0.02) is None)

    check("negation detector sees 'did not'", _negated("the vehicle did not arrive"))
    check("opposing-term detector finds blocked/clear",
          _opposing_terms("gate blocked", "gate clear") is not None)


# ---- §13 end-to-end reconciliation ----------------------------------------
def _build_synthetic():
    s1 = _submission("RPT-AB12", "sighting")
    s2 = _submission("RPT-CD34", "movement")
    s3 = _submission("RPT-EF56", "sighting")

    c1 = _claim(s1, "The northern checkpoint was blocked by a fallen tree.")
    c2 = _claim(s3, "The northern checkpoint was blocked by a fallen tree.")  # identical copy
    c3 = _claim(s2, "The northern checkpoint is clear and traffic is moving.")  # opposing
    c4 = _claim(s2, "A white utility vehicle was seen near the market at noon.")  # unrelated

    shared = "SHA_" + "a" * 60
    claims = [c1, c2, c3, c4]
    evidence = [_evidence(s1, shared), _evidence(s2, shared), _evidence(s3, "SHA_" + "b" * 60)]
    return [s1, s2, s3], claims, evidence, shared


def test_reconcile_integration() -> None:
    print("\n[§13 end-to-end reconciliation over a synthetic dossier]")
    submissions, claims, evidence, shared = _build_synthetic()
    db = _FakeDB(claims, evidence)
    result = reconciliation.reconcile(db, submissions)

    check("method is labelled", result["method"] == "claim-reconciliation-v1", result["method"])
    check("all four claims loaded", len(result["claims"]) == 4, str(len(result["claims"])))
    check("identical cross-report claims -> a repeat group", len(result["repeats"]) == 1, str(result["repeats"]))
    check("repeat group is cross-report",
          result["repeats"] and result["repeats"][0]["cross_report"] is True, str(result["repeats"]))
    check("blocked vs clear surfaced as a conflict",
          any("blocked" in c["reason"] for c in result["conflicts"]), str(result["conflicts"]))
    check("the conflict is flagged as a source dependency",
          any(c["source_dependency"] for c in result["conflicts"]), str(result["conflicts"]))
    check("shared-file dependency pair recorded", len(result["dependency_pairs"]) >= 1, str(result["dependency_pairs"]))
    check("dependency pair references the two reports",
          bool(result["dependency_pairs"] and result["dependency_pairs"][0]["references"]),
          str(result["dependency_pairs"]))
    check("limitations state it is a proposal",
          "proposal" in result["limitations"].lower(), result["limitations"])


# ---- §14 contradiction management -----------------------------------------
def test_contradictions() -> None:
    print("\n[§14 structured contradiction records]")
    submissions, claims, evidence, _shared = _build_synthetic()
    db = _FakeDB(claims, evidence)
    recon = reconciliation.reconcile(db, submissions)
    records = contradiction_engine.build_contradictions(None, submissions, recon)

    check("a contradiction record was produced", len(records) >= 1, str(len(records)))
    record = records[0]
    check("record preserves the left original", bool(record["left"]["text"]), str(record))
    check("record preserves the right original", bool(record["right"]["text"]), str(record))
    check("status is unresolved", record["status"] == "unresolved", record["status"])
    check("queued for human review", record["review_status"] == "pending_human_review", record["review_status"])
    check("genuine contradiction identified (blocked vs clear)", record["is_genuine"] is True, str(record["kind"]))
    check("supporting evidence attached to both sides", len(record["supporting_evidence"]) == 2, str(record))
    check("contrary evidence attached to both sides", len(record["contrary_evidence"]) == 2, str(record))
    check("alternative explanations offered", len(record["alternative_explanations"]) >= 3, str(record))
    check("an open question is posed", record["unresolved_question"].endswith("must decide."), record["unresolved_question"])
    check("source dependency carried through", any(r["source_dependency"] for r in records), str(records))

    summary = contradiction_engine.summarize(records)
    check("summary counts the genuine contradictions", summary["genuine"] >= 1, str(summary))
    check("summary flags human review", summary["pending_human_review"] == summary["total"], str(summary))

    # A single-report dossier cannot contradict itself.
    single = _submission("RPT-SOLO", "sighting")
    check("one report -> no contradictions",
          contradiction_engine.build_contradictions(None, [single], {"conflicts": []}) == [])


def main() -> int:
    print("KAUTILYA reconciliation verification (Phase 3 §13-§14)")
    test_classifier()
    test_reconcile_integration()
    test_contradictions()
    print(f"\nRESULT: {'OK' if FAIL == 0 else str(FAIL) + ' FAILURES'}  (pass={PASS} fail={FAIL})")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
