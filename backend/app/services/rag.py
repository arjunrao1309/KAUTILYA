"""Hybrid retrieval-augmented generation over a dossier (Phase 2).

A submission is split into retrievable chunks — the report body, each extracted
claim and each timestamped observation — and every chunk is embedded with the
active embedding back-end and mirrored into ChromaDB. Retrieval then combines a
**vector** pass (Chroma when reachable, otherwise exact cosine over the inline
vectors) with a **keyword** pass (BM25), so a query is answered from evidence
that is both semantically and lexically close.

Each chunk carries the identifiers needed for a *strict* citation — the report
reference code plus the second of a video or the page of a document — and the
citation token is generated here, not by the model, so a citation can never be
fabricated: the model is only ever handed tokens that exist.
"""
from __future__ import annotations

import math
import re
import uuid
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analysis.embeddings import active_model, cosine, embed, validate_dimension
from app.core.config import settings
from app.db.models import (
    Claim,
    EvidenceChunk,
    MediaObservation,
    Submission,
)
from app.services import vector_index

_TOKEN_RE = re.compile(r"[\w\u0900-\u097F]+", re.UNICODE)
MIN_CHUNK_CHARS = 12
MAX_CHUNK_CHARS = 1600


@dataclass
class Retrieval:
    chunk_id: uuid.UUID
    reference_code: str | None
    chunk_kind: str
    label: str | None
    text: str
    timestamp_start: float | None
    timestamp_end: float | None
    page_number: int | None
    is_synthetic: bool
    vector_score: float
    keyword_score: float
    score: float
    embedding_model: str = ""
    model_consistent: bool = True

    @property
    def citation(self) -> str:
        return citation_label(self.reference_code, self.timestamp_start, self.page_number)


def _clock(seconds: float) -> str:
    total = int(seconds)
    return f"{total // 60:02d}:{total % 60:02d}"


def citation_label(reference_code: str | None, timestamp_start: float | None, page_number: int | None, fallback: str | None = None) -> str:
    """The strict citation token, e.g. ``[RPT-AB12 @ 00:42]`` / ``[RPT-AB12 p.3]``."""
    ref = reference_code or fallback or "EVD"
    if timestamp_start is not None:
        return f"[{ref} @ {_clock(timestamp_start)}]"
    if page_number is not None:
        return f"[{ref} p.{page_number}]"
    return f"[{ref}]"


# ---- chunk construction ----------------------------------------------------
def _chunk_specs(db: Session, submission: Submission) -> list[dict]:
    """Everything about a submission that is worth retrieving."""
    specs: list[dict] = []
    base = {
        "submission_id": submission.id,
        "reference_code": submission.reference_code,
        "dossier_id": submission.dossier_id,
    }

    body = (submission.text_body or "").strip()
    header = " · ".join(part for part in [submission.title, submission.category, submission.incident_location] if part)
    report_text = f"{header}\n{body}".strip()
    if len(report_text) >= MIN_CHUNK_CHARS:
        specs.append({**base, "chunk_kind": "report", "label": "Report body", "text": report_text[:MAX_CHUNK_CHARS]})

    for claim in db.scalars(select(Claim).where(Claim.submission_id == submission.id)).all():
        text = (claim.text or "").strip()
        if len(text) < MIN_CHUNK_CHARS:
            continue
        specs.append(
            {
                **base,
                "chunk_kind": "claim",
                "source_ref": str(claim.id),
                "label": f"Claim ({claim.source_modality}, {claim.stated_certainty or 'unspecified'})",
                "text": text[:MAX_CHUNK_CHARS],
            }
        )

    observations = db.scalars(
        select(MediaObservation).where(MediaObservation.submission_id == submission.id)
    ).all()
    for observation in observations:
        text = (observation.observation_text or "").strip()
        if len(text) < MIN_CHUNK_CHARS:
            continue
        specs.append(
            {
                **base,
                "chunk_kind": "observation",
                "evidence_id": observation.evidence_id,
                "observation_id": observation.id,
                "source_ref": observation.observation_code,
                "label": f"{observation.observation_type} ({observation.modality})",
                "text": text[:MAX_CHUNK_CHARS],
                "timestamp_start": observation.timestamp_start,
                "timestamp_end": observation.timestamp_end,
                "page_number": observation.page_number,
                "is_synthetic": observation.is_synthetic,
            }
        )
    return specs


