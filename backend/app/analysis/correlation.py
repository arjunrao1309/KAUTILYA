"""The correlation engine (the "meat grinder").

Every submission is compared against the others on several independent signals
— semantic content, named entities, place, time, category and shared files — and
those signals are combined into one weighted score. Pairs above a threshold are
recorded as candidate links, ready for analyst ratification.

Nothing here mutates evidence. It only writes *proposals* (link rows with scores
and the signals behind them) so a human always makes the final call.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.embeddings import cosine
from app.core.config import settings
from app.db.models import (
    AnalysisResult,
    Claim,
    ClaimEntity,
    Entity,
    EvidenceItem,
    Submission,
    SubmissionEmbedding,
    SubmissionLink,
)

# Signal weights. They must sum to 1.0.
WEIGHTS: dict[str, float] = {
    "semantic": 0.30,
    "entities": 0.25,
    "location": 0.20,
    "temporal": 0.10,
    "category": 0.10,
    "evidence": 0.05,
}
EVIDENCE_OVERLAP_FLOOR = 0.85
DISTANCE_DECAY_KM = 40.0

# How two reports are related by their attachments. A byte-identical file
# (same SHA-256) means the reports share a *source* — one is a copy of, or
# derived from, the other. That is a dependency, and it is explicitly NOT
# independent corroboration: two copies of the same photograph cannot confirm
# each other. Downstream consumers (dossier corroboration counts, Admiralty
# grading) must read this marker rather than treating any link as corroboration.
RELATIONSHIP_SHARED_SOURCE = "shared_source"
RELATIONSHIP_INDEPENDENT = "independent"


@dataclass
class SubmissionFeatures:
    submission_id: uuid.UUID
    doc_text: str = ""
    vector: list[float] = field(default_factory=list)
    category: str | None = None
    location: str | None = None
    jurisdiction: str | None = None
    incident_at: datetime | None = None
    entity_labels: set[str] = field(default_factory=set)
    place_points: list[tuple[float, float]] = field(default_factory=list)
    evidence_hashes: set[str] = field(default_factory=set)


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = a
    lat2, lon2 = b
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    h = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(h)))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def build_features(db: Session, submission: Submission) -> SubmissionFeatures:
    features = SubmissionFeatures(
        submission_id=submission.id,
        category=submission.category,
        location=submission.incident_location,
        jurisdiction=submission.jurisdiction,
        incident_at=submission.incident_at,
    )

    embedding = db.scalar(
        select(SubmissionEmbedding).where(SubmissionEmbedding.submission_id == submission.id)
    )
    if embedding is not None:
        features.doc_text = embedding.doc_text or ""
        features.vector = list(embedding.vector or [])

    rows = db.execute(
        select(Entity)
        .join(ClaimEntity, ClaimEntity.entity_id == Entity.id)
        .join(Claim, Claim.id == ClaimEntity.claim_id)
        .where(Claim.submission_id == submission.id)
    ).scalars()
    for entity in rows:
        features.entity_labels.add(entity.canonical_label.lower())
        attributes = entity.attributes or {}
        if entity.entity_type == "place" and "lat" in attributes and "lon" in attributes:
            features.place_points.append((float(attributes["lat"]), float(attributes["lon"])))

    hashes = db.scalars(
        select(EvidenceItem.sha256).where(EvidenceItem.submission_id == submission.id)
    ).all()
    features.evidence_hashes = set(hashes)
    return features


def _location_signal(a: SubmissionFeatures, b: SubmissionFeatures) -> float:
    best = 0.0
    for pa in a.place_points:
        for pb in b.place_points:
            distance = _haversine_km(pa, pb)
            best = max(best, math.exp(-distance / DISTANCE_DECAY_KM))
    if best > 0.0:
        return best
    if a.location and b.location:
        ta = set(a.location.lower().split())
        tb = set(b.location.lower().split())
        return _jaccard(ta, tb)
    return 0.0


def _temporal_signal(a: SubmissionFeatures, b: SubmissionFeatures) -> float:
    if a.incident_at is None or b.incident_at is None:
        return 0.0
    delta_hours = abs((a.incident_at - b.incident_at).total_seconds()) / 3600.0
    window = max(1.0, float(settings.correlation_time_window_hours))
    return math.exp(-delta_hours / window)


def _counter_evidence(
    a: SubmissionFeatures, b: SubmissionFeatures, signals: dict[str, float], shared_hashes: list[str],
) -> list[str]:
    notes: list[str] = []
    if shared_hashes:
        shown = ", ".join(f"{h[:12]}…" for h in shared_hashes[:3])
        notes.append(
            f"Both reports attach the identical file(s) (SHA-256 {shown}); they share a source and "
            "cannot corroborate one another."
        )
    entity_overlap = _jaccard(a.entity_labels, b.entity_labels)
    if entity_overlap >= 0.5 and signals["semantic"] < 0.25:
        notes.append("The same entities are named, but the two narratives describe different things.")
    if signals["location"] >= 0.7 and signals["category"] == 0.0:
        notes.append("Same location but a different category of incident was reported.")
    if signals["temporal"] >= 0.6 and signals["semantic"] < 0.2 and entity_overlap < 0.2:
        notes.append("Nearly simultaneous but otherwise unrelated reports — possible noise or diversion.")
    if a.category and b.category and a.category != b.category and entity_overlap >= 0.4:
        notes.append(f"Conflicting threat classification ('{a.category}' vs '{b.category}') for shared entities.")
    return notes


def score_pair(a: SubmissionFeatures, b: SubmissionFeatures, *, embedding_disabled: bool = False) -> tuple[float, dict, list[str]]:
    shared_hashes = sorted(a.evidence_hashes & b.evidence_hashes)
    shared_source = bool(shared_hashes)
    signals = {
        "semantic": 0.0 if embedding_disabled else max(0.0, cosine(a.vector, b.vector)),
        "entities": _jaccard(a.entity_labels, b.entity_labels),
        "location": _location_signal(a, b),
        "temporal": _temporal_signal(a, b),
        "category": 1.0 if (a.category and a.category == b.category) else 0.0,
        "evidence": 1.0 if shared_source else 0.0,
    }
    score = sum(WEIGHTS[key] * signals[key] for key in WEIGHTS)
    if shared_source:
        # A shared file is a real relationship worth surfacing, so it clears the
        # candidate floor — but it is recorded as a dependency, not corroboration.
        score = max(score, EVIDENCE_OVERLAP_FLOOR)
    relationship = RELATIONSHIP_SHARED_SOURCE if shared_source else RELATIONSHIP_INDEPENDENT
    counter = _counter_evidence(a, b, signals, shared_hashes)
    detail = {
        **{k: round(v, 4) for k, v in signals.items()},
        "score": round(score, 4),
        "relationship": relationship,
        "independent_corroboration": not shared_source,
        "shared_evidence_hashes": shared_hashes,
    }
    return score, detail, counter


def _canonical_pair(x: uuid.UUID, y: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    return (x, y) if x < y else (y, x)


def link_submission(db: Session, submission_id: uuid.UUID) -> list[SubmissionLink]:
    """Score one submission against every other processed submission and upsert links."""
    submission = db.get(Submission, submission_id)
    if submission is None:
        return []

    anchor = build_features(db, submission)
    horizon = None
    if anchor.incident_at is not None:
        horizon = anchor.incident_at - timedelta(hours=settings.correlation_time_window_hours)

    others = db.scalars(
        select(Submission).where(
            Submission.id != submission_id,
            Submission.status == "processed",
            Submission.channel != "open_source",
        )
    ).all()

    created: list[SubmissionLink] = []
    for other in others:
        if horizon is not None and other.incident_at is not None and other.incident_at < horizon:
            continue
        candidate = build_features(db, other)
        score, detail, counter = score_pair(anchor, candidate)
        if score < settings.link_candidate_threshold:
            continue

        a_id, b_id = _canonical_pair(submission_id, other.id)
        existing = db.scalar(
            select(SubmissionLink).where(
                SubmissionLink.submission_a_id == a_id,
                SubmissionLink.submission_b_id == b_id,
            )
        )
        status = "machine_matched" if score >= settings.link_machine_threshold else "candidate"

        if existing is not None:
            # Never overwrite a human decision.
            if existing.status in ("accepted", "rejected"):
                continue
            existing.score = score
            existing.signals = detail
            existing.counter_evidence = counter
            existing.status = status
            created.append(existing)
        else:
            link = SubmissionLink(
                id=uuid.uuid4(),
                submission_a_id=a_id,
                submission_b_id=b_id,
                score=score,
                signals=detail,
                counter_evidence=counter,
                status=status,
            )
            db.add(link)
            created.append(link)

    db.flush()
    return created


def detect_flooding(db: Session, submission: Submission) -> AnalysisResult | None:
    """Flag a burst of low-correlation reports around one place — an information-flooding attempt."""
    reference = submission.incident_at or submission.received_at or datetime.now(timezone.utc)
    window_start = reference - timedelta(minutes=settings.flood_window_minutes)
    where = [Submission.id != submission.id, Submission.received_at >= window_start]
    if submission.incident_location:
        where.append(Submission.incident_location == submission.incident_location)
    elif submission.jurisdiction:
        where.append(Submission.jurisdiction == submission.jurisdiction)
    else:
        return None

    recent = db.scalars(select(Submission).where(*where)).all()
    if len(recent) + 1 < settings.flood_burst_count:
        return None

    submissions = [submission, *recent]
    result = AnalysisResult(
        id=uuid.uuid4(),
        analysis_type="flood_detection",
        inputs={
            "location": submission.incident_location,
            "jurisdiction": submission.jurisdiction,
            "window_minutes": settings.flood_window_minutes,
            "count": len(submissions),
        },
        assumptions={"burst_threshold": settings.flood_burst_count},
        outputs={
            "submission_ids": [str(s.id) for s in submissions],
            "assessment": "A burst of reports arrived in a short window; verify for coordinated flooding.",
            "algorithmic": True,
            "review_status": "pending_human_review",
            "suppresses_reporting": False,
            "notice": (
                "Algorithmic anomaly alert — only the timing and place of reports are counted here. "
                "A burst is a prompt to look, not evidence of malice: it may be a genuine incident, "
                "routine reporting or a deliberate flood. No report is hidden or altered by this alert, "
                "and no dossier changes until a human reviews it."
            ),
        },
        rule_version="flood-v1",
        confidence=0.4,
        limitations="Frequency alone cannot distinguish genuine incidents from noise or a deliberate flood.",
    )
    db.add(result)
    db.flush()
    return result
