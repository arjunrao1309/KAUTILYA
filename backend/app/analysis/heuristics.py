"""Deterministic extraction and narration used when no LLM key is configured.

These heuristics are deliberately simple. They keep the pipeline fully
functional offline and act as the fallback whenever a provider call fails.
"""
from __future__ import annotations

import re

from app.analysis.gazetteer import (
    CATEGORY_KEYWORDS,
    CATEGORY_LABELS,
    CITY_COORDS,
    FOREIGN_DIALECT_HINTS,
    STATE_NAMES,
)

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;\u0964])\s+|\n+")
_WORD = re.compile(r"[A-Za-z\u0900-\u097F][\w\u0900-\u097F'\-]*")
_HEDGE = ("maybe", "might", "possibly", "perhaps", "i think", "appeared", "seemed",
          "not sure", "around", "approximately", "roughly", "suspect", "unclear")
_CAP_SEQ = re.compile(r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){0,2})\b")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text or "") if s and s.strip()]


def classify_text(text: str) -> str:
    """Return the best-matching report category for a piece of text, or 'other'."""
    lowered = (text or "").lower()
    best = "other"
    best_hits = 0
    for category, keywords in CATEGORY_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in lowered)
        if hits > best_hits:
            best, best_hits = category, hits
    return best


def extract_claims(text: str, modality: str = "text") -> list[dict]:
    claims: list[dict] = []
    for sentence in sentences(text):
        if len(sentence) < 8:
            continue
        lowered = sentence.lower()
        certainty = "uncertain" if any(h in lowered for h in _HEDGE) else "asserted"
        claims.append(
            {
                "text": sentence,
                "claim_type": classify_text(sentence),
                "source_modality": modality,
                "stated_certainty": certainty,
            }
        )
    if not claims and text and text.strip():
        claims.append(
            {
                "text": text.strip()[:500],
                "claim_type": "statement",
                "source_modality": modality,
                "stated_certainty": "uncertain",
            }
        )
    return claims


def _place_entities(text: str) -> list[dict]:
    lowered = (text or "").lower()
    found: dict[str, dict] = {}
    for name, coords in CITY_COORDS.items():
        if re.search(rf"\b{re.escape(name)}\b", lowered):
            found[name] = {
                "entity_type": "place",
                "canonical_label": name.title(),
                "aliases": [],
                "attributes": {"lat": coords[0], "lon": coords[1], "kind": "city"},
            }
    for state in STATE_NAMES:
        if re.search(rf"\b{re.escape(state)}\b", lowered):
            label = state.title()
            found.setdefault(
                state,
                {"entity_type": "place", "canonical_label": label, "aliases": [], "attributes": {"kind": "state"}},
            )
    return list(found.values())


def _object_entities(text: str) -> list[dict]:
    lowered = (text or "").lower()
    objects: dict[str, dict] = {}
    object_words = {
        "gun": "firearm", "pistol": "firearm", "rifle": "firearm", "ak-47": "firearm",
        "weapon": "weapon", "grenade": "explosive", "bomb": "explosive", "ied": "explosive",
        "bag": "bag", "backpack": "bag", "suitcase": "bag", "package": "package",
        "drone": "drone", "camera": "camera", "car": "vehicle", "truck": "vehicle",
        "van": "vehicle", "bike": "vehicle", "motorcycle": "vehicle", "vehicle": "vehicle",
    }
    for word, kind in object_words.items():
        if re.search(rf"\b{re.escape(word)}\b", lowered):
            objects.setdefault(
                kind,
                {"entity_type": "object", "canonical_label": kind, "aliases": [], "attributes": {"source_word": word}},
            )
    return list(objects.values())


def _person_entities(text: str) -> list[dict]:
    people: list[dict] = []
    seen: set[str] = set()
    lowered = (text or "").lower()
    generic = {
        "the", "i", "we", "he", "she", "they", "it", "this", "that", "there", "then",
        "men", "man", "woman", "person", "people", "group", "today", "yesterday",
    }
    for match in _CAP_SEQ.findall(text or ""):
        label = match.strip()
        first = label.split()[0].lower()
        if first in generic or label.lower() in CITY_COORDS or label.lower() in STATE_NAMES:
            continue
        if label.lower() in seen:
            continue
        seen.add(label.lower())
        people.append(
            {
                "entity_type": "person",
                "canonical_label": label,
                "aliases": [],
                "attributes": {"mentions_descriptor": True},
            }
        )
    # Common descriptors that are not capitalised names.
    for descriptor in ("men in black", "men in uniform", "masked man", "unknown man", "unknown woman"):
        if descriptor in lowered:
            people.append(
                {
                    "entity_type": "person",
                    "canonical_label": descriptor.title(),
                    "aliases": [],
                    "attributes": {"descriptor": True},
                }
            )
    return people


def extract_entities(text: str) -> list[dict]:
    """Return place, object and person entities with a normalised shape."""
    entities = _place_entities(text) + _object_entities(text) + _person_entities(text)
    deduped: dict[tuple[str, str], dict] = {}
    for entity in entities:
        key = (entity["entity_type"], entity["canonical_label"].lower())
        deduped.setdefault(key, entity)
    return list(deduped.values())


def dialect_signal(text: str) -> str | None:
    lowered = (text or "").lower()
    for hint in FOREIGN_DIALECT_HINTS:
        if hint in lowered:
            return hint
    return None


def narrate_offline(title: str, body: str, category: str, location: str | None, entities: list[dict]) -> str:
    """A templated analyst brief used when the LLM is unavailable."""
    places = [e["canonical_label"] for e in entities if e["entity_type"] == "place"]
    objects = [e["canonical_label"] for e in entities if e["entity_type"] == "object"]
    people = [e["canonical_label"] for e in entities if e["entity_type"] == "person"]
    lines = [
        f"Report: {title}",
        f"Category: {CATEGORY_LABELS.get(category, category)}",
        f"Location: {location or (places[0] if places else 'not stated')}",
        "",
        "Summary of the submission:",
        (body or "").strip()[:600] or "No narrative text was supplied.",
        "",
        "Entities observed:",
        f"- Places: {', '.join(places) or 'none identified'}",
        f"- Objects: {', '.join(objects) or 'none identified'}",
        f"- Persons/descriptors: {', '.join(people) or 'none identified'}",
        "",
        "Analyst note: this brief was generated by the offline rule engine. "
        "Configure an LLM key for a narrative summary with corroboration.",
    ]
    return "\n".join(lines)