def index_submission(db: Session, submission: Submission) -> int:
    """(Re)build and index every retrievable chunk for one submission."""
    from app.db.models import EvidenceItem  # local import avoids a cycle at module load

    db.execute(delete(EvidenceChunk).where(EvidenceChunk.submission_id == submission.id))
    specs = _chunk_specs(db, submission)
    model = active_model()
    rows: list[EvidenceChunk] = []
    for spec in specs:
        vector = embed(spec["text"])
        # Never store a vector of the wrong length: a mismatched vector would be
        # incomparable, so it is dropped rather than silently indexed.
        if not validate_dimension(vector):
            vector = []
        row = EvidenceChunk(
            id=uuid.uuid4(),
            submission_id=spec["submission_id"],
            evidence_id=spec.get("evidence_id"),
            dossier_id=spec.get("dossier_id"),
            observation_id=spec.get("observation_id"),
            reference_code=spec.get("reference_code"),
            chunk_kind=spec["chunk_kind"],
            source_ref=spec.get("source_ref"),
            label=spec.get("label"),
            timestamp_start=spec.get("timestamp_start"),
            timestamp_end=spec.get("timestamp_end"),
            page_number=spec.get("page_number"),
            text=spec["text"],
            embedding_model=model,
            vector=vector,
            is_synthetic=bool(spec.get("is_synthetic", False)),
        )
        db.add(row)
        rows.append(row)
    db.flush()

    # Mirror into ChromaDB when it is reachable. Metadata must be flat scalars.
    if rows and vector_index.available():
        items = []
        for row in rows:
            metadata: dict = {
                "submission_id": str(row.submission_id),
                "chunk_kind": row.chunk_kind,
                "embedding_model": row.embedding_model,
            }
            if row.reference_code:
                metadata["reference_code"] = row.reference_code
            if row.evidence_id:
                metadata["evidence_id"] = str(row.evidence_id)
            if row.timestamp_start is not None:
                metadata["timestamp_start"] = float(row.timestamp_start)
            if row.page_number is not None:
                metadata["page_number"] = int(row.page_number)
            items.append(
                {
                    "id": str(row.id),
                    "embedding": list(row.vector or []),
                    "document": row.text,
                    "metadata": metadata,
                }
            )
        vector_index.upsert(items)
    return len(rows)


def index_submissions(db: Session, submission_ids: list[uuid.UUID]) -> int:
    total = 0
    for submission in db.scalars(select(Submission).where(Submission.id.in_(submission_ids or [uuid.uuid4()]))).all():
        total += index_submission(db, submission)
    db.flush()
    return total


def ensure_indexed(db: Session, submission_ids: list[uuid.UUID]) -> int:
    """Index any submission that has no chunks yet (e.g. ingested pre-Phase-2)."""
    ids = submission_ids or [uuid.uuid4()]
    have = {
        row
        for row in db.scalars(select(EvidenceChunk.submission_id).where(EvidenceChunk.submission_id.in_(ids))).all()
    }
    missing = [sid for sid in ids if sid not in have]
    if not missing:
        return 0
    return index_submissions(db, missing)


# ---- hybrid retrieval ------------------------------------------------------
def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


def _bm25(query_tokens: list[str], documents: list[list[str]]) -> list[float]:
    """Okapi BM25 over the candidate set, normalised to [0, 1]."""
    if not documents:
        return []
    n = len(documents)
    avg_len = sum(len(doc) for doc in documents) / max(1, n)
    df: Counter = Counter()
    for doc in documents:
        for token in set(doc):
            df[token] += 1
    k1, b = 1.5, 0.75
    scores: list[float] = []
    for doc in documents:
        tf = Counter(doc)
        length = len(doc) or 1
        score = 0.0
        for token in query_tokens:
            if token not in tf:
                continue
            idf = math.log(1 + (n - df[token] + 0.5) / (df[token] + 0.5))
            score += idf * (tf[token] * (k1 + 1)) / (tf[token] + k1 * (1 - b + b * length / max(1.0, avg_len)))
        scores.append(score)
    peak = max(scores) or 1.0
    return [value / peak for value in scores]


def hybrid_search(db: Session, submission_ids: list[uuid.UUID], query: str, k: int = 8) -> list[Retrieval]:
    """Return the ``k`` best chunks for ``query`` across the given submissions.

    Vectors are only compared against the *active* embedding model. A chunk
    indexed with a different model (e.g. the hash fallback before a neural model
    was installed) is still retrievable by keyword, but its stale vector is never
    silently compared with an incompatible one — it is marked
    ``model_consistent=False`` and scored on keyword evidence alone until it is
    re-indexed.
    """
    ids = submission_ids or [uuid.uuid4()]
    chunks = db.scalars(select(EvidenceChunk).where(EvidenceChunk.submission_id.in_(ids))).all()
    if not chunks:
        return []

    model = active_model()
    query_vector = embed(query)
    by_id = {str(chunk.id): chunk for chunk in chunks}
    compatible = {str(chunk.id) for chunk in chunks if chunk.embedding_model == model}

    # ---- vector pass ----
    vector_scores: dict[str, float] = {}
    if vector_index.available():
        hits = vector_index.query(
            query_vector, n_results=max(k * 3, 12), where={"submission_id": {"$in": [str(i) for i in ids]}}
        )
        for identifier, similarity in hits:
            # Ignore hits from a different embedding model: two vectors from
            # incompatible models are not comparable.
            if identifier in by_id and identifier in compatible:
                vector_scores[identifier] = similarity
    # Exact cosine back-fill for anything Chroma did not return (and for the
    # whole set when Chroma is down) — compatible chunks only.
    for chunk in chunks:
        key = str(chunk.id)
        if key in compatible and key not in vector_scores:
            vector_scores[key] = max(0.0, cosine(query_vector, list(chunk.vector or [])))

    # ---- keyword pass ----
    query_tokens = _tokens(query)
    documents = [_tokens(chunk.text) for chunk in chunks]
    keyword_scores = _bm25(query_tokens, documents)

    w_vector = settings.rag_vector_weight
    w_keyword = settings.rag_keyword_weight
    results: list[Retrieval] = []
    for index, chunk in enumerate(chunks):
        key = str(chunk.id)
        is_compatible = key in compatible
        vector_score = vector_scores.get(key, 0.0) if is_compatible else 0.0
        keyword_score = keyword_scores[index] if index < len(keyword_scores) else 0.0
        combined = w_vector * vector_score + w_keyword * keyword_score
        results.append(
            Retrieval(
                chunk_id=chunk.id,
                reference_code=chunk.reference_code,
                chunk_kind=chunk.chunk_kind,
                label=chunk.label,
                text=chunk.text,
                timestamp_start=chunk.timestamp_start,
                timestamp_end=chunk.timestamp_end,
                page_number=chunk.page_number,
                is_synthetic=chunk.is_synthetic,
                vector_score=round(vector_score, 4),
                keyword_score=round(keyword_score, 4),
                score=round(combined, 4),
                embedding_model=chunk.embedding_model,
                model_consistent=is_compatible,
            )
        )
    results.sort(key=lambda row: row.score, reverse=True)
    return results[:k]


