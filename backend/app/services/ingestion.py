"""The ingestion pipeline: from a stored submission to a correlated dossier.

This is the single entry point every channel (portal, API, OSINT) goes through
after its evidence is on disk. It runs, in order:

1. media enrichment   — caption images, transcribe audio, read documents;
2. text assembly      — the submission body plus the enrichment text;
3. extraction         — claims and entities, LLM-assisted with a rule fallback;
4. embedding          — a stable vector stored against the submission;
5. correlation        — candidate links to every other processed report;
6. flooding check     — a burst of low-correlation reports around one place;
7. clustering         — regroup the connected component into a dossier.

Every step is written so a failure never destroys evidence: the submission is
kept and simply marked ``failed`` with the reason recorded.
"""
from __future__ import annotations

import traceback
import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis import clustering, correlation
from app.analysis.embeddings import active_model, embed
from app.db.models import EvidenceItem, MediaObservation, Submission, SubmissionEmbedding
from app.services import extraction, media, multimodal, rag
from app.storage.media import kind_for_media_type
from app.storage.object_store import get_store

MAX_DOC_CHARS = 20000
MIN_TEXT_CHARS = 3

# A progress callback receives a percentage (0-100) and a short human message.
ProgressFn = Callable[[int, str], None]


def _report(progress: ProgressFn | None, pct: int, message: str) -> None:
    if progress is not None:
        progress(pct, message)


def build_doc_text(submission: Submission, evidence: list[EvidenceItem], enrichment: list[str]) -> str:
    """Compose the single string that is embedded and mined for claims."""
    parts: list[str] = []
    if submission.title:
        parts.append(submission.title)
    if submission.category:
        parts.append(f"Category: {submission.category}")
    if submission.incident_location:
        parts.append(f"Location: {submission.incident_location}")
    if submission.text_body:
        parts.append(submission.text_body)
    for item in evidence:
        if item.caption:
            parts.append(item.caption)
    parts.extend(enrichment)
    text = "\n".join(part.strip() for part in parts if part and part.strip())
    return text[:MAX_DOC_CHARS]


def _upsert_embedding(
    db: Session, submission_id: uuid.UUID, doc_text: str, vector: list[float]
) -> SubmissionEmbedding:
    row = db.scalar(
        select(SubmissionEmbedding).where(SubmissionEmbedding.submission_id == submission_id)
    )
    if row is None:
        row = SubmissionEmbedding(
            id=uuid.uuid4(),
            submission_id=submission_id,
            model=active_model(),
            dim=len(vector),
            doc_text=doc_text,
            vector=vector,
        )
        db.add(row)
    else:
        row.model = active_model()
        row.dim = len(vector)
        row.doc_text = doc_text
        row.vector = vector
    db.flush()
    return row


def enrich_evidence(db: Session, submission: Submission) -> list[str]:
    """Run media enrichment for every evidence item and return the text it produced."""
    store = get_store()
    evidence = db.scalars(
        select(EvidenceItem).where(EvidenceItem.submission_id == submission.id)
    ).all()
    enrichment: list[str] = []
    for item in evidence:
        # Evidence held under quarantine (a malware hit under the quarantine
        # policy) is never enriched or mined — its bytes stay sealed.
        if (item.source_metadata or {}).get("quarantined"):
            continue
        # A binary uploaded as 'other' but with a usable media type is re-classified so it
        # can still be enriched (an extension the browser did not recognise, say).
        if item.kind == "other":
            item.kind = kind_for_media_type(item.media_type)
        artefacts = media.derive(db, item, store)
        piece = media.enrichment_text(artefacts)
        if piece.strip():
            enrichment.append(piece.strip())
        # Fold in the unified multimodal observations created for this item.
        observations = db.scalars(
            select(MediaObservation).where(MediaObservation.evidence_id == item.id)
        ).all()
        observation_text = multimodal.enrichment_text(observations)
        if observation_text.strip():
            enrichment.append(observation_text.strip())
    return enrichment


def process_submission(
    db: Session, submission_id: uuid.UUID, progress: ProgressFn | None = None
) -> dict:
    """Run the full pipeline for one submission. Commits its own work at the end.

    ``progress`` is an optional ``(pct, message)`` callback so a background worker
    can surface stage-by-stage progress; the pipeline behaves identically without it.
    """
    submission = db.get(Submission, submission_id)
    if submission is None:
        return {"ok": False, "reason": "submission_not_found"}

    submission.status = "processing"
    db.flush()

    try:
        _report(progress, 5, "media enrichment")
        enrichment = enrich_evidence(db, submission)
        evidence = db.scalars(
            select(EvidenceItem).where(EvidenceItem.submission_id == submission.id)
        ).all()
        doc_text = build_doc_text(submission, evidence, enrichment)

        _report(progress, 40, "claim & entity extraction")
        extraction_result = extraction.extract(db, submission, doc_text)

        _report(progress, 60, "embedding")
        vector = embed(doc_text) if len(doc_text) >= MIN_TEXT_CHARS else []
        _upsert_embedding(db, submission.id, doc_text, vector)

        # Build the retrievable chunk index (report body, claims, observations)
        # and mirror it into ChromaDB when that service is reachable.
        _report(progress, 70, "RAG indexing")
        try:
            chunk_count = rag.index_submission(db, submission)
        except Exception:
            chunk_count = 0

        submission.status = "processed"
        integrity = dict(submission.integrity or {})
        integrity["pipeline"] = {
            "embedding_model": active_model(),
            "extraction": extraction_result,
            "enriched_evidence": len(enrichment),
            "chunks_indexed": chunk_count,
        }
        submission.integrity = integrity
        db.flush()

        _report(progress, 85, "correlation")
        links = correlation.link_submission(db, submission.id)
        flood = correlation.detect_flooding(db, submission)
        _report(progress, 95, "clustering")
        dossiers = clustering.rebuild_dossiers(db, submission_ids=[submission.id])

        db.commit()
        _report(progress, 100, "done")
        return {
            "ok": True,
            "submission_id": str(submission.id),
            "reference_code": submission.reference_code,
            "status": submission.status,
            "links": len(links),
            "dossiers": len(dossiers),
            "flood_detected": flood is not None,
            "extraction": extraction_result,
        }
    except Exception as exc:  # never lose the submission
        db.rollback()
        submission = db.get(Submission, submission_id)
        if submission is not None:
            submission.status = "failed"
            integrity = dict(submission.integrity or {})
            integrity["pipeline_error"] = {"type": type(exc).__name__, "detail": str(exc)[:400]}
            submission.integrity = integrity
            db.commit()
        return {
            "ok": False,
            "reason": "pipeline_error",
            "detail": str(exc)[:400],
            "trace": traceback.format_exc()[-800:],
        }
