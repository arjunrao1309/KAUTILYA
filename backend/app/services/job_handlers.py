"""Real job handlers for the background workers (Phase 5 §20).

Each handler opens its own database session, does genuine work through the same
code path the synchronous request used to take, and reports progress. Nothing
here is a stub: the ``ingest`` handler *is* the multimodal pipeline, and the
other handlers (embed / reindex / cluster) are the individual pipeline stages
exposed as their own jobs so they can be re-run without re-processing a report.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.analysis import clustering
from app.analysis.embeddings import active_model, embed
from app.db.models import EvidenceItem, Submission, SubmissionEmbedding
from app.db.session import SessionLocal
from app.services import jobs, rag
from app.services.ingestion import build_doc_text, enrich_evidence, process_submission

MIN_TEXT_CHARS = 3


def _as_uuid(value: str) -> uuid.UUID:
    return uuid.UUID(str(value))


def handle_ingest(ctx: jobs.JobContext, payload: dict) -> dict:
    """Run the full ingestion pipeline for one submission, stage by stage."""
    submission_id = _as_uuid(payload["submission_id"])
    ctx.progress(1, "starting")
    with SessionLocal() as db:
        submission = db.get(Submission, submission_id)
        if submission is None:
            return {"ok": False, "reason": "submission_not_found"}

        def progress(pct: int, message: str) -> None:
            ctx.check_cancelled()
            ctx.progress(pct, message)

        result = process_submission(db, submission_id, progress=progress)
        if not result.get("ok"):
            raise RuntimeError(result.get("reason") or result.get("detail") or "ingestion failed")
        return result


def handle_embed(ctx: jobs.JobContext, payload: dict) -> dict:
    """Recompute (and store) one submission's correlation embedding."""
    submission_id = _as_uuid(payload["submission_id"])
    ctx.progress(10, "assembling text")
    with SessionLocal() as db:
        submission = db.get(Submission, submission_id)
        if submission is None:
            return {"ok": False, "reason": "submission_not_found"}
        enrichment = enrich_evidence(db, submission)
        evidence = db.scalars(
            select(EvidenceItem).where(EvidenceItem.submission_id == submission.id)
        ).all()
        doc_text = build_doc_text(submission, evidence, enrichment)

        ctx.check_cancelled()
        ctx.progress(60, "embedding")
        vector = embed(doc_text) if len(doc_text) >= MIN_TEXT_CHARS else []

        row = db.scalar(
            select(SubmissionEmbedding).where(SubmissionEmbedding.submission_id == submission.id)
        )
        if row is None:
            row = SubmissionEmbedding(
                id=uuid.uuid4(),
                submission_id=submission.id,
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
        db.commit()
        ctx.progress(100, "done")
        return {"ok": True, "submission_id": str(submission.id), "dim": len(vector), "model": active_model()}


def handle_reindex(ctx: jobs.JobContext, payload: dict) -> dict:
    """(Re)build the retrievable chunk index / vector mirror for submissions."""
    ids = [_as_uuid(value) for value in payload.get("submission_ids", [])]
    if payload.get("submission_id"):
        ids.append(_as_uuid(payload["submission_id"]))
    if not ids:
        raise ValueError("reindex requires submission_id or submission_ids")

    ctx.progress(10, "indexing")
    with SessionLocal() as db:
        total = 0
        for index, submission_id in enumerate(ids):
            ctx.check_cancelled()
            submission = db.get(Submission, submission_id)
            if submission is None:
                continue
            total += rag.index_submission(db, submission)
            ctx.progress(10 + int(85 * (index + 1) / len(ids)), f"indexed {index + 1}/{len(ids)}")
        db.commit()
        ctx.progress(100, "done")
        return {"ok": True, "chunks_indexed": total, "submissions": len(ids)}


def handle_cluster(ctx: jobs.JobContext, payload: dict) -> dict:
    """Regroup the connected component(s) around the given submissions."""
    ids = [_as_uuid(value) for value in payload.get("submission_ids", [])]
    ctx.progress(20, "clustering")
    with SessionLocal() as db:
        ctx.check_cancelled()
        dossiers = clustering.rebuild_dossiers(db, submission_ids=ids or None)
        db.commit()
        ctx.progress(100, "done")
        return {"ok": True, "dossiers": len(dossiers)}


def install() -> None:
    """Register every handler exactly once (safe to call repeatedly)."""
    jobs.register("ingest", handle_ingest)
    jobs.register("embed", handle_embed)
    jobs.register("reindex", handle_reindex)
    jobs.register("cluster", handle_cluster)


install()
