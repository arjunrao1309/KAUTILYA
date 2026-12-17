"""Claim-level reconciliation (Phase 3 §13).

Correlation happens at the *report* level; this module works one level down, at
the level of the individual claim. It compares every claim in a dossier against
every other claim and classifies each pair as one of:

* **repeat** — the same information stated twice (a copy/rumour, not a new
  witness). Paired with a shared-file check this also flags a *source dependency*.
* **agree** — two different statements that support one another.
* **conflict** — statements that cannot both be true (opposing polarity, e.g. a
  route "blocked" in one report and "clear" in the other).
* **complementary** — related statements that add detail without confirming or
  contradicting each other.

Everything produced here is a **proposal**. A machine-extracted claim is never
promoted to an established fact: the output records which claims agree, which
conflict and why, and hands that to the analyst to review. The classification is
explicitly heuristic (lexical polarity plus embedding similarity), and each row
carries the reason so the judgement can be challenged.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.embeddings import cosine, embed
from app.analysis.gazetteer import CATEGORY_LABELS
from app.db.models import Claim, EvidenceItem, Submission

# Similarity thresholds. Deliberately conservative so the engine under-claims:
# it would rather leave a pair unclassified than invent agreement.
REPEAT_SIMILARITY = 0.92
AGREE_SIMILARITY = 0.72
RELATED_SIMILARITY = 0.55
ENTITY_OVERLAP_FLOOR = 0.34

_NEGATION_CUES = (
    " no ", " not ", " never ", " denied", " denies", " absent", " did not",
    " was not", " is not", " without", " failed to", " cannot", " unsuccessful",
)
# Pairs of terms that describe opposite states of the same thing.
_OPPOSITES: tuple[tuple[str, str], ...] = (
    ("blocked", "clear"), ("blocked", "open"), ("closed", "open"),
    ("present", "absent"), ("confirmed", "denied"), ("increased", "decreased"),
    ("delayed", "on time"), ("halted", "moving"), ("detonated", "defused"),
    ("arrived", "did not arrive"), ("damaged", "intact"), ("injured", "unhurt"),
)
_WORD_RE = re.compile(r"[A-Za-z\u0900-\u097F][\w\u0900-\u097F'\-]*")
# Low-information words removed before judging whether two claims share a subject.
_STOPWORDS = frozenset({
    "a", "an", "the", "was", "is", "were", "are", "be", "been", "being", "of", "to",
    "in", "on", "at", "by", "and", "or", "for", "with", "that", "this", "it", "as",
    "from", "near", "into", "out", "up", "down", "over", "under", "than", "then",
    "there", "here", "had", "has", "have", "will", "would", "could", "should",
})
MAX_CLAIMS = 400


@dataclass
class _ClaimRow:
    claim_id: uuid.UUID
    submission_id: uuid.UUID
    reference_code: str | None
    text: str
    category: str | None
    modality: str
    certainty: str | None
    vector: list[float]


def _tokens(text: str) -> set[str]:
    return {token.lower() for token in _WORD_RE.findall(text or "")}


def _content_tokens(text: str) -> set[str]:
    return {token for token in _tokens(text) if token not in _STOPWORDS}


def _shared_content(a: _ClaimRow, b: _ClaimRow) -> int:
    """Number of shared *subject* words (stopwords removed)."""
    return len(_content_tokens(a.text) & _content_tokens(b.text))


def _entity_overlap(a: _ClaimRow, b: _ClaimRow) -> float:
    ta, tb = _tokens(a.text), _tokens(b.text)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _negated(text: str) -> bool:
    lowered = f" {text.lower()} "
    return any(cue in lowered for cue in _NEGATION_CUES)


def _opposing_terms(a: str, b: str) -> str | None:
    """Return a human phrase when the two texts assert opposite states."""
    la, lb = a.lower(), b.lower()
    for left, right in _OPPOSITES:
        if (left in la and right in lb) or (right in la and left in lb):
            return f"'{left}' vs '{right}'"
    return None


def _load_claims(db: Session, submissions: list[Submission]) -> list[_ClaimRow]:
    by_id = {s.id: s for s in submissions}
    rows = db.scalars(
        select(Claim).where(Claim.submission_id.in_(list(by_id) or [uuid.uuid4()]))
    ).all()
    out: list[_ClaimRow] = []
    for claim in rows[:MAX_CLAIMS]:
        text = (claim.text or "").strip()
        if len(text) < 8:
            continue
        submission = by_id.get(claim.submission_id)
        out.append(
            _ClaimRow(
                claim_id=claim.id,
                submission_id=claim.submission_id,
                reference_code=submission.reference_code if submission else None,
                text=text,
                category=submission.category if submission else None,
                modality=claim.source_modality,
                certainty=claim.stated_certainty,
                vector=embed(text),
            )
        )
    return out


def _hashes_by_submission(db: Session, submissions: list[Submission]) -> dict[uuid.UUID, set[str]]:
    items = db.scalars(
        select(EvidenceItem).where(EvidenceItem.submission_id.in_([s.id for s in submissions] or [uuid.uuid4()]))
    ).all()
    mapping: dict[uuid.UUID, set[str]] = {}
    for item in items:
        mapping.setdefault(item.submission_id, set()).add(item.sha256)
    return mapping


def _shared_file(a: _ClaimRow, b: _ClaimRow, hashes: dict[uuid.UUID, set[str]]) -> bool:
    if a.submission_id == b.submission_id:
        return False
    return bool(hashes.get(a.submission_id, set()) & hashes.get(b.submission_id, set()))


def _classify(a: _ClaimRow, b: _ClaimRow, similarity: float, overlap: float) -> tuple[str, str] | None:
    """Return ``(kind, reason)`` for a claim pair, or ``None`` if unrelated."""
    opposition = _opposing_terms(a.text, b.text)
    polarity_flip = _negated(a.text) != _negated(b.text)
    subject_words = _shared_content(a, b)
    # Two statements asserting opposite states of the *same subject* are a
    # contradiction even when few words are shared ("...was blocked" vs
    # "...is clear"): the lexicon match plus a shared subject is the signal.
    same_subject = subject_words >= 2 or overlap >= ENTITY_OVERLAP_FLOOR

    if similarity >= REPEAT_SIMILARITY and overlap >= ENTITY_OVERLAP_FLOOR:
        return "repeat", f"near-identical wording (similarity {similarity:.2f}) states the same information twice"
    if opposition and (same_subject or similarity >= RELATED_SIMILARITY):
        return "conflict", f"opposing statements about the same subject ({opposition})"
    if polarity_flip and same_subject and similarity >= RELATED_SIMILARITY:
        return "conflict", "one statement is negated where the other is asserted, on the same subject"
    if similarity >= AGREE_SIMILARITY or overlap >= 0.6:
        return "agree", f"consistent statements (similarity {similarity:.2f}, term overlap {overlap:.2f})"
    if similarity >= RELATED_SIMILARITY or overlap >= ENTITY_OVERLAP_FLOOR:
        return "complementary", f"related statements (similarity {similarity:.2f}) that add detail"
    return None


def reconcile(db: Session, submissions: list[Submission]) -> dict:
    """Compare every claim in the given submissions and return the reconciliation."""
    claims = _load_claims(db, submissions)
    base = {
        "claims": [_row_out(claim) for claim in claims],
        "agreements": [],
        "conflicts": [],
        "repeats": [],
        "dependency_pairs": [],
        "method": "claim-reconciliation-v1",
        "limitations": (
            "Agreement and conflict are inferred from wording and embedding similarity, not from "
            "verified fact. Every classification is a proposal for analyst review."
        ),
    }
    if len(claims) < 2:
        return base

    hashes = _hashes_by_submission(db, submissions)
    claims_by_id = {c.claim_id: c for c in claims}

    # Union-find over claims joined by agreement / repetition, so a run of
    # mutually-supporting claims collapses to one group rather than n^2 rows.
    parent = {c.claim_id: c.claim_id for c in claims}

    def find(x: uuid.UUID) -> uuid.UUID:
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    def union(x: uuid.UUID, y: uuid.UUID) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    conflicts: list[dict] = []
    dependency_pairs: list[dict] = []

    for i, a in enumerate(claims):
        for b in claims[i + 1:]:
            similarity = max(0.0, cosine(a.vector, b.vector))
            overlap = _entity_overlap(a, b)
            verdict = _classify(a, b, similarity, overlap)
            if verdict is None:
                continue
            kind, reason = verdict
            shared = _shared_file(a, b, hashes)
            if kind in ("agree", "repeat"):
                union(a.claim_id, b.claim_id)
            elif kind == "conflict":
                conflicts.append(
                    {
                        "kind": "conflict",
                        "left": _row_out(a),
                        "right": _row_out(b),
                        "reason": reason,
                        "similarity": round(similarity, 3),
                        "term_overlap": round(overlap, 3),
                        "shared_subject_terms": _shared_content(a, b),
                        "source_dependency": shared,
                    }
                )
            if shared:
                dependency_pairs.append(
                    {
                        "claims": [str(a.claim_id), str(b.claim_id)],
                        "references": [a.reference_code, b.reference_code],
                        "reason": "both claims come from reports that attach an identical file "
                                  "(same SHA-256); they are not independent statements",
                    }
                )

    groups: dict[uuid.UUID, list[uuid.UUID]] = {}
    for claim in claims:
        groups.setdefault(find(claim.claim_id), []).append(claim.claim_id)

    agreements: list[dict] = []
    repeats: list[dict] = []
    for members in groups.values():
        if len(members) < 2:
            continue
        member_rows = [claims_by_id[m] for m in members]
        references = sorted({row.reference_code for row in member_rows if row.reference_code})
        cross_report = len({row.submission_id for row in member_rows}) > 1
        identical = len({row.text.lower() for row in member_rows}) == 1
        entry = {
            "claims": [str(m) for m in members],
            "references": references,
            "cross_report": cross_report,
            "summary": member_rows[0].text[:200],
        }
        if identical:
            repeats.append({**entry, "reason": "the same wording appears in more than one claim"})
        else:
            agreements.append(entry)

    return {
        **base,
        "agreements": agreements,
        "conflicts": conflicts,
        "repeats": repeats,
        "dependency_pairs": dependency_pairs,
    }


def _row_out(claim: _ClaimRow) -> dict:
    return {
        "claim_id": str(claim.claim_id),
        "submission_id": str(claim.submission_id),
        "reference_code": claim.reference_code,
        "text": claim.text,
        "category": claim.category,
        "category_label": CATEGORY_LABELS.get(claim.category or "", claim.category),
        "source_modality": claim.modality,
        "stated_certainty": claim.certainty,
    }
