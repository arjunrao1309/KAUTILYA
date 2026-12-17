"""Phase 2 verification — embeddings, hybrid RAG and multi-provider AI.

Builds a fresh submission with genuine sample media, runs the real ingestion
pipeline against the live Postgres + SeaweedFS + ChromaDB, and asserts that:

* the chunk index is built (report body, claims, timestamped observations),
* every chunk carries an embedding from the active back-end,
* ChromaDB holds the same chunks and answers a nearest-neighbour query,
* hybrid (vector + keyword) retrieval returns cited passages, including
  timestamp-linked ones for video,
* citations are strict and well-formed (``[REF @ MM:SS]`` / ``[REF p.N]``),
* the provider layer resolves to ``offline`` with no key, and a simulated cloud
  provider produces a fully-traced :class:`Generation` (provider, model, prompt
  version, latency, tokens),
* nothing in the existing chat/debrief path regressed.

Run from the repo root:  python scripts/verify_rag.py
"""
from __future__ import annotations

import hashlib
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.analysis import embeddings  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db.models import EvidenceChunk, EvidenceItem, Submission  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.llm import providers, llm  # noqa: E402
from app.services import ingestion, rag, vector_index  # noqa: E402
from app.services.probe import make_placeholder_png  # noqa: E402
from app.storage.object_store import get_store  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from verify_multimodal import make_mp4, make_pdf  # noqa: E402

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


def add_evidence(db, submission, store, filename, media_type, kind, data) -> EvidenceItem:
    sha = hashlib.sha256(data).hexdigest()
    evidence_id = uuid.uuid4()
    key = f"submissions/{submission.id}/{evidence_id}"
    store.put_bytes(key, data, media_type)
    item = EvidenceItem(
        id=evidence_id, submission_id=submission.id, storage_key=key, sha256=sha,
        media_type=media_type, size_bytes=len(data), original_filename=filename, kind=kind,
    )
    db.add(item)
    db.flush()
    return item


def test_provider_layer() -> None:
    print("\n-- provider abstraction --")
    inventory = providers.inventory()
    names = {row["name"] for row in inventory}
    check("provider inventory lists groq/gemini/ollama/offline", {"groq", "gemini", "ollama", "offline"} <= names)
    check("no key configured -> resolve() is None", providers.resolve() is None)
    check("llm reports offline provider", llm.provider == "offline", llm.provider)
    check("llm.available is False without a key", llm.available is False)

    raised = False
    try:
        llm.chat_traced([{"role": "user", "content": "hello"}])
    except Exception:
        raised = True
    check("chat_traced raises when offline", raised)

    # Simulate a configured cloud provider and prove the trace is populated.
    import httpx

    original_request = httpx.request
    original_provider = settings.llm_provider
    original_key = settings.groq_api_key

    class _FakeResponse:
        status_code = 200

        def json(self):
            return {
                "choices": [{"message": {"content": "MOCK GROQ REPLY"}}],
                "usage": {"prompt_tokens": 42, "completion_tokens": 7},
            }

        @property
        def text(self):
            return ""

    def _fake_request(method, url, **kwargs):
        return _FakeResponse()

    try:
        settings.llm_provider = "groq"
        settings.groq_api_key = "test-key-not-real"
        httpx.request = _fake_request
        generation = llm.chat_traced([{"role": "user", "content": "summarise"}])
        check("simulated groq call returns provider 'groq'", generation.provider == "groq", generation.provider)
        check("trace records the model id", generation.model_id == settings.groq_text_model, generation.model_id)
        check("trace records the prompt version", generation.prompt_version == settings.llm_prompt_version)
        check("trace records token usage", generation.prompt_tokens == 42 and generation.completion_tokens == 7,
              f"{generation.prompt_tokens}/{generation.completion_tokens}")
        check("trace is not marked as fallback", generation.is_fallback is False)
        check("trace records latency", generation.latency_ms >= 0)
    finally:
        httpx.request = original_request
        settings.llm_provider = original_provider
        settings.groq_api_key = original_key


