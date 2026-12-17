"""Analyst workstation: dossiers, the AI debrief, corridor chat and decisions.

Everything here is a *proposal engine* for a human: the analyst can ask the
assistant to brief a case or answer a question, but nothing changes state — and
no link between reports is ever final — until the analyst decides it.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis import clustering, guardrails, reconciliation
from app.analysis import contradictions as contradiction_engine
from app.analysis.gazetteer import CATEGORY_LABELS
from app.api.deps import current_field_analyst, get_db
from app.db.models import (
    AnalysisResult,
    AnalystDecision,
    AnalystNote,
    Claim,
    DerivedArtefact,
    Dossier,
    DossierVersion,
    EvidenceChunk,
    EvidenceItem,
    MediaObservation,
    Submission,
    SubmissionLink,
    User,
)
from app.llm import LLMError, LLMUnavailable, llm
from app.schemas.analyst import (
    ActivityOut,
    AiTrace,
    ChatOut,
    ChatRequest,
    ChatSource,
    ClaimOut,
    ContradictionOut,
    DebriefOut,
    DebriefRequest,
    DecisionOut,
    DependencyPairOut,
    DossierDetailOut,
    DossierGraphOut,
    DossierListOut,
    DossierSummaryOut,
    FloodAlertOut,
    GraphEdgeOut,
    GraphNodeOut,
    LabEvidenceOut,
    LaboratoryOut,
    LinkDecisionOut,
    LinkDecisionRequest,
    NoteCreate,
    NoteOut,
    ObservationOut,
    ObservationReviewRequest,
    OsintOut,
    OsintRequest,
    ProcessingStepOut,
    ReconciliationGroupOut,
    ReconciliationOut,
    ReconciliationPairOut,
    SourceDependencyOut,
    TimelineEntryOut,
    WorkspaceOut,
)
from app.security.audit import record_event
from app.services import osint, rag, reporting
from app.storage.object_store import get_store

router = APIRouter(tags=["analyst"])

# ICD 203 requires a fixed, sectioned analytic response. The analyst assistant
# must always answer in EXACTLY these six sections, in this order — this is a
# mandatory response schema, not a stylistic preference. Keeping machine-derived
# observations apart from reported information is the whole point: it stops an
# inference being read as a fact.
ICD203_SECTIONS = (
    "OBSERVED INFORMATION",
    "MACHINE-GENERATED OBSERVATIONS",
    "ANALYTIC ASSESSMENTS",
    "CONTRARY INFORMATION",
    "ALTERNATIVE EXPLANATIONS",
    "INFORMATION GAPS",
)
_ICD203_LAYOUT = "\n".join(ICD203_SECTIONS)

ANALYST_SYSTEM = (
    "You are the KAUTILYA analyst assistant, a decision-support tool for a counter-terrorism "
    "analyst. You summarise the dossier strictly from the supplied material. You never assert a "
    "person's identity, guilt or intent, and you never invent facts, names or places. You clearly "
    "separate what the reports state from what you infer, and you always surface contradictions and "
    "gaps. The human analyst makes every judgement; you only assist.\n\n"
    "Your replies MUST follow the ICD 203 sectioned format: exactly the six headings below, in this "
    "order, each on its own line, with no preamble and no additional sections:\n"
    f"{_ICD203_LAYOUT}\n"
    "OBSERVED INFORMATION quotes only what the sources themselves state, attributed to report "
    "reference codes. MACHINE-GENERATED OBSERVATIONS reports only what the correlation engine "
    "derived. ANALYTIC ASSESSMENTS are possibilities, never conclusions, and must use probabilistic "
    "words such as 'likely', 'possible' or 'consistent with'. CONTRARY INFORMATION lists anything "
    "that conflicts with the emerging picture. ALTERNATIVE EXPLANATIONS offers at least one innocent "
    "reading. INFORMATION GAPS states what is missing or unknowable."
)
DEBRIEF_PROMPT = (
    "Brief the analyst on this dossier. Respond with EXACTLY the six ICD 203 sections below, in this "
    "order, each introduced by its heading alone on its own line and nothing else:\n"
    f"{_ICD203_LAYOUT}\n"
    "Use only the material provided. Every factual statement in OBSERVED INFORMATION must end with the "
    "citation token of the passage it came from, copied verbatim from the CITED MATERIAL block (for "
    "example [RPT-AB12 @ 00:42] for a video observation at 42 seconds, or [RPT-AB12 p.3] for page 3 of "
    "a document). Never write a citation token that is not present in the CITED MATERIAL block. If a "
    "claim has no citation available, do not state it."
)
CHAT_PROMPT = (
    "Answer the analyst's question using only the dossier material below, structured with the same "
    "six mandatory ICD 203 sections:\n"
    f"{_ICD203_LAYOUT}\n"
    "If the material cannot answer the question, say so plainly inside INFORMATION GAPS. Every factual "
    "statement must carry the citation token of the passage it came from, copied verbatim from the "
    "CITED MATERIAL block; never invent a citation token that is not in that block."
)


# ---- shared loaders --------------------------------------------------------
def _get_dossier(db: Session, dossier_id: uuid.UUID) -> Dossier:
    dossier = db.get(Dossier, dossier_id)
    if dossier is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Dossier not found.")
    return dossier


def _latest_version(db: Session, dossier_id: uuid.UUID) -> DossierVersion | None:
    return db.scalar(
        select(DossierVersion)
        .where(DossierVersion.dossier_id == dossier_id)
        .order_by(DossierVersion.version.desc())
        .limit(1)
    )


def _dossier_submissions(db: Session, dossier_id: uuid.UUID) -> list[Submission]:
    return list(
        db.scalars(
            select(Submission)
            .where(Submission.dossier_id == dossier_id)
            .order_by(Submission.incident_at)
        ).all()
    )


def _submission_rows(db: Session, submissions: list[Submission]) -> list[dict]:
    ids = [s.id for s in submissions]
    counts = dict(
        db.execute(
            select(EvidenceItem.submission_id, func.count(EvidenceItem.id))
            .where(EvidenceItem.submission_id.in_(ids or [uuid.uuid4()]))
            .group_by(EvidenceItem.submission_id)
        ).all()
    )
    return [
        {
            "id": str(s.id),
            "reference_code": s.reference_code,
            "title": s.title,
            "category": s.category,
            "category_label": CATEGORY_LABELS.get(s.category or "", s.category),
            "status": s.status,
            "channel": s.channel,
            "incident_at": s.incident_at.isoformat() if s.incident_at else None,
            "incident_location": s.incident_location,
            "evidence_count": counts.get(s.id, 0),
        }
        for s in submissions
    ]


def _evidence_rows(db: Session, submissions: list[Submission]) -> list[dict]:
    ids = [s.id for s in submissions]
    ref_by_submission = {s.id: s.reference_code for s in submissions}
    items = db.scalars(
        select(EvidenceItem)
        .where(EvidenceItem.submission_id.in_(ids or [uuid.uuid4()]))
        .order_by(EvidenceItem.created_at)
    ).all()
    artefacts = db.scalars(
        select(DerivedArtefact).where(DerivedArtefact.evidence_id.in_([i.id for i in items] or [uuid.uuid4()]))
    ).all()
    enrichment: dict[uuid.UUID, str] = {}
    for artefact in artefacts:
        if artefact.artefact_type in {"image_caption", "transcript", "document_text"} and artefact.content:
            enrichment.setdefault(artefact.evidence_id, artefact.content[:400])
    return [
        {
            "id": str(item.id),
            "submission_id": str(item.submission_id),
            "submission_reference": ref_by_submission.get(item.submission_id),
            "kind": item.kind,
            "media_type": item.media_type,
            "original_filename": item.original_filename,
            "size_bytes": item.size_bytes,
            "sha256_prefix": item.sha256[:12],
            "caption": item.caption or enrichment.get(item.id),
        }
        for item in items
    ]


def _flood_rows(db: Session, submission_ids: list[uuid.UUID]) -> list[dict]:
    ids = {str(sid) for sid in submission_ids}
    alerts = db.scalars(
        select(AnalysisResult)
        .where(AnalysisResult.analysis_type == "flood_detection")
        .order_by(AnalysisResult.created_at.desc())
        .limit(50)
    ).all()
    rows = []
    for alert in alerts:
        members = set((alert.outputs or {}).get("submission_ids", []))
        if ids & members:
            rows.append(
                {
                    "id": str(alert.id),
                    "created_at": alert.created_at.isoformat(),
                    "location": (alert.inputs or {}).get("location"),
                    "count": (alert.inputs or {}).get("count"),
                    "assessment": (alert.outputs or {}).get("assessment"),
                    "submission_ids": sorted(members),
                }
            )
    return rows


def _summary_out(db: Session, dossier: Dossier) -> DossierSummaryOut:
    submissions = _dossier_submissions(db, dossier.id)
    version = _latest_version(db, dossier.id)
    content = (version.content if version else {}) or {}
    categories = content.get("categories") or []
    counts = content.get("counts") or {}
    links = db.scalars(
        select(SubmissionLink).where(
            SubmissionLink.submission_a_id.in_([s.id for s in submissions] or [uuid.uuid4()]),
            SubmissionLink.submission_b_id.in_([s.id for s in submissions] or [uuid.uuid4()]),
        )
    ).all()
    max_score = max((link.score for link in links), default=0.0)
    primary = categories[0]["category"] if categories else (submissions[0].category if submissions else None)
    return DossierSummaryOut(
        id=dossier.id,
        title=dossier.title,
        status=dossier.status,
        classification=dossier.classification,
        version=dossier.version,
        created_at=dossier.created_at,
        updated_at=dossier.updated_at,
        submission_count=counts.get("submissions", len(submissions)),
        evidence_count=counts.get("evidence", 0),
        primary_category=primary,
        primary_category_label=CATEGORY_LABELS.get(primary or "", primary),
        locations=content.get("locations") or [],
        max_link_score=round(max_score, 3),
    )


# ---- dossiers --------------------------------------------------------------
@router.get("/dossiers", response_model=DossierListOut)
def list_dossiers(analyst: User = Depends(current_field_analyst), db: Session = Depends(get_db)):
    dossiers = db.scalars(select(Dossier).order_by(Dossier.updated_at.desc())).all()
    items = [_summary_out(db, dossier) for dossier in dossiers]
    return DossierListOut(items=items, total=len(items))


@router.get("/dossiers/{dossier_id}", response_model=DossierDetailOut)
def get_dossier(dossier_id: uuid.UUID, analyst: User = Depends(current_field_analyst), db: Session = Depends(get_db)):
    dossier = _get_dossier(db, dossier_id)
    submissions = _dossier_submissions(db, dossier.id)
    version = _latest_version(db, dossier.id)
    base = _summary_out(db, dossier)
    return DossierDetailOut(
        **base.model_dump(),
        scope=dossier.scope,
        summary=version.summary if version else None,
        content=(version.content if version else {}) or {},
        submissions=_submission_rows(db, submissions),
        evidence=_evidence_rows(db, submissions),
        flood_alerts=_flood_rows(db, [s.id for s in submissions]),
    )


# ---- AI debrief ------------------------------------------------------------
def _context_for(db: Session, dossier: Dossier, submissions: list[Submission]) -> str:
    version = _latest_version(db, dossier.id)
    content = (version.content if version else {}) or {}
    lines = [f"DOSSIER: {dossier.title}", f"SUMMARY: {version.summary if version else ''}", ""]
    lines.append("CORRELATION: " + "; ".join(
        f"{row['signals'].get('score', row['score'])} between {row['a'][:8]} and {row['b'][:8]}"
        + (f" [{row['relationship']}]" if row.get("relationship") == "shared_source" else "")
        for row in content.get("corroboration", [])[:8]
    ))
    if content.get("open_questions"):
        lines.append("CONTRADICTIONS RAISED: " + " | ".join(content["open_questions"]))
    ratings = content.get("source_ratings") or []
    if ratings:
        lines.append("ADMIRALTY GRADING (source reliability / information credibility): " + "; ".join(
            f"{row['reference_code']}={row['code']} ({row['source_label']} source, "
            f"{row['information_label']} information)"
            for row in ratings
        ))
    lines.append("")
    for submission in submissions:
        claims = db.scalars(select(Claim).where(Claim.submission_id == submission.id)).all()
        lines.append(
            f"--- REPORT {submission.reference_code or submission.id} ({submission.category}) "
            f"{submission.incident_location or ''} "
            f"{submission.incident_at.isoformat() if submission.incident_at else ''}"
        )
        if submission.title:
            lines.append(f"Title: {submission.title}")
        if submission.text_body:
            lines.append(submission.text_body[:1500])
        for claim in claims[:12]:
            lines.append(f"claim({claim.source_modality}/{claim.stated_certainty}): {claim.text[:300]}")
        citations = (submission.integrity or {}).get("citations")
        if citations:
            lines.append("open-source citations: " + "; ".join(
                f"{c.get('title')} ({c.get('source')})" for c in citations[:6]
            ))
    return "\n".join(lines)[:16000]


def _citations(db: Session, submissions: list[Submission]) -> list[dict]:
    rows = []
    for submission in submissions:
        citations = (submission.integrity or {}).get("citations") or []
        if citations:
            rows.append({"kind": "open_source", "reference": submission.reference_code, "items": citations})
        else:
            rows.append(
                {
                    "kind": "report",
                    "reference": submission.reference_code,
                    "title": submission.title,
                    "location": submission.incident_location,
                }
            )
    return rows


@router.post("/dossiers/{dossier_id}/debrief", response_model=DebriefOut)
def debrief(
    dossier_id: uuid.UUID,
    body: DebriefRequest | None = None,
    analyst: User = Depends(current_field_analyst),
    db: Session = Depends(get_db),
):
    dossier = _get_dossier(db, dossier_id)
    submissions = _dossier_submissions(db, dossier.id)
    focus = (body.focus if body else None) or ""

    # Retrieve the most relevant, citable passages across the dossier. The
    # query blends the focus (if any) with the dossier's own summary so an
    # unguided debrief still grounds on the strongest material.
    version = _latest_version(db, dossier.id)
    rag.ensure_indexed(db, [s.id for s in submissions])
    query = " ".join(
        part for part in [focus, dossier.title, (version.summary if version else "") or ""] if part
    ).strip() or "incident report evidence"
    retrievals = rag.hybrid_search(db, [s.id for s in submissions], query, k=10)
    context = rag.format_context(retrievals) or _context_for(db, dossier, submissions)
    tokens = rag.citation_tokens(retrievals)

    trace: AiTrace
    narrative = ""
    if llm.available:
        try:
            question = DEBRIEF_PROMPT + (f"\nEmphasise: {focus}" if focus else "")
            material = f"CITED MATERIAL (cite only these tokens):\n{context}"
            generation = llm.chat_traced(
                [
                    {"role": "system", "content": ANALYST_SYSTEM},
                    {"role": "user", "content": f"{question}\n\n{material}"},
                ],
                temperature=0.1,
                max_tokens=1100,
            )
            narrative = generation.text.strip()
            trace = AiTrace(**generation.as_dict())
        except (LLMError, LLMUnavailable) as exc:
            narrative = ""
            trace = AiTrace(
                provider="offline",
                model_id="kautilya-rule-engine",
                prompt_version=llm.prompt_version,
                is_fallback=True,
                fallback_reason=f"{type(exc).__name__}: {str(exc)[:200]}",
            )
    else:
        trace = AiTrace(
            provider="offline",
            model_id="kautilya-rule-engine",
            prompt_version=llm.prompt_version,
            is_fallback=True,
            fallback_reason="No AI provider configured; deterministic ICD 203 rule engine used.",
        )

    if not narrative:
        narrative = _offline_debrief(dossier, submissions, db)

    model = trace.model_id if not trace.is_fallback else llm.provider
    generated_by = "offline" if trace.is_fallback else "llm"

    result = AnalysisResult(
        id=uuid.uuid4(),
        analysis_type="debrief",
        dossier_id=dossier.id,
        inputs={"submission_ids": [str(s.id) for s in submissions], "focus": focus or None, "retrieved": len(retrievals)},
        assumptions={
            "generator": generated_by,
            "model": model,
            "provider": trace.provider,
            "prompt_version": trace.prompt_version,
            "latency_ms": trace.latency_ms,
            "prompt_tokens": trace.prompt_tokens,
            "completion_tokens": trace.completion_tokens,
        },
        outputs={"narrative": narrative[:6000], "citation_tokens": tokens},
        model_version=model,
        rule_version="debrief-v1",
        confidence=0.5,
        limitations="A generated brief. Verify every statement against the underlying evidence.",
    )
    db.add(result)
    record_event(db, action="analyst.debrief", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="dossier", target_id=str(dossier.id),
                 details={"generator": generated_by, "provider": trace.provider, "retrieved": len(retrievals)})
    db.commit()

    return DebriefOut(
        dossier_id=dossier.id,
        narrative=narrative,
        model=model,
        generated_by=generated_by,
        generated_at=datetime.now(timezone.utc),
        citations=_citations(db, submissions),
        trace=trace,
        retrieved=len(retrievals),
        citation_tokens=tokens,
        citation_validation=rag.validate_citations(narrative, retrievals),
    )


def _section(heading: str, lines: list[str]) -> list[str]:
    return [heading, *(lines or ["—"]), ""]


def _offline_debrief(dossier: Dossier, submissions: list[Submission], db: Session) -> str:
    """Deterministic ICD 203 brief — the same six sections the LLM is required to use."""
    version = _latest_version(db, dossier.id)
    content = (version.content if version else {}) or {}
    categories = content.get("categories") or []
    locations = content.get("locations") or []
    corroboration = content.get("corroboration") or []
    ratings = content.get("source_ratings") or []
    rating_by_submission = {row["submission_id"]: row for row in ratings}
    category = categories[0]["label"] if categories else "unclassified"
    places = ", ".join(locations[:3]) or "a location not stated"

    observed: list[str] = []
    for submission in submissions:
        observed.append(
            f"- [{submission.reference_code}] {submission.title or 'Untitled'} — "
            f"{CATEGORY_LABELS.get(submission.category or '', submission.category)} at "
            f"{submission.incident_location or 'unknown location'}"
            + (f" on {submission.incident_at.date().isoformat()}" if submission.incident_at else "")
        )
        if submission.text_body:
            observed.append(f"    {submission.text_body.strip()[:280]}")

    machines = [
        f"- Correlation engine: {content.get('corroboration_count', len(corroboration))} independent "
        f"corroborating link(s) among {len(submissions)} report(s); strongest score "
        f"{max((row.get('score', 0) for row in corroboration), default=0.0):.2f}."
    ]
    if content.get("shared_source_count"):
        machines.append(
            f"- {content['shared_source_count']} link(s) share an identical file (same SHA-256) and are "
            "recorded as source dependencies, not independent corroboration."
        )
    for submission in submissions:
        rating = rating_by_submission.get(str(submission.id))
        if rating:
            machines.append(
                f"- [Admiralty {rating['code']}] {submission.reference_code}: "
                f"{rating['source_label']} source / {rating['information_label']} information."
            )
    if content.get("entities"):
        machines.append(
            "- Co-mentioned entities: "
            + ", ".join(f"{entity['label']} ({entity['type']})" for entity in content["entities"][:8])
            + "."
        )

    assessments = [
        f"- The reports converge on '{category}' around {places}. This is a tentative lead: it "
        "rests on the number of correlated reports, not on verified fact."
    ]
    if len(submissions) > 1:
        assessments.append(
            "- Some reports may describe one incident reported more than once rather than separate "
            "events; the correlation engine cannot yet tell the two apart."
        )

    contrary = list(content.get("open_questions") or []) or ["None flagged by the correlation engine."]

    alternatives = [
        "- The reports may describe ordinary activity that merely shares a place and time window.",
        "- Apparent corroboration may reflect a single original rumour repeated across reports "
        "rather than independent witnesses.",
    ]

    gaps = list(content.get("open_questions") or [])
    gaps.append("No report states a person's identity, affiliation or intent; those remain unknown.")
    if any((s.category or "") == "other" for s in submissions):
        gaps.append("At least one report is uncategorised, so its relevance is unclear.")

    lines = [
        f"DOSSIER BRIEF — {dossier.title}",
        f"Correlated from {len(submissions)} report(s). Admiralty grading is shown as "
        "[source letter][information digit].",
        "",
    ]
    lines += _section("OBSERVED INFORMATION", observed)
    lines += _section("MACHINE-GENERATED OBSERVATIONS", machines)
    lines += _section("ANALYTIC ASSESSMENTS", assessments)
    lines += _section("CONTRARY INFORMATION", contrary)
    lines += _section("ALTERNATIVE EXPLANATIONS", alternatives)
    lines += _section("INFORMATION GAPS", gaps)
    lines.append(
        "Note: this brief was produced by the offline rule engine in the ICD 203 sectioned format. "
        "Configure an LLM key for a narrative assessment."
    )
    return "\n".join(lines)


# ---- corridor chat (hybrid retrieval over the dossier) ---------------------
def _retrieve(db: Session, dossier: Dossier, question: str, k: int = 8) -> tuple[str, list[ChatSource], list[str], list]:
    submissions = _dossier_submissions(db, dossier.id)
    rag.ensure_indexed(db, [s.id for s in submissions])
    retrievals = rag.hybrid_search(db, [s.id for s in submissions], question, k=k)

    sources: list[ChatSource] = []
    for row in retrievals:
        reference = row.reference_code or "EVD"
        sources.append(
            ChatSource(
                kind=row.chunk_kind,
                ref=reference,
                title=row.label or (row.chunk_kind.title()),
                snippet=row.text[:400],
                citation=row.citation,
                timestamp_start=row.timestamp_start,
                page_number=row.page_number,
                score=row.score,
                is_synthetic=row.is_synthetic,
                model_consistent=row.model_consistent,
            )
        )

    context = rag.format_context(retrievals)
    version = _latest_version(db, dossier.id)
    if version and version.summary:
        context = f"DOSSIER SUMMARY: {version.summary}\n\n{context}"
    return context[:12000], sources, rag.citation_tokens(retrievals), retrievals


@router.post("/dossiers/{dossier_id}/chat", response_model=ChatOut)
def chat(
    dossier_id: uuid.UUID,
    body: ChatRequest,
    analyst: User = Depends(current_field_analyst),
    db: Session = Depends(get_db),
):
    dossier = _get_dossier(db, dossier_id)
    context, sources, tokens, retrievals = _retrieve(db, dossier, body.message)

    trace: AiTrace
    reply = ""
    if llm.available:
        try:
            history = [{"role": m.role, "content": m.content} for m in body.history[-6:]]
            messages = [
                {"role": "system", "content": ANALYST_SYSTEM},
                *history,
                {
                    "role": "user",
                    "content": (
                        f"{CHAT_PROMPT}\n\nCITED MATERIAL (cite only these tokens):\n{context}"
                        f"\n\nQUESTION: {body.message}"
                    ),
                },
            ]
            generation = llm.chat_traced(messages, temperature=0.15, max_tokens=900)
            reply = generation.text.strip()
            trace = AiTrace(**generation.as_dict())
        except (LLMError, LLMUnavailable) as exc:
            reply = ""
            trace = AiTrace(
                provider="offline",
                model_id="kautilya-rule-engine",
                prompt_version=llm.prompt_version,
                is_fallback=True,
                fallback_reason=f"{type(exc).__name__}: {str(exc)[:200]}",
            )
    else:
        trace = AiTrace(
            provider="offline",
            model_id="kautilya-rule-engine",
            prompt_version=llm.prompt_version,
            is_fallback=True,
            fallback_reason="No AI provider configured; deterministic retrieval-only reply used.",
        )

    if not reply:
        reply = _offline_chat(body.message, context, sources)

    generated_by = "offline" if trace.is_fallback else "llm"
    model = trace.model_id if not trace.is_fallback else llm.provider
    # Verify every citation in the answer resolves to a retrieved chunk; an
    # offline deterministic reply is built only from retrieved sources, so it is
    # validated the same way.
    validation = rag.validate_citations(reply, retrievals)
    record_event(db, action="analyst.chat", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="dossier", target_id=str(dossier.id),
                 details={"generator": generated_by, "provider": trace.provider, "retrieved": len(sources),
                          "citations_valid": validation["all_valid"]})
    db.commit()
    return ChatOut(
        reply=reply,
        sources=sources,
        model=model,
        generated_by=generated_by,
        trace=trace,
        citation_tokens=tokens,
        citation_validation=validation,
    )


def _offline_chat(question: str, context: str, sources: list[ChatSource]) -> str:
    """Deterministic, ICD 203 sectioned reply for when no LLM key is configured."""
    observed = [f"- [{source.ref}] {source.title}: {source.snippet[:240]}" for source in sources[:4]]
    machines = [f"- Retrieval returned {len(sources)} passage(s) ranked by semantic similarity."]
    assessments = ["- Offline mode performs retrieval, not assessment; no analytic judgement is offered."]
    contrary = ["None identified in the retrieved passages."]
    alternatives = ["- A retrieved passage may match the question's wording without answering it."]
    gaps = [
        "- A synthesised answer requires an LLM key; offline mode cannot reason over the passages."
        if sources
        else "- This dossier has no correlated reports, so retrieval found nothing to answer the question."
    ]
    lines = [f"Offline retrieval — cited against the question (\"{question}\").", ""]
    lines += _section("OBSERVED INFORMATION", observed)
    lines += _section("MACHINE-GENERATED OBSERVATIONS", machines)
    lines += _section("ANALYTIC ASSESSMENTS", assessments)
    lines += _section("CONTRARY INFORMATION", contrary)
    lines += _section("ALTERNATIVE EXPLANATIONS", alternatives)
    lines += _section("INFORMATION GAPS", gaps)
    return "\n".join(lines)


# ---- evidence laboratory (Phase 3) -----------------------------------------
def _frame_keys(observations: list[MediaObservation]) -> list[str]:
    keys: list[str] = []
    for observation in observations:
        if observation.observation_type not in ("scene_change", "frame_caption"):
            continue
        for key in observation.derivative_keys or []:
            if key not in keys:
                keys.append(key)
    return keys


def _processing_history(
    item: EvidenceItem,
    observations: list[MediaObservation],
    artefacts: list[DerivedArtefact],
    chunks: list[tuple[str | None, datetime]],
) -> list[ProcessingStepOut]:
    """The pipeline stages a stored original passed through, newest last.

    Every step names the engine that produced it (or 'ingest' for the platform
    itself), so a machine reading is never detached from the tool that made it.
    """
    steps: list[ProcessingStepOut] = [
        ProcessingStepOut(
            stage="ingested",
            at=item.created_at,
            engine="kautilya-intake",
            detail=f"{item.media_type} · {item.size_bytes} bytes",
        )
    ]
    by_engine: dict[str, list[MediaObservation]] = {}
    for observation in observations:
        by_engine.setdefault(observation.extraction_engine, []).append(observation)
    for engine, group in by_engine.items():
        at = min((o.created_at for o in group), default=None)
        synthetic = all(o.is_synthetic for o in group)
        steps.append(
            ProcessingStepOut(
                stage="extracted",
                at=at,
                engine=engine,
                detail=f"{len(group)} observation(s)" + (" · synthetic" if synthetic else ""),
            )
        )
    for artefact in artefacts:
        engine = artefact.tool_name + (f" {artefact.tool_version}" if artefact.tool_version else "")
        steps.append(
            ProcessingStepOut(
                stage="derived",
                at=artefact.created_at,
                engine=engine.strip(),
                detail=artefact.artefact_type,
            )
        )
    for model, at in chunks:
        steps.append(
            ProcessingStepOut(stage="indexed", at=at, engine=model or "unknown", detail="retrieval chunks")
        )
    steps.sort(key=lambda step: step.at or item.created_at)
    return steps


def _source_dependencies(db: Session, submissions: list[Submission]) -> list[SourceDependencyOut]:
    """Flag when two reports lean on the same underlying file or URL.

    Two 'independent' reports are not independent if they cite the same upload
    (identical SHA-256) or the same source URL — the analyst must see that before
    treating one as corroboration of the other.
    """
    rows: list[SourceDependencyOut] = []
    if len(submissions) < 2:
        return rows
    ids = [s.id for s in submissions]
    refs = {s.id: (s.reference_code or str(s.id)[:8]) for s in submissions}

    items = db.scalars(
        select(EvidenceItem).where(EvidenceItem.submission_id.in_(ids or [uuid.uuid4()]))
    ).all()
    by_hash: dict[str, list[uuid.UUID]] = {}
    for item in items:
        by_hash.setdefault(item.sha256, [])
        if item.submission_id not in by_hash[item.sha256]:
            by_hash[item.sha256].append(item.submission_id)
    for sha, owners in by_hash.items():
        if len(owners) >= 2:
            rows.append(
                SourceDependencyOut(
                    kind="file",
                    value=f"sha256:{sha[:12]}",
                    submission_ids=[str(o) for o in owners],
                    references=[refs.get(o, str(o)[:8]) for o in owners],
                )
            )

    by_url: dict[str, list[uuid.UUID]] = {}
    for submission in submissions:
        integrity = submission.integrity or {}
        for citation in integrity.get("citations") or []:
            url = (citation or {}).get("url") or (citation or {}).get("source")
            if not url:
                continue
            by_url.setdefault(str(url), [])
            if submission.id not in by_url[str(url)]:
                by_url[str(url)].append(submission.id)
    for url, owners in by_url.items():
        if len(owners) >= 2:
            rows.append(
                SourceDependencyOut(
                    kind="url",
                    value=url,
                    submission_ids=[str(o) for o in owners],
                    references=[refs.get(o, str(o)[:8]) for o in owners],
                )
            )
    return rows


@router.get("/dossiers/{dossier_id}/laboratory", response_model=LaboratoryOut)
def dossier_laboratory(dossier_id: uuid.UUID, analyst: User = Depends(current_field_analyst), db: Session = Depends(get_db)):
    """Everything the Evidence Laboratory needs: observations, claims, evidence
    derivatives and source-dependency flags for one dossier."""
    dossier = _get_dossier(db, dossier_id)
    submissions = _dossier_submissions(db, dossier.id)
    ids = [s.id for s in submissions]
    ref_by_submission = {s.id: s.reference_code for s in submissions}

    observations = db.scalars(
        select(MediaObservation)
        .where(MediaObservation.submission_id.in_(ids or [uuid.uuid4()]))
        .order_by(MediaObservation.timestamp_start, MediaObservation.page_number, MediaObservation.created_at)
    ).all()
    claims = db.scalars(
        select(Claim)
        .where(Claim.submission_id.in_(ids or [uuid.uuid4()]))
        .order_by(Claim.created_at)
    ).all()
    items = db.scalars(
        select(EvidenceItem)
        .where(EvidenceItem.submission_id.in_(ids or [uuid.uuid4()]))
        .order_by(EvidenceItem.created_at)
    ).all()

    observations_by_evidence: dict[uuid.UUID, list[MediaObservation]] = {}
    for observation in observations:
        observations_by_evidence.setdefault(observation.evidence_id, []).append(observation)

    item_ids = [i.id for i in items]
    artefacts_by_evidence: dict[uuid.UUID, list[DerivedArtefact]] = {}
    for artefact in db.scalars(
        select(DerivedArtefact).where(DerivedArtefact.evidence_id.in_(item_ids or [uuid.uuid4()]))
    ).all():
        artefacts_by_evidence.setdefault(artefact.evidence_id, []).append(artefact)
    chunks_by_evidence: dict[uuid.UUID, list[tuple[str | None, datetime]]] = {}
    for evidence_id, model, at in db.execute(
        select(EvidenceChunk.evidence_id, EvidenceChunk.embedding_model, func.max(EvidenceChunk.created_at))
        .where(EvidenceChunk.evidence_id.in_(item_ids or [uuid.uuid4()]))
        .group_by(EvidenceChunk.evidence_id, EvidenceChunk.embedding_model)
    ).all():
        chunks_by_evidence.setdefault(evidence_id, []).append((model, at))

    evidence_rows: list[LabEvidenceOut] = []
    for item in items:
        related = observations_by_evidence.get(item.id, [])
        frame_keys = _frame_keys(related)
        thumbnail: str | None = None
        for observation_obj in related:
            for key in observation_obj.derivative_keys or []:
                if key.endswith("thumbnail.png"):
                    thumbnail = key
                    break
            if thumbnail:
                break
        evidence_rows.append(
            LabEvidenceOut(
                id=str(item.id),
                submission_id=str(item.submission_id),
                reference_code=ref_by_submission.get(item.submission_id),
                kind=item.kind,
                media_type=item.media_type,
                original_filename=item.original_filename,
                size_bytes=item.size_bytes,
                sha256_prefix=item.sha256[:12],
                full_sha256=item.sha256,
                has_video=item.kind == "video",
                has_audio=item.kind in ("video", "audio"),
                has_pdf=item.media_type == "application/pdf" or (item.original_filename or "").lower().endswith(".pdf"),
                frame_keys=frame_keys,
                thumbnail_key=thumbnail or (frame_keys[0] if frame_keys else None),
                ingested_at=item.created_at,
                observation_count=len(related),
                processing_history=_processing_history(
                    item, related, artefacts_by_evidence.get(item.id, []), chunks_by_evidence.get(item.id, [])
                ),
            )
        )

    version = _latest_version(db, dossier.id)
    contradictions = list(((version.content if version else {}) or {}).get("open_questions") or [])

    # §13 claim-level reconciliation and §14 structured contradictions. Both are
    # proposals for the analyst: the reconciliation groups agreeing/repeated
    # claims and pairs conflicting ones; the contradiction records preserve both
    # originals and hand an open question to a human reviewer.
    recon = reconciliation.reconcile(db, submissions)
    structured = contradiction_engine.build_contradictions(db, submissions, recon)

    return LaboratoryOut(
        dossier_id=str(dossier.id),
        observations=[
            ObservationOut(
                id=str(o.id),
                observation_code=o.observation_code,
                evidence_id=str(o.evidence_id),
                submission_id=str(o.submission_id),
                reference_code=ref_by_submission.get(o.submission_id),
                modality=o.modality,
                observation_type=o.observation_type,
                media_type=o.media_type,
                timestamp_start=o.timestamp_start,
                timestamp_end=o.timestamp_end,
                page_number=o.page_number,
                observation_text=o.observation_text,
                extraction_method=o.extraction_method,
                extraction_engine=o.extraction_engine,
                epistemic_class=(o.data or {}).get("epistemic_class")
                or guardrails.classify_epistemic(o.observation_type),
                processing_version=(o.data or {}).get("pipeline_version", "kautilya-multimodal-v1"),
                confidence=o.confidence,
                review_status=o.review_status,
                is_synthetic=o.is_synthetic,
                source_sha256=o.source_sha256,
                derivative_keys=list(o.derivative_keys or []),
                data=o.data or {},
            )
            for o in observations
        ],
        claims=[
            ClaimOut(
                id=str(c.id),
                submission_id=str(c.submission_id),
                reference_code=ref_by_submission.get(c.submission_id),
                text=c.text,
                claim_type=c.claim_type,
                source_modality=c.source_modality,
                stated_certainty=c.stated_certainty,
                status=c.status,
            )
            for c in claims
        ],
        evidence=evidence_rows,
        source_dependencies=_source_dependencies(db, submissions),
        contradictions=contradictions,
        reconciliation=ReconciliationOut(
            method=recon["method"],
            limitations=recon["limitations"],
            claims=recon["claims"],
            agreements=[ReconciliationGroupOut(**row) for row in recon["agreements"]],
            repeats=[ReconciliationGroupOut(**row) for row in recon["repeats"]],
            conflicts=[ReconciliationPairOut(**row) for row in recon["conflicts"]],
            dependency_pairs=[DependencyPairOut(**row) for row in recon["dependency_pairs"]],
        ),
        structured_contradictions=[ContradictionOut(**row) for row in structured],
        contradiction_summary=contradiction_engine.summarize(structured),
        counts={
            "reports": len(submissions),
            "evidence": len(items),
            "observations": len(observations),
            "claims": len(claims),
            "synthetic_observations": sum(1 for o in observations if o.is_synthetic),
            "transcript_segments": sum(1 for o in observations if o.observation_type == "transcript_segment"),
            "ocr_lines": sum(1 for o in observations if o.observation_type in ("ocr_line", "document_page", "document_text")),
            "frames": sum(len(row.frame_keys) for row in evidence_rows),
            "agreements": len(recon["agreements"]),
            "repeats": len(recon["repeats"]),
            "claim_conflicts": len(recon["conflicts"]),
            "genuine_contradictions": sum(1 for r in structured if r["is_genuine"]),
            "awaiting_review": sum(1 for o in observations if o.review_status == "machine_generated"),
            "reviewed_observations": sum(1 for o in observations if o.review_status == "analyst_reviewed"),
            "corrected_observations": sum(1 for o in observations if o.review_status == "analyst_corrected"),
            "rejected_observations": sum(1 for o in observations if o.review_status == "rejected"),
        },
    )


# ---- relationship explorer (Phase 4 §17) -----------------------------------
@router.get("/dossiers/{dossier_id}/graph", response_model=DossierGraphOut)
def dossier_graph(dossier_id: uuid.UUID, analyst: User = Depends(current_field_analyst), db: Session = Depends(get_db)):
    """The interactive relationship graph for a dossier: reports, evidence,
    claims and every typed relationship between them."""
    dossier = _get_dossier(db, dossier_id)
    submissions = _dossier_submissions(db, dossier.id)
    graph = reporting.build_graph(db, [s.id for s in submissions], dossier.id)
    return DossierGraphOut(
        dossier_id=str(dossier.id),
        nodes=[GraphNodeOut(**node) for node in graph["nodes"]],
        edges=[GraphEdgeOut(**edge) for edge in graph["edges"]],
        counts=graph["counts"],
        notices=graph["notices"],
    )


# ---- dossier workspace and timeline (Phase 4 §18) --------------------------
@router.get("/dossiers/{dossier_id}/workspace", response_model=WorkspaceOut)
def dossier_workspace(dossier_id: uuid.UUID, analyst: User = Depends(current_field_analyst), db: Session = Depends(get_db)):
    dossier = _get_dossier(db, dossier_id)
    submissions = _dossier_submissions(db, dossier.id)
    workspace = reporting.build_workspace(db, dossier.id, submissions)
    return WorkspaceOut(
        dossier_id=str(dossier.id),
        timeline=[TimelineEntryOut(**row) for row in workspace["timeline"]],
        notes=[NoteOut(**row) for row in workspace["notes"]],
        decisions=[DecisionOut(**row) for row in workspace["decisions"]],
        activity=[ActivityOut(**row) for row in workspace["activity"]],
        provenance=workspace["provenance"],
        counts=workspace["counts"],
    )


@router.post("/dossiers/{dossier_id}/notes", response_model=NoteOut, status_code=201)
def add_note(
    dossier_id: uuid.UUID,
    body: NoteCreate,
    analyst: User = Depends(current_field_analyst),
    db: Session = Depends(get_db),
):
    dossier = _get_dossier(db, dossier_id)
    note = AnalystNote(id=uuid.uuid4(), dossier_id=dossier.id, author_id=analyst.id, body=body.body.strip())
    db.add(note)
    record_event(db, action="analyst.note_added", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="dossier", target_id=str(dossier.id),
                 details={"length": len(note.body)})
    db.commit()
    db.refresh(note)
    return NoteOut(
        id=str(note.id),
        author_id=str(note.author_id) if note.author_id else None,
        author_name=analyst.display_name,
        body=note.body,
        created_at=note.created_at,
    )


# ---- observation verification workflow -------------------------------------
@router.post("/dossiers/{dossier_id}/observations/{observation_id}/review", response_model=ObservationOut)
def review_observation(
    dossier_id: uuid.UUID,
    observation_id: uuid.UUID,
    body: ObservationReviewRequest,
    analyst: User = Depends(current_field_analyst),
    db: Session = Depends(get_db),
):
    """Record an analyst's verification decision on a machine observation.

    Machine readings start as ``machine_generated`` and await human review. The
    analyst can mark one reviewed, correct its text (the original is preserved
    in ``data.analyst_original_text``) or reject it. Identity/threat conclusions
    are never produced automatically; this is the only place a human promotes an
    observation to a trusted reading, and every decision is audited.
    """
    dossier = _get_dossier(db, dossier_id)
    observation = db.get(MediaObservation, observation_id)
    if observation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Observation not found.")
    submission = db.get(Submission, observation.submission_id)
    if submission is None or submission.dossier_id != dossier.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Observation is not part of this dossier.")

    prior_status = observation.review_status
    data = dict(observation.data or {})
    data["epistemic_class"] = data.get("epistemic_class") or guardrails.classify_epistemic(
        observation.observation_type
    )
    if body.status == "analyst_corrected":
        corrected = (body.corrected_text or "").strip()
        if not corrected:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="corrected_text is required when marking an observation corrected.",
            )
        safe, redacted = guardrails.scrub(corrected)
        if redacted:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The corrected text breaches the attribution guardrail.",
            )
        data.setdefault("analyst_original_text", observation.observation_text)
        observation.observation_text = safe[:8000]
    if body.note:
        data["analyst_review_note"] = body.note.strip()[:2000]
    data["reviewed_by"] = analyst.display_name
    data["reviewed_at"] = datetime.now(timezone.utc).isoformat()
    observation.data = data
    observation.review_status = body.status
    db.add(observation)
    record_event(
        db,
        action="analyst.observation_reviewed",
        actor_service="analyst-workstation",
        actor_id=analyst.id,
        target_type="media_observation",
        target_id=str(observation.id),
        purpose=body.note,
        details={
            "dossier_id": str(dossier.id),
            "status": body.status,
            "prior_status": prior_status,
            "epistemic_class": data["epistemic_class"],
        },
    )
    db.commit()
    db.refresh(observation)
    ref = None
    if submission is not None:
        ref = submission.reference_code
    return ObservationOut(
        id=str(observation.id),
        observation_code=observation.observation_code,
        evidence_id=str(observation.evidence_id),
        submission_id=str(observation.submission_id),
        reference_code=ref,
        modality=observation.modality,
        observation_type=observation.observation_type,
        media_type=observation.media_type,
        timestamp_start=observation.timestamp_start,
        timestamp_end=observation.timestamp_end,
        page_number=observation.page_number,
        observation_text=observation.observation_text,
        extraction_method=observation.extraction_method,
        extraction_engine=observation.extraction_engine,
        epistemic_class=data.get("epistemic_class") or guardrails.classify_epistemic(
            observation.observation_type
        ),
        processing_version=data.get("pipeline_version", "kautilya-multimodal-v1"),
        confidence=observation.confidence,
        review_status=observation.review_status,
        is_synthetic=observation.is_synthetic,
        source_sha256=observation.source_sha256,
        derivative_keys=list(observation.derivative_keys or []),
        data=observation.data or {},
    )


# ---- PDF briefing export (Phase 4 §19) -------------------------------------
@router.get("/dossiers/{dossier_id}/export.pdf")
def export_pdf(dossier_id: uuid.UUID, analyst: User = Depends(current_field_analyst), db: Session = Depends(get_db)):
    dossier = _get_dossier(db, dossier_id)
    submissions = _dossier_submissions(db, dossier.id)
    try:
        pdf = reporting.render_pdf(db, dossier, submissions)
    except ImportError as exc:  # reportlab is a declared dependency
        raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, detail="PDF generation is unavailable (reportlab not installed).") from exc
    record_event(db, action="analyst.export_pdf", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="dossier", target_id=str(dossier.id),
                 details={"reports": len(submissions)})
    db.commit()
    filename = f"icd203-{str(dossier.id)[:8]}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


_DERIVATIVE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")


@router.get("/evidence/{evidence_id}/derivative/{name}")
def evidence_derivative(evidence_id: uuid.UUID, name: str, analyst: User = Depends(current_field_analyst), db: Session = Depends(get_db)):
    """Stream a stored derivative (keyframe/thumbnail) for an evidence item.

    The name is validated and confined to that item's own ``derivatives/`` prefix,
    so a derivative URL can never be used to read another item's bytes.
    """
    item = db.get(EvidenceItem, evidence_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Evidence not found.")
    if not _DERIVATIVE_NAME.match(name):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Derivative not found.")
    key = f"derivatives/{evidence_id}/{name}"
    try:
        data = get_store().get_bytes(key)
    except Exception as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Derivative not found.") from exc
    media_type = "image/png" if name.endswith(".png") else "application/octet-stream"
    return Response(content=data, media_type=media_type, headers={"Cache-Control": "no-store"})


# ---- link decisions --------------------------------------------------------
@router.post("/dossiers/{dossier_id}/links/{link_id}/decision", response_model=LinkDecisionOut)
def decide_link(
    dossier_id: uuid.UUID,
    link_id: uuid.UUID,
    body: LinkDecisionRequest,
    analyst: User = Depends(current_field_analyst),
    db: Session = Depends(get_db),
):
    decision = body.decision.strip().lower()
    if decision not in ("accepted", "rejected"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Decision must be 'accepted' or 'rejected'.")

    dossier = _get_dossier(db, dossier_id)
    link = db.get(SubmissionLink, link_id)
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Link not found.")

    prior = {"status": link.status, "score": link.score}
    link.status = decision
    link.decided_by = analyst.id
    db.add(
        AnalystDecision(
            id=uuid.uuid4(),
            actor_id=analyst.id,
            action=f"link.{decision}",
            target_type="submission_link",
            target_id=link.id,
            rationale=body.rationale,
            prior_state=prior,
            new_state={"status": decision},
        )
    )
    record_event(db, action="analyst.link_decision", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="submission_link", target_id=str(link.id),
                 purpose=body.rationale, details={"decision": decision})
    db.flush()
    clustering.rebuild_dossiers(db, submission_ids=[link.submission_a_id, link.submission_b_id])
    db.commit()
    return LinkDecisionOut(link_id=link.id, status=link.status, decided_by=link.decided_by)


# ---- flood alerts ----------------------------------------------------------
@router.get("/analyst/flood-alerts", response_model=list[FloodAlertOut])
def flood_alerts(analyst: User = Depends(current_field_analyst), db: Session = Depends(get_db)):
    alerts = db.scalars(
        select(AnalysisResult)
        .where(AnalysisResult.analysis_type == "flood_detection")
        .order_by(AnalysisResult.created_at.desc())
        .limit(50)
    ).all()
    return [
        FloodAlertOut(
            id=alert.id,
            created_at=alert.created_at,
            location=(alert.inputs or {}).get("location"),
            count=(alert.inputs or {}).get("count", 0),
            assessment=(alert.outputs or {}).get("assessment", ""),
            submission_ids=(alert.outputs or {}).get("submission_ids", []),
            rule_version=alert.rule_version,
            confidence=alert.confidence,
            limitations=alert.limitations,
        )
        for alert in alerts
    ]


# ---- OSINT -----------------------------------------------------------------
@router.post("/analyst/osint/search", response_model=OsintOut)
def osint_search(
    body: OsintRequest,
    analyst: User = Depends(current_field_analyst),
    db: Session = Depends(get_db),
):
    result = osint.collect(db, body.query, limit=body.limit)
    record_event(db, action="analyst.osint_search", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="collector_run", target_id=str(result.get("run_id")),
                 details={"query": body.query, "count": result.get("count", 0)})
    db.commit()
    return OsintOut(**result)


# ---- evidence download -----------------------------------------------------
@router.get("/evidence/{evidence_id}/content")
def evidence_content(evidence_id: uuid.UUID, analyst: User = Depends(current_field_analyst), db: Session = Depends(get_db)):
    item = db.get(EvidenceItem, evidence_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Evidence not found.")
    try:
        data = get_store().get_bytes(item.storage_key)
    except Exception as exc:  # storage unavailable
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="Evidence storage is unavailable.") from exc
    record_event(db, action="analyst.evidence_access", actor_service="analyst-workstation",
                 actor_id=analyst.id, target_type="evidence_item", target_id=str(item.id),
                 details={"media_type": item.media_type, "sha256_prefix": item.sha256[:12]})
    db.commit()
    filename = item.original_filename or f"{item.id}"
    return Response(
        content=data,
        media_type=item.media_type,
        headers={"Content-Disposition": f'inline; filename="{filename}"', "Cache-Control": "no-store"},
    )
