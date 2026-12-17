"""Media enrichment.

Reads an evidence item's bytes back from object storage and derives secondary
artefacts: an image caption (vision model), an audio transcript (speech model),
or plain metadata. Every step is optional — when an LLM key is absent or a file
is too large, the item is still preserved and simply yields less enrichment.
"""
from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.analysis.gazetteer import VISION_TAGS
from app.db.models import DerivedArtefact, EvidenceItem
from app.llm import LLMError, LLMUnavailable, llm
from app.services import multimodal
from app.storage.object_store import ObjectStore

IMAGE_LIMIT = 8 * 1024 * 1024
AUDIO_LIMIT = 24 * 1024 * 1024
TEXT_LIMIT = 512 * 1024

VISION_PROMPT = (
    "You are assisting a counter-terrorism intelligence analyst. Describe only what is "
    "visibly present in this image in neutral, factual language. Note any of the following "
    "if clearly visible: " + ", ".join(VISION_TAGS) + ". Do not speculate about identity, "
    "intent or guilt. If nothing relevant is visible, say so plainly."
)


def _artefact(evidence: EvidenceItem, artefact_type: str, *, content: str | None,
              data: dict | None = None, tool_name: str, tool_version: str | None = None,
              confidence: float | None = None) -> DerivedArtefact:
    return DerivedArtefact(
        id=uuid.uuid4(),
        evidence_id=evidence.id,
        artefact_type=artefact_type,
        content=content,
        data=data or {},
        tool_name=tool_name,
        tool_version=tool_version,
        model_version=llm.provider,
        confidence=confidence,
    )


def derive(db: Session, evidence: EvidenceItem, store: ObjectStore) -> list[DerivedArtefact]:
    """Create and persist derived artefacts for one evidence item. Never raises."""
    artefacts: list[DerivedArtefact] = []

    metadata = _artefact(
        evidence, "media_metadata",
        content=f"{evidence.kind} file, {evidence.media_type}, {evidence.size_bytes} bytes",
        data={"media_type": evidence.media_type, "size_bytes": evidence.size_bytes, "kind": evidence.kind},
        tool_name="kautilya-ingest",
        tool_version="1.0",
    )
    artefacts.append(metadata)

    try:
        if evidence.kind == "image" and evidence.size_bytes <= IMAGE_LIMIT and llm.available:
            data = store.get_bytes(evidence.storage_key)
            caption = llm.describe_image(data, evidence.media_type, VISION_PROMPT)
            if caption.strip():
                artefacts.append(
                    _artefact(evidence, "image_caption", content=caption.strip(),
                              data={"tags": list(VISION_TAGS)}, tool_name="groq-vision", confidence=0.5)
                )
        elif evidence.kind == "audio" and evidence.size_bytes <= AUDIO_LIMIT and llm.available:
            data = store.get_bytes(evidence.storage_key)
            transcript = llm.transcribe(data, evidence.original_filename or "audio")
            if transcript.strip():
                artefacts.append(
                    _artefact(evidence, "transcript", content=transcript.strip(),
                              data={"language": "auto"}, tool_name="groq-whisper", confidence=0.6)
                )
        elif evidence.kind == "document" and evidence.media_type.startswith("text/") and evidence.size_bytes <= TEXT_LIMIT:
            data = store.get_bytes(evidence.storage_key)
            text = data.decode("utf-8", errors="replace")
            artefacts.append(
                _artefact(evidence, "document_text", content=text[:20000],
                          data={"truncated": len(text) > 20000}, tool_name="kautilya-ingest", confidence=0.9)
            )
    except (LLMError, LLMUnavailable):
        pass
    except Exception:  # storage or decoding problem — keep the metadata artefact only
        pass

    # Phase 1: the multimodal engine produces the unified observation set for
    # this item (container metadata, keyframes, transcript, OCR, pages). It is
    # best-effort and never destructive: the original bytes are only read.
    try:
        multimodal.analyse(db, evidence, store)
    except Exception:
        pass

    for artefact in artefacts:
        db.add(artefact)
    db.flush()
    return artefacts


def enrichment_text(artefacts: list[DerivedArtefact]) -> str:
    """Collapse derived artefacts into text suitable for embedding and extraction."""
    parts: list[str] = []
    for artefact in artefacts:
        if artefact.artefact_type in {"image_caption", "transcript", "document_text"} and artefact.content:
            parts.append(artefact.content)
    return "\n".join(parts)
