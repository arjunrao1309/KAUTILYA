"""Attribution guardrails.

Hard, non-negotiable limits on what the machine is allowed to produce. The
multimodal engine may describe what is *visibly present* or *audible* in an
artefact; it must never perform automated facial recognition, speaker
identification, or attribute guilt, intent or affiliation to any person. These
are enforced here (not merely documented) so a future contributor cannot
accidentally add such a capability to an observation stream without tripping an
explicit check.
"""
from __future__ import annotations

import re

# Capabilities that are prohibited outright, whatever the input.
PROHIBITED_ANALYSES = frozenset(
    {
        "facial_recognition",
        "face_matching",
        "speaker_identification",
        "voice_matching",
        "guilt_attribution",
        "intent_attribution",
        "affiliation_attribution",
    }
)

# Language a genuine observation must never contain — an observation describes
# the artefact, it does not accuse a person. These patterns catch the most
# common ways an LLM or a template might drift into attribution.
_ATTRIBUTION_PATTERNS = (
    re.compile(r"\b(is|are|was|were)\s+(a\s+)?(terrorist|militant|insurgent|extremist|jihadi|operative|member of)\b", re.I),
    re.compile(r"\bidentif(?:y|ies|ied)\s+(as|the)\b", re.I),
    re.compile(r"\bguilty\s+of\b", re.I),
    re.compile(r"\bthis\s+(man|woman|person)\s+is\b", re.I),
    re.compile(r"\bcriminal\s+record\b", re.I),
)


class GuardrailViolation(RuntimeError):
    """Raised when a would-be observation breaches an attribution guardrail."""


def is_permitted_analysis(name: str) -> bool:
    return name not in PROHIBITED_ANALYSES


def assert_permitted_analysis(name: str) -> None:
    if not is_permitted_analysis(name):
        raise GuardrailViolation(f"'{name}' is a prohibited analysis under KAUTILYA guardrails.")


def scrub(text: str) -> tuple[str, bool]:
    """Return ``(safe_text, was_redacted)``.

    Any sentence that attributes guilt, affiliation or identity to a person is
    replaced with a neutral marker so an unsafe derivative can never reach the
    dossier. The boolean lets the caller record that a redaction happened.
    """
    if not text:
        return text, False
    redacted = False
    safe_lines: list[str] = []
    for line in text.splitlines():
        if any(pattern.search(line) for pattern in _ATTRIBUTION_PATTERNS):
            redacted = True
            safe_lines.append("[redacted: attribution guardrail]")
        else:
            safe_lines.append(line)
    return "\n".join(safe_lines), redacted


GUARDRAIL_NOTICE = (
    "No automated facial recognition, speaker identification, or guilt/affiliation "
    "attribution is performed anywhere in this platform."
)

# Epistemic classes required by the evidence engine: a machine reading is either
# a *detection* (a measurable extraction such as OCR text, a transcript segment,
# a frame timestamp or container metadata) or an *interpretation* (a descriptive
# caption that could be wrong). "Identification" is never produced automatically
# — it is reserved for an authorised human verification decision.
EPISTEMIC_DETECTION = "detection"
EPISTEMIC_INTERPRETATION = "interpretation"
EPISTEMIC_IDENTIFICATION = "identification"

_INTERPRETATION_TYPES = frozenset({"image_caption", "frame_caption", "scene_caption"})


def classify_epistemic(observation_type: str) -> str:
    """Classify an observation as detection or interpretation.

    Never returns ``identification``: automated identity/threat determination is
    prohibited outright. Identification is an analyst decision recorded through
    the review workflow, not a machine observation.
    """
    if (observation_type or "") in _INTERPRETATION_TYPES:
        return EPISTEMIC_INTERPRETATION
    return EPISTEMIC_DETECTION