def format_context(retrievals: list[Retrieval], *, limit: int = 12000) -> str:
    """Render retrieved chunks as citable material for a prompt."""
    blocks: list[str] = []
    for row in retrievals:
        origin = "machine observation" if row.chunk_kind == "observation" else row.chunk_kind
        synthetic = " (synthetic, offline-generated)" if row.is_synthetic else ""
        blocks.append(f"{row.citation} ({origin}{synthetic}) {row.text}")
    return "\n\n".join(blocks)[:limit]


def citation_tokens(retrievals: list[Retrieval]) -> list[str]:
    seen: list[str] = []
    for row in retrievals:
        if row.citation not in seen:
            seen.append(row.citation)
    return seen


# A strict citation token as the pipeline generates it: a bracketed reference
# code with an optional timestamp or page. Anything else the model emits is not
# a citation and must not be presented as one.
_CITATION_RE = re.compile(
    r"\[[A-Za-z0-9._\-/]+(?:\s+@\s+\d{1,2}:\d{2}(?::\d{2})?|\s+p\.\d+)?\]"
)


def validate_citations(answer: str, retrievals: list[Retrieval]) -> dict:
    """Check every citation in a generated answer against the retrieved chunks.

    The model is only ever handed the tokens in ``retrievals``. Any citation it
    produces that is *not* one of those tokens is fabricated and is reported as
    ``invalid`` so the surface can refuse to present it as grounded evidence.
    """
    allowed = list(citation_tokens(retrievals))
    allowed_set = set(allowed)
    found: list[str] = []
    for match in _CITATION_RE.finditer(answer or ""):
        token = match.group(0)
        if token not in found:
            found.append(token)
    valid = [token for token in found if token in allowed_set]
    invalid = [token for token in found if token not in allowed_set]
    uncited = not found
    return {
        "citations": found,
        "valid": valid,
        "invalid": invalid,
        "allowed": allowed,
        "all_valid": not invalid,
        "uncited": uncited,
        "note": (
            "The answer cites no retrieved passage."
            if uncited
            else (
                "Every citation resolves to a retrieved evidence chunk."
                if not invalid
                else f"{len(invalid)} citation(s) do not resolve to any retrieved chunk."
            )
        ),
    }


def index_status(db: Session, submission_ids: list[uuid.UUID] | None = None) -> dict:
    """Report how many chunks are indexed and how many use a stale model."""
    model = active_model()
    stmt = select(EvidenceChunk.embedding_model)
    if submission_ids:
        stmt = stmt.where(EvidenceChunk.submission_id.in_(submission_ids))
    rows = list(db.scalars(stmt).all())
    stale = sum(1 for row in rows if row != model)
    return {
        "active_model": model,
        "chunks": len(rows),
        "current_model_chunks": len(rows) - stale,
        "stale_model_chunks": stale,
        "needs_reindex": stale > 0,
    }


def reindex_stale(db: Session, submission_ids: list[uuid.UUID] | None = None) -> dict:
    """Re-embed every submission whose chunks were built with another model.

    Called after the embedding back-end changes (e.g. a neural model is
    installed) so retrieval never mixes incompatible vectors.
    """
    model = active_model()
    stmt = select(EvidenceChunk.submission_id).where(EvidenceChunk.embedding_model != model)
    if submission_ids:
        stmt = stmt.where(EvidenceChunk.submission_id.in_(submission_ids))
    stale_ids = sorted({row for row in db.scalars(stmt).all()})
    if not stale_ids:
        return {"active_model": model, "submissions_reindexed": 0, "chunks_indexed": 0}
    total = index_submissions(db, stale_ids)
    return {
        "active_model": model,
        "submissions_reindexed": len(stale_ids),
        "chunks_indexed": total,
    }
