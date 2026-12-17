"""Contradiction management (Phase 3 §14).

The reconciliation engine (§13) says *that* two claims are inconsistent. This
module turns each inconsistency into a reviewable record that an analyst can
actually adjudicate, and it deliberately does **not** resolve anything:

* both originals are preserved verbatim — nothing is overwritten or deleted;
* supporting and contrary evidence for each side is attached;
* candidate alternative explanations are offered (both can be true under a
  different reading, one report may lean on the other, a detail may simply be
  unknown rather than contradicted);
* a *genuine* contradiction — two statements that cannot both be true — is
  kept distinct from *missing information* — a detail one report simply never
  addresses, which is a gap, not a conflict;
* every record carries an open question and a ``pending_human_review`` status.

Nothing here changes a dossier. The output is a proposal list for a human.
"""
from __future__ import annotations

import hashlib
import uuid

from sqlalchemy.orm import Session

from app.analysis.reconciliation import reconcile
from app.db.models import Submission

# A pair whose wording is this close but whose polarity differs is a genuine,
# directly-opposed contradiction rather than two reports talking past each other.
GENUINE_SIMILARITY = 0.62

_ALTERNATIVE_TEMPLATES = (
    "Both statements can hold if they describe different times, places or subjects.",
    "One report may derive from the other (shared source, file or URL) rather than being an independent account.",
    "One account may be mistaken, mistranslated or a transcription error rather than a deliberate falsehood.",
    "A detail may be missing from one report rather than contradicted by it (a gap, not a conflict).",
    "The reports may define the same term differently (e.g. a threshold, a boundary or a status label).",
)


def _contradiction_id(left_claim_id: str, right_claim_id: str) -> str:
    """Stable id so the same pair keeps the same identity across rebuilds."""
    digest = hashlib.sha256(f"{left_claim_id}|{right_claim_id}".encode("utf-8")).hexdigest()
    return f"ctr-{digest[:16]}"


def _alternative_explanations(conflict: dict) -> list[str]:
    """Offer plausible benign readings before the analyst concludes a conflict."""
    options: list[str] = []
    if conflict.get("source_dependency"):
        options.append(
            "The two reports share an underlying file (identical SHA-256), so they are one source "
            "repeated — the 'disagreement' may be internal to a single origin."
        )
    options.extend(_ALTERNATIVE_TEMPLATES)
    return options


def _classify(left: dict, right: dict, conflict: dict) -> tuple[str, bool]:
    """Return ``(kind, is_genuine)``.

    ``genuine`` — both statements assert opposite states of the same subject.
    ``missing_information`` — the pair differs, but one side simply omits the
    detail the other states, which is a gap rather than a contradiction.
    """
    overlap = float(conflict.get("term_overlap") or 0.0)
    similarity = float(conflict.get("similarity") or 0.0)
    subject_terms = int(conflict.get("shared_subject_terms") or 0)
    reason = (conflict.get("reason") or "").lower()
    opposed = "opposing statements" in reason or "negated where the other is asserted" in reason
    if opposed and (similarity >= GENUINE_SIMILARITY or overlap >= 0.34 or subject_terms >= 2):
        return "genuine_contradiction", True
    if similarity >= GENUINE_SIMILARITY:
        return "genuine_contradiction", True
    return "missing_information", False


def _unresolved_question(left: dict, right: dict) -> str:
    left_ref = left.get("reference_code") or left.get("submission_id", "")[:8]
    right_ref = right.get("reference_code") or right.get("submission_id", "")[:8]
    return (
        f"Which account is correct — [{left_ref}] \"{left.get('text', '')[:120]}\" "
        f"or [{right_ref}] \"{right.get('text', '')[:120]}\"? A reviewer must decide."
    )


def _side(claim: dict, role: str, dependency: bool) -> dict:
    return {
        "role": role,
        "claim_id": claim.get("claim_id"),
        "submission_id": claim.get("submission_id"),
        "reference_code": claim.get("reference_code"),
        "text": claim.get("text"),
        "category": claim.get("category"),
        "category_label": claim.get("category_label"),
        "source_modality": claim.get("source_modality"),
        "stated_certainty": claim.get("stated_certainty"),
        "shares_source": dependency,
    }


def build_contradictions(db: Session, submissions: list[Submission], recon: dict | None = None) -> list[dict]:
    """Return the structured, human-reviewable contradictions for a dossier.

    ``recon`` may be a pre-computed :func:`reconciliation.reconcile` result so a
    caller that already reconciliation-graded the dossier does not pay for the
    embeddings twice.
    """
    if len(submissions) < 2:
        return []
    result = recon if recon is not None else reconcile(db, submissions)
    records: list[dict] = []
    for conflict in result.get("conflicts", []):
        left = conflict["left"]
        right = conflict["right"]
        kind, genuine = _classify(left, right, conflict)
        dependency = bool(conflict.get("source_dependency"))
        records.append(
            {
                "id": _contradiction_id(left["claim_id"], right["claim_id"]),
                "kind": kind,
                "is_genuine": genuine,
                "status": "unresolved",
                "review_status": "pending_human_review",
                "reason": conflict.get("reason"),
                "similarity": conflict.get("similarity"),
                "term_overlap": conflict.get("term_overlap"),
                "source_dependency": dependency,
                "left": _side(left, "left", dependency),
                "right": _side(right, "right", dependency),
                "supporting_evidence": [
                    {"side": "left", "submission_id": left.get("submission_id"),
                     "reference_code": left.get("reference_code"), "text": left.get("text")},
                    {"side": "right", "submission_id": right.get("submission_id"),
                     "reference_code": right.get("reference_code"), "text": right.get("text")},
                ],
                "contrary_evidence": [
                    {"side": "left", "note": f"[{left.get('reference_code')}] {left.get('text', '')[:160]}"},
                    {"side": "right", "note": f"[{right.get('reference_code')}] {right.get('text', '')[:160]}"},
                ],
                "alternative_explanations": _alternative_explanations(conflict),
                "unresolved_question": _unresolved_question(left, right),
            }
        )
    records.sort(key=lambda row: (not row["is_genuine"], row["id"]))
    return records


def summarize(records: list[dict]) -> dict:
    """A short tally so a surface can show the state at a glance."""
    return {
        "total": len(records),
        "genuine": sum(1 for r in records if r["is_genuine"]),
        "missing_information": sum(1 for r in records if not r["is_genuine"]),
        "with_source_dependency": sum(1 for r in records if r["source_dependency"]),
        "pending_human_review": sum(1 for r in records if r["review_status"] == "pending_human_review"),
    }