def main() -> int:
    print("Phase 2 — embeddings + hybrid RAG + multi-provider AI verification\n")
    db = SessionLocal()
    store = get_store()
    store.ensure_bucket()

    # ---- embedding back-end ----
    info = embeddings.describe()
    print(f"  embedding back-end: {info['backend']} ({info['model']}, dim {info['dim']})")
    check("embedding backend is neural or hash", info["backend"] in ("neural", "hash"))
    sample = embeddings.embed("checkpoint gate two suspicious vehicle")
    check("embed returns a vector of the configured dimension", len(sample) == settings.embedding_dim,
          f"len={len(sample)}")

    submission = Submission(
        id=uuid.uuid4(), channel="api", status="received",
        title="Phase 2 retrieval sample",
        category="suspicious_activity",
        incident_location="near Srinagar checkpoint",
        text_body=(
            "Witnesses reported a suspicious vehicle halted near the checkpoint gate. "
            "A utility truck was seen at the barrier for several minutes."
        ),
        reference_code=f"V2-{uuid.uuid4().hex[:6].upper()}",
    )
    db.add(submission)
    db.commit()

    for filename, media_type, kind, data in [
        ("sample.mp4", "video/mp4", "video", make_mp4()),
        ("sample.png", "image/png", "image", make_placeholder_png(64, 48, (10, 90, 50))),
        ("sample.pdf", "application/pdf", "document", make_pdf()),
    ]:
        add_evidence(db, submission, store, filename, media_type, kind, data)
    db.commit()
    print(f"\nCreated submission {submission.reference_code}.\n")

    result = ingestion.process_submission(db, submission.id)
    check("pipeline completed", result.get("ok") is True, str(result.get("reason")))

    db.expire_all()
    chunks = db.scalars(select(EvidenceChunk).where(EvidenceChunk.submission_id == submission.id)).all()
    check("chunks indexed", len(chunks) > 0, f"count={len(chunks)}")
    kinds = {chunk.chunk_kind for chunk in chunks}
    check("report body chunk present", "report" in kinds, str(kinds))
    check("observation chunks present (timestamped media)", "observation" in kinds, str(kinds))
    print(f"\n  {len(chunks)} chunks indexed; kinds={sorted(kinds)}\n")

    check("every chunk carries a vector of the configured dim",
          all(len(chunk.vector or []) == settings.embedding_dim for chunk in chunks))
    check("chunks record the active embedding model",
          all(chunk.embedding_model == embeddings.active_model() for chunk in chunks))
    check("timestamped chunks carry a timestamp",
          any(chunk.timestamp_start is not None for chunk in chunks))
    check("paged chunks carry a page number",
          any(chunk.page_number is not None for chunk in chunks))

    # ---- ChromaDB mirror ----
    if vector_index.available():
        probe = [chunk for chunk in chunks if chunk.vector]
        hits = vector_index.query(list(probe[0].vector), n_results=5,
                                  where={"submission_id": {"$in": [str(submission.id)]}})
        ids = {identifier for identifier, _ in hits}
        check("ChromaDB holds the indexed chunks", bool(ids), f"hits={len(hits)}")
        check("ChromaDB nearest neighbour includes an indexed chunk",
              any(str(chunk.id) in ids for chunk in chunks), f"ids={len(ids)}")
    else:
        print("  NOTE  ChromaDB unreachable — exercising the PostgreSQL cosine fallback")
        check("vector store reports its fallback backend", vector_index.describe()["backend"] in ("postgres-cosine", "chroma"))

    # ---- hybrid retrieval ----
    retrievals = rag.hybrid_search(db, [submission.id], "suspicious vehicle at the checkpoint", k=6)
    check("hybrid search returns results", len(retrievals) > 0, f"count={len(retrievals)}")
    if retrievals:
        top = retrievals[0]
        print("\n  Top retrievals:")
        for row in retrievals[:5]:
            print(f"    score={row.score:<6} v={row.vector_score:<6} k={row.keyword_score:<6} {row.citation}  {row.text[:50]}")
        check("retrieval scores are ordered best-first",
              all(retrievals[i].score >= retrievals[i + 1].score for i in range(len(retrievals) - 1)))
        check("citations are strict tokens",
              all(row.citation.startswith("[") and row.citation.endswith("]") for row in retrievals))
        check("at least one timestamp-linked citation (video)",
              any("@ " in row.citation for row in retrievals), str([r.citation for r in retrievals]))
        check("at least one page-linked citation (document)",
              any(" p." in row.citation for row in retrievals), str([r.citation for r in retrievals]))
        context = rag.format_context(retrievals)
        check("context embeds the citation tokens", all(row.citation in context for row in retrievals))
        check("context flags synthetic observations",
              ("synthetic" in context.lower()) or all(not row.is_synthetic for row in retrievals))

    # ---- citation formatting ----
    check("citation label: timestamp", rag.citation_label("RPT-1", 42.0, None) == "[RPT-1 @ 00:42]",
          rag.citation_label("RPT-1", 42.0, None))
    check("citation label: page", rag.citation_label("RPT-1", None, 3) == "[RPT-1 p.3]",
          rag.citation_label("RPT-1", None, 3))
    check("citation label: file-level", rag.citation_label("RPT-1", None, None) == "[RPT-1]")

    # ---- offline chat/debrief still produce the mandated shape ----
    from app.api.routes import dossiers as dossiers_routes
    from app.schemas.analyst import ChatSource

    sources = [
        ChatSource(kind=row.chunk_kind, ref=row.reference_code or "EVD",
                   title=row.label or row.chunk_kind.title(), snippet=row.text[:400],
                   citation=row.citation, timestamp_start=row.timestamp_start,
                   page_number=row.page_number, score=row.score, is_synthetic=row.is_synthetic)
        for row in retrievals
    ]
    offline = dossiers_routes._offline_chat("Where was the vehicle?", rag.format_context(retrievals), sources)
    check("offline chat still returns the six ICD 203 sections",
          all(section in offline for section in dossiers_routes.ICD203_SECTIONS))

    test_provider_layer()

    db.close()
    print(f"\nRESULT: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
