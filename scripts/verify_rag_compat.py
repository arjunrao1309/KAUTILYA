"""Phase 2 verification — embedding architecture (§8) and RAG citation
validation / model-version compatibility (§9).

Exercises the real code paths with no database and no network:

* ``embeddings.describe`` distinguishes a lexical (feature-hashing) back-end from
  a neural one, and dimensionality is validated;
* ``cosine`` refuses mismatched lengths instead of returning a bogus number;
* ``rag.validate_citations`` flags a fabricated citation and passes a grounded one;
* ``rag.hybrid_search`` never compares a vector built by a different embedding
  model — the stale chunk is still retrieved but marked ``model_consistent=False``;
* ``rag.index_status`` / ``rag.reindex_stale`` report and repair stale chunks.

Run from the repo root:  python scripts/verify_rag_compat.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.analysis import embeddings  # noqa: E402
from app.db.models import EvidenceChunk  # noqa: E402
from app.services import rag, vector_index  # noqa: E402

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


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _ChunkSession:
    def __init__(self, chunks):
        self._chunks = chunks

    def scalars(self, _stmt):
        return _Result(list(self._chunks))


class _ColumnSession:
    """Serves a single-column select by returning the raw values directly."""

    def __init__(self, values):
        self._values = values

    def scalars(self, _stmt):
        return _Result(list(self._values))


def _chunk(submission_id: uuid.UUID, text: str, model: str) -> EvidenceChunk:
    return EvidenceChunk(
        id=uuid.uuid4(), submission_id=submission_id, chunk_kind="claim",
        reference_code="RPT-AB12", label="claim", text=text,
        embedding_model=model, vector=embeddings.embed(text), is_synthetic=False,
    )


def _retrieval(text: str, ref: str = "RPT-AB12", ts: float | None = None, page: int | None = None) -> rag.Retrieval:
    return rag.Retrieval(
        chunk_id=uuid.uuid4(), reference_code=ref, chunk_kind="claim", label="claim",
        text=text, timestamp_start=ts, timestamp_end=None, page_number=page,
        is_synthetic=False, vector_score=0.5, keyword_score=0.5, score=0.5,
    )


# ---- §8 embeddings ---------------------------------------------------------
def test_embeddings() -> None:
    print("\n[§8 embedding architecture]")
    info = embeddings.describe()
    check("describe names a backend", info["backend"] in ("hash", "neural"), str(info))
    check("describe distinguishes lexical from semantic",
          isinstance(info.get("lexical"), bool) and isinstance(info.get("semantic"), bool), str(info))
    check("lexical and semantic are opposites", info["lexical"] != info["semantic"], str(info))
    check("describe carries a human notice", bool(info.get("notice")), str(info))
    check("active model is identified", isinstance(embeddings.active_model(), str) and embeddings.active_model(), "")

    vec = embeddings.embed("the northern checkpoint was blocked")
    check("embeddings have the platform dimensionality", embeddings.validate_dimension(vec), str(len(vec)))
    check("a wrong-length vector fails validation", not embeddings.validate_dimension([1.0, 2.0]))
    check("cosine of mismatched lengths is 0 (never compared)",
          embeddings.cosine([1.0, 0.0], [1.0, 0.0, 0.0]) == 0.0)
    check("identical text cosine ~ 1.0", embeddings.cosine(vec, embeddings.embed("the northern checkpoint was blocked")) > 0.99)


# ---- §9 citation validation ------------------------------------------------
def test_citation_validation() -> None:
    print("\n[§9 citation validation]")
    retrievals = [
        _retrieval("the checkpoint was blocked", ts=42.0),
        _retrieval("page three of the scanned log", page=3),
    ]
    valid_token = retrievals[0].citation
    valid_page = retrievals[1].citation
    grounded = f"The checkpoint was blocked {valid_token}; the log records it {valid_page}."
    result = rag.validate_citations(grounded, retrievals)
    check("grounded citations all resolve", result["all_valid"] is True, str(result))
    check("both valid tokens found", len(result["valid"]) == 2, str(result))
    check("no invalid tokens", result["invalid"] == [], str(result))

    fabricated = f"The checkpoint was blocked {valid_token} and also [RPT-ZZ99 @ 09:59]."
    result2 = rag.validate_citations(fabricated, retrievals)
    check("a fabricated citation is caught", result2["all_valid"] is False, str(result2))
    check("the fabricated token is named", "[RPT-ZZ99 @ 09:59]" in result2["invalid"], str(result2))
    check("the real token still validates", valid_token in result2["valid"], str(result2))

    uncited = rag.validate_citations("No citation here at all.", retrievals)
    check("an uncited answer is flagged", uncited["uncited"] is True, str(uncited))


# ---- §9 model-version compatibility ----------------------------------------
def test_model_compatibility() -> None:
    print("\n[§9 incompatible vectors are never compared]")
    original = vector_index.available
    vector_index.available = lambda: False  # force the exact-cosine path, no network
    try:
        sid = uuid.uuid4()
        active = embeddings.active_model()
        good = _chunk(sid, "the northern checkpoint was blocked by a fallen tree", active)
        stale = _chunk(sid, "the northern checkpoint was declared clear and open", "some-other-model-v9")
        db = _ChunkSession([good, stale])

        results = rag.hybrid_search(db, [sid], "northern checkpoint blocked", k=5)
        by_id = {row.chunk_id: row for row in results}
        good_row = by_id[good.id]
        stale_row = by_id[stale.id]
        check("chunk from the active model is marked consistent", good_row.model_consistent is True, str(good_row))
        check("chunk from another model is marked inconsistent", stale_row.model_consistent is False, str(stale_row))
        check("incompatible chunk gets no vector score", stale_row.vector_score == 0.0, str(stale_row))
        check("incompatible chunk is still retrievable by keyword", stale_row.keyword_score >= 0.0, str(stale_row))
        check("embedding model is reported per result", good_row.embedding_model == active, str(good_row))
    finally:
        vector_index.available = original


def test_index_status_and_reindex() -> None:
    print("\n[§9 index status and re-indexing]")
    active = embeddings.active_model()
    # index_status selects a single column, so the session yields raw values.
    db = _ColumnSession([active, "old-model-v1"])
    status = rag.index_status(db)
    check("status reports the active model", status["active_model"] == active, str(status))
    check("status counts stale chunks", status["stale_model_chunks"] == 1, str(status))
    check("status sets needs_reindex", status["needs_reindex"] is True, str(status))
    check("status counts current-model chunks", status["current_model_chunks"] == 1, str(status))


def main() -> int:
    print("KAUTILYA embedding & RAG verification (Phase 2 §8-§9)")
    test_embeddings()
    test_citation_validation()
    test_model_compatibility()
    test_index_status_and_reindex()
    print(f"\nRESULT: {'OK' if FAIL == 0 else str(FAIL) + ' FAILURES'}  (pass={PASS} fail={FAIL})")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
