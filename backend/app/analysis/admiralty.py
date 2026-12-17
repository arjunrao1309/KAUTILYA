"""Admiralty (NATO) source- and information-reliability grading.

The Admiralty System grades *two things independently*: how reliable the
**source** is (letters A–F) and how credible the **information** it supplies is
(digits 1–6). The two are deliberately kept apart — a usually reliable source
can still pass on a doubtful report, and an unreliable source can still, by
chance, be right.

The grades here are derived *deterministically* from provenance the platform
already holds (intake channel, published citations, how many independent reports
corroborate a claim, whether the correlation engine found contradictions). That
means the platform can show an analyst *why* a report is trusted even when no
language model is configured — the grading is never invented by an LLM.
"""
from __future__ import annotations

from app.analysis.correlation import RELATIONSHIP_SHARED_SOURCE
from app.db.models import Submission, SubmissionLink

# A–F: how reliable is the source?
SOURCE_RELIABILITY: dict[str, str] = {
    "A": "completely reliable",
    "B": "usually reliable",
    "C": "fairly reliable",
    "D": "not usually reliable",
    "E": "unreliable",
    "F": "reliability cannot be judged",
}

# 1–6: how credible is the information?
INFORMATION_CREDIBILITY: dict[str, str] = {
    "1": "confirmed by other sources",
    "2": "probably true",
    "3": "possibly true",
    "4": "doubtful",
    "5": "improbable",
    "6": "truth cannot be judged",
}

# Base source reliability, before provenance corrections.
_CHANNEL_SOURCE: dict[str, str] = {
    "portal": "C",  # identity-verified citizen, but an unverified observation
    "open_source": "C",  # attributable published material
    "api": "C",
    "stream": "D",  # unattributed feed
    "replay": "F",
}


def _citations(submission: Submission) -> list[dict]:
    return (submission.integrity or {}).get("citations") or []


# Portal source grade adjusted by recorded vetting level. Absent vetting keeps
# the historical default (C) so un-migrated rows remain gradeable.
_PORTAL_VETTING: dict[str, str] = {
    "vetted": "B",       # identity + background verified
    "identified": "C",   # identity verified, background pending
    "unverified": "D",   # tip-line intake, no verification yet
    "flagged": "E",      # background check failed or routed to review
}


def source_basis(submission: Submission) -> str:
    """Human-readable explanation of the source-reliability grade."""
    channel = submission.channel
    if channel == "open_source":
        citations = _citations(submission)
        well_attributed = bool(citations) and all(c.get("source") and c.get("url") for c in citations)
        return "open-source material with complete attribution" if well_attributed else (
            "open-source material with missing/incomplete attribution"
        )
    if channel == "portal":
        vetting = (submission.integrity or {}).get("source_vetting")
        if vetting:
            return f"citizen portal; source vetting: {vetting}"
        return "citizen portal; vetting level not recorded"
    return f"intake channel: {channel}"


def grade_source(submission: Submission) -> tuple[str, str]:
    """Grade the *source* (A–F) from its channel, vetting and published provenance.

    For citizen-portal reports the vetting level recorded at intake
    (``integrity.source_vetting``) adjusts the base grade: a fully vetted
    reporter is B, identity-identified C, an unverified tip-line report D and a
    flagged reporter E. This keeps the separate-source-grade principle honest:
    an unverified but accurate report can still earn a high *information* grade
    through independent corroboration without its source being over-rated.
    """
    channel = submission.channel
    if channel == "open_source":
        citations = _citations(submission)
        well_attributed = bool(citations) and all(c.get("source") and c.get("url") for c in citations)
        grade = "B" if well_attributed else "D"
    elif channel == "portal":
        vetting = (submission.integrity or {}).get("source_vetting")
        grade = _PORTAL_VETTING.get(vetting, _CHANNEL_SOURCE["portal"]) if vetting else _CHANNEL_SOURCE["portal"]
    else:
        grade = _CHANNEL_SOURCE.get(channel, "F")
    return grade, SOURCE_RELIABILITY[grade]


def grade_information(*, corroborating: int, contradicted: bool, has_content: bool) -> tuple[str, str]:
    """Grade the *information* (1–6) from corroboration, contradictions and substance."""
    if not has_content:
        return "6", INFORMATION_CREDIBILITY["6"]
    if contradicted:
        return "4", INFORMATION_CREDIBILITY["4"]
    if corroborating >= 2:
        return "1", INFORMATION_CREDIBILITY["1"]
    if corroborating == 1:
        return "2", INFORMATION_CREDIBILITY["2"]
    return "3", INFORMATION_CREDIBILITY["3"]


def combine(source_grade: str, information_grade: str) -> str:
    """The full Admiralty notation, e.g. ``B2``."""
    return f"{source_grade}{information_grade}"


def rate_submission(submission: Submission, *, corroborating: int, contradicted: bool) -> dict:
    source_grade, source_label = grade_source(submission)
    information_grade, information_label = grade_information(
        corroborating=corroborating,
        contradicted=contradicted,
        has_content=bool((submission.text_body or "").strip()),
    )
    return {
        "submission_id": str(submission.id),
        "reference_code": submission.reference_code,
        "channel": submission.channel,
        "source_grade": source_grade,
        "source_label": source_label,
        "source_basis": source_basis(submission),
        "information_grade": information_grade,
        "information_label": information_label,
        "code": combine(source_grade, information_grade),
    }


def rate_dossier(submissions: list[Submission], links: list[SubmissionLink]) -> list[dict]:
    """Grade every report in a dossier.

    A report's information credibility rises with the number of independent,
    non-rejected reports that corroborate it and falls when the correlation
    engine recorded counter-evidence against any of its links.

    A link marked ``relationship == "shared_source"`` records that the two
    reports attach the identical file (same SHA-256). That is a *dependency* —
    the reports share one origin — so it is neither independent corroboration
    nor a contradiction and is excluded from both counts here.
    """
    ratings: list[dict] = []
    for submission in submissions:
        corroborating = 0
        contradicted = False
        for link in links:
            if submission.id not in (link.submission_a_id, link.submission_b_id):
                continue
            if link.status == "rejected":
                continue
            if (link.signals or {}).get("relationship") == RELATIONSHIP_SHARED_SOURCE:
                continue
            corroborating += 1
            if link.counter_evidence:
                contradicted = True
        ratings.append(rate_submission(submission, corroborating=corroborating, contradicted=contradicted))
    return ratings
