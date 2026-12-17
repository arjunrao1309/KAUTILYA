"""Unified observation helpers.

One place that knows how to build, persist and serialise a ``MediaObservation``
row, so every modality writes the *same* shape and the API/UI read it back the
same way. Every observation carries the original evidence SHA-256 and, when a
derivative (a thumbnail or an extracted frame) was stored, the object-storage
keys for those derivatives.
"""
from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.analysis import guardrails
from app.db.models import EvidenceItem, MediaObservation

CODE_PREFIX = "OBS"
PIPELINE_VERSION = "kautilya-multimodal-v1"


def make_code() -> str:
    return f"{CODE_PREFIX}-{uuid.uuid4().hex[:10].upper()}"


def add_observation(
    db: Session,
    evidence: EvidenceItem,
    *,
    modality: str,
    observation_type: str,
    observation_text: str,
    extraction_method: str,
    extraction_engine: str,
    confidence: float | None,
    is_synthetic: bool,
    timestamp_start: float | None = None,
    timestamp_end: float | None = None,
    page_number: int | None = None,
    derivative_keys: list[str] | None = None,
    data: dict | None = None,
) -> MediaObservation:
    """Create and stage one observation for the given evidence item.

    The attribution guardrail is applied here, at the single choke point every
    modality writes through, so no provider or template can smuggle an identity
    or guilt claim into the observation stream. The epistemic class and pipeline
    version are recorded so the UI and dossier always distinguish detection from
    interpretation and know which engine produced the reading.
    """
    safe_text, redacted = guardrails.scrub(observation_text)
    payload = dict(data or {})
    payload.setdefault("pipeline_version", PIPELINE_VERSION)
    payload.setdefault("epistemic_class", guardrails.classify_epistemic(observation_type))
    if redacted:
        payload["guardrail_redacted"] = True
    observation = MediaObservation(
        id=uuid.uuid4(),
        evidence_id=evidence.id,
        submission_id=evidence.submission_id,
        observation_code=make_code(),
        modality=modality,
        observation_type=observation_type,
        media_type=evidence.media_type,
        timestamp_start=timestamp_start,
        timestamp_end=timestamp_end,
        page_number=page_number,
        observation_text=safe_text[:8000],
        extraction_method=extraction_method,
        extraction_engine=extraction_engine,
        confidence=confidence,
        review_status="machine_generated",
        is_synthetic=is_synthetic,
        source_sha256=evidence.sha256,
        derivative_keys=derivative_keys or [],
        data=payload,
    )
    db.add(observation)
    return observation


def serialize(observation: MediaObservation) -> dict:
    """Shape an observation for the API."""
    return {
        "id": str(observation.id),
        "observation_code": observation.observation_code,
        "evidence_id": str(observation.evidence_id),
        "submission_id": str(observation.submission_id),
        "modality": observation.modality,
        "observation_type": observation.observation_type,
        "media_type": observation.media_type,
        "timestamp_start": observation.timestamp_start,
        "timestamp_end": observation.timestamp_end,
        "page_number": observation.page_number,
        "observation_text": observation.observation_text,
        "extraction_method": observation.extraction_method,
        "extraction_engine": observation.extraction_engine,
        "epistemic_class": (observation.data or {}).get("epistemic_class")
        or guardrails.classify_epistemic(observation.observation_type),
        "processing_version": (observation.data or {}).get("pipeline_version", PIPELINE_VERSION),
        "confidence": observation.confidence,
        "review_status": observation.review_status,
        "is_synthetic": observation.is_synthetic,
        "source_sha256": observation.source_sha256,
        "derivative_keys": list(observation.derivative_keys or []),
        "data": observation.data or {},
        "created_at": observation.created_at.isoformat() if observation.created_at else None,
    }


def citation_label(observation: MediaObservation, reference_code: str | None) -> str:
    """The strict citation token for an observation, e.g. ``[RPT-AB12 @ 00:42]``.

    Timestamped observations cite the second; paged documents cite the page; a
    whole-file observation cites the file itself.
    """
    ref = reference_code or observation.observation_code
    if observation.timestamp_start is not None:
        return f"[{ref} @ {_clock(observation.timestamp_start)}]"
    if observation.page_number is not None:
        return f"[{ref} p.{observation.page_number}]"
    return f"[{ref}]"


def _clock(seconds: float) -> str:
    total = int(seconds)
    return f"{total // 60:02d}:{total % 60:02d}"
