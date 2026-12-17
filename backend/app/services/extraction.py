"""Claim and entity extraction.

Uses the LLM when a key is configured, and always merges the deterministic
gazetteer so place and object coverage does not depend on the model. Every
derived claim and entity records how it was produced.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis import heuristics
from app.db.models import Claim, ClaimEntity, Entity, Submission
from app.llm import LLMError, LLMUnavailable, llm

EXTRACTION_PROMPT = (
    "You extract structured intelligence from a citizen report. Return JSON with two keys.\n"
    '"claims": a list of objects {"text": <verbatim or near-verbatim statement>, '
    '"claim_type": <one short snake_case label>, "stated_certainty": "asserted"|"uncertain"}.\n'
    '"entities": a list of objects {"type": <person|place|organisation|object|vehicle|event>, '
    '"label": <canonical name>}.\n'
    "Only extract what is present. Do not infer guilt, identity or intent. "
    "Never invent names, places or events that are not in the text."
)

_LLM_ENTITY_TYPES = {"person", "place", "organisation", "object", "vehicle", "event"}


def _llm_extract(text: str) -> tuple[list[dict], list[dict]]:
    payload = llm.chat_json(
        [
            {"role": "system", "content": EXTRACTION_PROMPT},
            {"role": "user", "content": text[:8000]},
        ]
    )
    if not isinstance(payload, dict):
        raise LLMError("Extraction did not return an object.")
    claims = [c for c in payload.get("claims", []) if isinstance(c, dict) and c.get("text")]
    entities = [e for e in payload.get("entities", []) if isinstance(e, dict) and e.get("label")]
    return claims, entities


def _upsert_entity(db: Session, entity_type: str, label: str) -> Entity:
    label = label.strip()
    existing = db.scalar(
        select(Entity).where(
            Entity.entity_type == entity_type,
            func_lower_matches(label),
        )
    )
    if existing is not None:
        return existing
    entity = Entity(
        id=uuid.uuid4(),
        entity_type=entity_type,
        canonical_label=label,
        aliases=[],
        attributes={},
        normalisation_status="normalised",
        review_status="unreviewed",
    )
    db.add(entity)
    db.flush()
    return entity


def func_lower_matches(label: str):
    from sqlalchemy import func

    return func.lower(Entity.canonical_label) == label.lower()


def extract(db: Session, submission: Submission, text: str) -> dict:
    """Persist claims and entities for ``submission``. Returns a small summary."""
    claims: list[dict] = []
    entities: list[dict] = []
    version = "rules-v1"

    if llm.available:
        try:
            claims, entities = _llm_extract(text)
            version = f"llm-{llm.text_model}"
        except (LLMError, LLMUnavailable):
            claims, entities = [], []

    if not claims:
        claims = heuristics.extract_claims(text)
    # Always merge gazetteer/heuristic entities for place and object coverage.
    entities = entities + heuristics.extract_entities(text)

    claim_rows: list[Claim] = []
    for item in claims:
        row = Claim(
            id=uuid.uuid4(),
            submission_id=submission.id,
            text=str(item.get("text", ""))[:2000],
            claim_type=str(item.get("claim_type") or "statement")[:48],
            source_modality=str(item.get("source_modality") or "text")[:32],
            stated_certainty=str(item.get("stated_certainty") or "asserted")[:32],
            extraction_version=version,
            status="extracted",
        )
        db.add(row)
        claim_rows.append(row)
    db.flush()

    entity_rows: dict[tuple[str, str], Entity] = {}
    for item in entities:
        entity_type = str(item.get("entity_type") or item.get("type") or "other").lower()
        if entity_type not in _LLM_ENTITY_TYPES:
            entity_type = "object" if entity_type == "other" else entity_type
        label = str(item.get("canonical_label") or item.get("label") or "").strip()
        if not label:
            continue
        entity = _upsert_entity(db, entity_type, label)
        entity_rows[(entity.entity_type, entity.canonical_label.lower())] = entity

    if claim_rows and entity_rows:
        # Deterministically link each claim to every entity its text mentions.
        for claim in claim_rows:
            lowered = claim.text.lower()
            for (_, label), entity in entity_rows.items():
                if label in lowered:
                    db.add(
                        ClaimEntity(claim_id=claim.id, entity_id=entity.id, role=None)
                    )
        db.flush()

    return {"claims": len(claim_rows), "entities": len(entity_rows), "extraction_version": version}
