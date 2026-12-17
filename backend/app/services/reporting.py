"""Reporting service for the analyst workstation (Phase 4 §17–§19).

Three related builders live here, all read-only:

* ``build_graph`` — the relationship-explorer graph (reports, evidence, claims,
  correlations, source dependencies and contradictions as typed edges).
* ``build_workspace`` — the dossier timeline (four separate clocks), analyst
  notes, human decisions, activity history and provenance links.
* ``render_pdf`` — a server-side ICD 203 PDF briefing that preserves the
  distinction between original evidence, machine observations and analyst
  assessments.

Nothing here mutates state: the graph and workspace are derived views, and the
PDF is composed from already-stored material.
"""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis import reconciliation
from app.analysis import contradictions as contradiction_engine
from app.analysis.gazetteer import CATEGORY_LABELS
from app.db.models import (
    AnalysisResult,
    AnalystDecision,
    AnalystNote,
    AuditEvent,
    Claim,
    DossierVersion,
    EvidenceItem,
    MediaObservation,
    Submission,
    SubmissionLink,
    User,
)

# ---- shared helpers --------------------------------------------------------
_MACHINE_PROPOSED = {"candidate", "machine_matched"}


def _ref(submission: Submission) -> str:
    return submission.reference_code or str(submission.id)[:8]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _signal_summary(signals: dict, score: float) -> str:
    parts = [f"{key.replace('_', ' ')}={value}" for key, value in (signals or {}).items()]
    base = f"Correlation score {score:.2f}"
    return f"{base} — {', '.join(parts)}." if parts else f"{base}."


def _load_evidence(db: Session, submissions: list[Submission]) -> list[EvidenceItem]:
    ids = [s.id for s in submissions]
    return list(
        db.scalars(
            select(EvidenceItem)
            .where(EvidenceItem.submission_id.in_(ids or [uuid.uuid4()]))
            .order_by(EvidenceItem.created_at)
        ).all()
    )


def _load_claims(db: Session, submissions: list[Submission], cap: int = 300) -> list[Claim]:
    ids = [s.id for s in submissions]
    return list(
        db.scalars(
            select(Claim)
            .where(Claim.submission_id.in_(ids or [uuid.uuid4()]))
            .order_by(Claim.created_at)
            .limit(cap)
        ).all()
    )


# ---- §17 relationship graph ------------------------------------------------
def build_graph(db: Session, submission_ids: list[uuid.UUID] | None = None, dossier_id: uuid.UUID | None = None) -> dict:
    """Assemble the interactive relationship graph for a dossier."""
    submissions = _submissions(db, submission_ids)
    refs = {s.id: _ref(s) for s in submissions}
    nodes: list[dict] = []
    edges: list[dict] = []
    notices: list[str] = []

    if dossier_id is not None:
        nodes.append(
            {
                "id": f"dossier:{dossier_id}",
                "kind": "dossier",
                "label": "Dossier",
                "subtitle": None,
                "status": None,
                "meta": {},
            }
        )

    for submission in submissions:
        nodes.append(
            {
                "id": f"report:{submission.id}",
                "kind": "report",
                "label": refs[submission.id],
                "subtitle": submission.title,
                "status": submission.status,
                "meta": {
                    "category": CATEGORY_LABELS.get(submission.category or "", submission.category),
                    "location": submission.incident_location,
                    "incident_at": _iso(submission.incident_at),
                },
            }
        )
        if dossier_id is not None:
            edges.append(
                _edge(
                    f"dossier:{dossier_id}", f"report:{submission.id}", "membership",
                    label="member of",
                    explanation="This report is a member of the dossier.",
                    human_confirmed=True,
                )
            )

    evidence = _load_evidence(db, submissions)
    for item in evidence:
        nodes.append(
            {
                "id": f"evidence:{item.id}",
                "kind": "evidence",
                "label": item.original_filename or f"{item.kind} artefact",
                "subtitle": f"{item.kind} · {item.media_type}",
                "status": None,
                "meta": {"sha256_prefix": item.sha256[:12], "size_bytes": item.size_bytes},
            }
        )
        edges.append(
            _edge(
                f"report:{item.submission_id}", f"evidence:{item.id}", "evidence",
                label="supplies evidence",
                explanation="This original file is attached to the report.",
                human_confirmed=True,
            )
        )

    claims = _load_claims(db, submissions)
    for claim in claims:
        nodes.append(
            {
                "id": f"claim:{claim.id}",
                "kind": "claim",
                "label": claim.text[:90] + ("…" if len(claim.text) > 90 else ""),
                "subtitle": f"{claim.claim_type} · {claim.source_modality}",
                "status": claim.status,
                "meta": {"stated_certainty": claim.stated_certainty},
            }
        )
        edges.append(
            _edge(
                f"report:{claim.submission_id}", f"claim:{claim.id}", "claim",
                label="asserts",
                explanation="A machine-extracted claim drawn from this report.",
                machine_proposed=True,
            )
        )

    # Correlation links (machine proposals and human decisions kept apart).
    links = db.scalars(
        select(SubmissionLink).where(
            SubmissionLink.submission_a_id.in_([s.id for s in submissions] or [uuid.uuid4()]),
            SubmissionLink.submission_b_id.in_([s.id for s in submissions] or [uuid.uuid4()]),
        )
    ).all()
    for link in links:
        status = link.status
        confirmed = status == "accepted"
        proposed = status in _MACHINE_PROPOSED
        relationship = (link.signals or {}).get("relationship")
        edges.append(
            _edge(
                f"report:{link.submission_a_id}", f"report:{link.submission_b_id}", "correlation",
                label=relationship or "correlated",
                status=status,
                machine_proposed=proposed,
                human_confirmed=confirmed,
                explanation=_signal_summary(link.signals or {}, link.score),
                meta={
                    "score": round(link.score, 3),
                    "relationship": relationship,
                    "counter_evidence": link.counter_evidence or [],
                },
            )
        )

    # Source dependencies: two reports leaning on the same identical file.
    owners_by_hash: dict[str, list[uuid.UUID]] = {}
    for item in evidence:
        owners_by_hash.setdefault(item.sha256, [])
        if item.submission_id not in owners_by_hash[item.sha256]:
            owners_by_hash[item.sha256].append(item.submission_id)
    for sha, owners in owners_by_hash.items():
        if len(owners) < 2:
            continue
        for i in range(len(owners)):
            for j in range(i + 1, len(owners)):
                edges.append(
                    _edge(
                        f"report:{owners[i]}", f"report:{owners[j]}", "source_dependency",
                        label="shared source",
                        explanation=(
                            f"Both reports contain the identical file sha256:{sha[:12]} — a shared "
                            "source dependency, not independent corroboration."
                        ),
                        machine_proposed=True,
                    )
                )

    # Contradictions detected by the §14 engine.
    recon = reconciliation.reconcile(db, submissions)
    structured = contradiction_engine.build_contradictions(db, submissions, recon)
    for record in structured:
        left_report = record["left"].get("submission_id")
        right_report = record["right"].get("submission_id")
        if not left_report or not right_report or left_report == right_report:
            continue
        edges.append(
            _edge(
                f"report:{left_report}", f"report:{right_report}", "contradiction",
                label=record["kind"],
                status=record["status"],
                machine_proposed=True,
                explanation=record.get("reason") or "Claims about the same subject conflict.",
                meta={"contradiction_id": record["id"], "is_genuine": record["is_genuine"]},
            )
        )

    if len(claims) >= 300:
        notices.append("The claim layer is capped at 300 nodes; the count shown is a lower bound.")

    counts = {
        "reports": len(submissions),
        "evidence": len(evidence),
        "claims": len(claims),
        "correlations": len(links),
        "source_dependencies": sum(1 for e in edges if e["kind"] == "source_dependency"),
        "contradictions": sum(1 for e in edges if e["kind"] == "contradiction"),
    }
    return {"nodes": nodes, "edges": edges, "counts": counts, "notices": notices}


def _edge(
    source: str,
    target: str,
    kind: str,
    *,
    label: str,
    status: str | None = None,
    machine_proposed: bool = False,
    human_confirmed: bool = False,
    explanation: str | None = None,
    meta: dict | None = None,
) -> dict:
    return {
        "id": f"{kind}:{source}->{target}",
        "source": source,
        "target": target,
        "kind": kind,
        "label": label,
        "status": status,
        "machine_proposed": machine_proposed,
        "human_confirmed": human_confirmed,
        "explanation": explanation,
        "meta": meta or {},
    }


def _submissions(db: Session, submission_ids: list[uuid.UUID] | None) -> list[Submission]:
    if not submission_ids:
        return []
    return list(
        db.scalars(
            select(Submission).where(Submission.id.in_(submission_ids)).order_by(Submission.incident_at)
        ).all()
    )


# ---- §18 dossier workspace -------------------------------------------------
def _source_published_at(submission: Submission) -> datetime | None:
    """Best-effort publication time of an open-source citation, if recorded."""
    for citation in (submission.integrity or {}).get("citations") or []:
        raw = (citation or {}).get("published") or (citation or {}).get("published_at")
        if not raw:
            continue
        try:
            parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        return parsed
    return None


def _name_map(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = db.scalars(select(User).where(User.id.in_(ids))).all()
    return {user.id: user.display_name for user in rows}


def build_workspace(db: Session, dossier_id: uuid.UUID, submissions: list[Submission]) -> dict:
    ids = [s.id for s in submissions]

    processed_rows = db.execute(
        select(MediaObservation.submission_id, func.max(MediaObservation.created_at))
        .where(MediaObservation.submission_id.in_(ids or [uuid.uuid4()]))
        .group_by(MediaObservation.submission_id)
    ).all()
    processed_at = {row[0]: row[1] for row in processed_rows}

    timeline = [
        {
            "submission_id": str(s.id),
            "reference_code": s.reference_code,
            "title": s.title,
            "category": s.category,
            "category_label": CATEGORY_LABELS.get(s.category or "", s.category),
            "location": s.incident_location,
            "status": s.status,
            "event_reported_at": s.incident_at,
            "source_published_at": _source_published_at(s),
            "submitted_at": s.received_at,
            "processed_at": processed_at.get(s.id),
        }
        for s in submissions
    ]

    notes = db.scalars(
        select(AnalystNote).where(AnalystNote.dossier_id == dossier_id).order_by(AnalystNote.created_at.desc())
    ).all()
    note_authors = _name_map(db, {n.author_id for n in notes if n.author_id})

    links = db.scalars(
        select(SubmissionLink).where(
            SubmissionLink.submission_a_id.in_(ids or [uuid.uuid4()]),
            SubmissionLink.submission_b_id.in_(ids or [uuid.uuid4()]),
        )
    ).all()
    link_ids = {str(link.id) for link in links}

    decisions = [
        d
        for d in db.scalars(select(AnalystDecision).order_by(AnalystDecision.created_at.desc()).limit(200)).all()
        if str(d.target_id) in link_ids or str(d.target_id) == str(dossier_id)
    ]
    decision_actors = _name_map(db, {d.actor_id for d in decisions if d.actor_id})

    target_ids = link_ids | {str(dossier_id)}
    activity = [
        event
        for event in db.scalars(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(300)).all()
        if (event.target_id in target_ids)
        or (event.target_type == "dossier" and event.target_id == str(dossier_id))
    ]

    provenance = [
        {"kind": "report", "id": str(s.id), "label": s.title or "Untitled report", "reference_code": s.reference_code}
        for s in submissions
    ]

    return {
        "timeline": timeline,
        "notes": [
            {
                "id": str(n.id),
                "author_id": str(n.author_id) if n.author_id else None,
                "author_name": note_authors.get(n.author_id) if n.author_id else None,
                "body": n.body,
                "created_at": n.created_at,
            }
            for n in notes
        ],
        "decisions": [
            {
                "id": str(d.id),
                "actor_id": str(d.actor_id) if d.actor_id else None,
                "actor_name": decision_actors.get(d.actor_id) if d.actor_id else None,
                "action": d.action,
                "target_type": d.target_type,
                "target_id": str(d.target_id),
                "rationale": d.rationale,
                "prior_state": d.prior_state,
                "new_state": d.new_state,
                "created_at": d.created_at,
            }
            for d in decisions[:100]
        ],
        "activity": [
            {
                "seq": event.seq,
                "occurred_at": event.occurred_at,
                "actor_service": event.actor_service,
                "action": event.action,
                "target_type": event.target_type,
                "target_id": event.target_id,
                "details": event.details or {},
            }
            for event in activity[:60]
        ],
        "provenance": provenance,
        "counts": {
            "reports": len(submissions),
            "notes": len(notes),
            "decisions": len(decisions),
            "activity": len(activity),
        },
    }


# ---- §19 PDF briefing export -----------------------------------------------
def render_pdf(db: Session, dossier, submissions: list[Submission]) -> bytes:
    """Compose a server-side ICD 203 PDF briefing.

    Sections: header, analytic narrative (the latest generated debrief), then
    clearly separated appendices for machine observations, extracted claims,
    evidence index, source dependencies, contradictions, the timeline, human
    decisions and activity history.
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    version = db.scalar(
        select(DossierVersion).where(DossierVersion.dossier_id == dossier.id).order_by(DossierVersion.version.desc()).limit(1)
    )
    content = (version.content if version else {}) or {}

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle("KTitle", parent=styles["Title"], fontSize=18, spaceAfter=6))
    styles.add(ParagraphStyle("KH", parent=styles["Heading2"], fontSize=12, spaceBefore=10, spaceAfter=4))
    styles.add(ParagraphStyle("KBody", parent=styles["BodyText"], fontSize=9.5, leading=13))
    styles.add(ParagraphStyle("KSmall", parent=styles["BodyText"], fontSize=8, leading=11, textColor=colors.HexColor("#444444")))

    def esc(text: str) -> str:
        return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    flow: list = []
    flow.append(Paragraph("ICD 203 — Analytic Dossier Briefing", styles["KTitle"]))
    flow.append(Paragraph(esc(dossier.title), styles["KH"]))
    meta_rows = [
        ["Classification", dossier.classification],
        ["Status", f"{dossier.status} · v{dossier.version}"],
        ["Reports", str(len(submissions))],
        ["Exported", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")],
        ["Produced by", "KAUTILYA ATOIU — Analyst Workstation"],
    ]
    table = Table(meta_rows, colWidths=[35 * mm, 130 * mm])
    table.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    flow.append(table)
    flow.append(Spacer(1, 6 * mm))

    # Analytic narrative — the latest stored debrief, or an explicit absence note.
    debrief = db.scalar(
        select(AnalysisResult)
        .where(AnalysisResult.dossier_id == dossier.id, AnalysisResult.analysis_type == "debrief")
        .order_by(AnalysisResult.created_at.desc())
        .limit(1)
    )
    flow.append(Paragraph("Analytic narrative (analyst assessment)", styles["KH"]))
    if debrief is not None:
        assumptions = debrief.assumptions or {}
        flow.append(Paragraph(
            esc(f"Generated by {assumptions.get('generator', 'unknown')} · model {assumptions.get('model', '—')} "
                f"· prompt {assumptions.get('prompt_version', '—')} · {debrief.created_at.strftime('%Y-%m-%d %H:%M UTC')}"),
            styles["KSmall"],
        ))
        for line in (debrief.outputs or {}).get("narrative", "").splitlines():
            flow.append(Paragraph(esc(line) or "&nbsp;", styles["KBody"]))
    else:
        flow.append(Paragraph("No debrief has been generated for this dossier.", styles["KBody"]))

    flow.append(PageBreak())

    # Appendix A — machine-generated observations.
    observations = db.scalars(
        select(MediaObservation)
        .where(MediaObservation.submission_id.in_([s.id for s in submissions] or [uuid.uuid4()]))
        .order_by(MediaObservation.timestamp_start, MediaObservation.page_number)
    ).all()
    flow.append(Paragraph("Appendix A — Machine-generated observations", styles["KH"]))
    flow.append(Paragraph(
        "Deterministic or extraction-tool readings. Synthetic rows are clearly marked and are never evidence.",
        styles["KSmall"],
    ))
    for o in observations[:400]:
        loc = f"@{o.timestamp_start:.0f}s" if o.timestamp_start is not None else (f"p.{o.page_number}" if o.page_number is not None else "")
        flag = " [synthetic]" if o.is_synthetic else ""
        flow.append(Paragraph(
            esc(f"[{o.observation_code}] {loc} ({o.extraction_engine}{flag}) {o.observation_text[:300]}"),
            styles["KBody"],
        ))

    # Appendix B — extracted claims.
    flow.append(Paragraph("Appendix B — Extracted claims", styles["KH"]))
    claims = _load_claims(db, submissions)
    refs = {s.id: _ref(s) for s in submissions}
    for c in claims:
        flow.append(Paragraph(
            esc(f"[{refs.get(c.submission_id, '—')}] ({c.claim_type}/{c.source_modality}) {c.text[:400]}"),
            styles["KBody"],
        ))

    flow.append(PageBreak())

    # Appendix C — evidence index and provenance.
    flow.append(Paragraph("Appendix C — Evidence index", styles["KH"]))
    evidence = _load_evidence(db, submissions)
    for item in evidence:
        flow.append(Paragraph(
            esc(f"[{refs.get(item.submission_id, '—')}] {item.original_filename or item.kind} · "
                f"{item.media_type} · {item.size_bytes} bytes · sha256:{item.sha256[:16]}…"),
            styles["KSmall"],
        ))

    # Appendix D — source dependencies.
    flow.append(Paragraph("Appendix D — Source dependencies (not corroboration)", styles["KH"]))
    deps = content.get("source_dependencies") or []
    owners: dict[str, list[str]] = {}
    for item in evidence:
        owners.setdefault(item.sha256, [])
        if refs.get(item.submission_id) not in owners[item.sha256]:
            owners[item.sha256].append(refs.get(item.submission_id, ""))
    shared = {sha: r for sha, r in owners.items() if len(r) >= 2}
    if not shared:
        flow.append(Paragraph("None detected — linked reports appear to draw on independent files.", styles["KBody"]))
    for sha, r in shared.items():
        flow.append(Paragraph(esc(f"sha256:{sha[:12]} shared by {', '.join(r)}"), styles["KBody"]))
    for dep in deps:
        flow.append(Paragraph(esc(f"{dep.get('kind')}: {dep.get('value')} — {', '.join(dep.get('references', []))}"), styles["KBody"]))

    # Appendix E — contradictions.
    flow.append(Paragraph("Appendix E — Contradictory information", styles["KH"]))
    open_questions = content.get("open_questions") or []
    if not open_questions:
        flow.append(Paragraph("None flagged.", styles["KBody"]))
    for q in open_questions:
        flow.append(Paragraph(esc(f"• {q}"), styles["KBody"]))

    flow.append(PageBreak())

    # Appendix F — timeline (four clocks).
    flow.append(Paragraph("Appendix F — Timeline", styles["KH"]))
    workspace = build_workspace(db, dossier.id, submissions)
    for entry in workspace["timeline"]:
        def fmt(dt: datetime | None) -> str:
            return dt.strftime("%Y-%m-%d %H:%M") if dt else "—"
        flow.append(Paragraph(
            esc(
                f"[{entry['reference_code'] or '—'}] {entry['title'] or 'Untitled'}\n"
                f"    event: {fmt(entry['event_reported_at'])} · published: {fmt(entry['source_published_at'])} · "
                f"submitted: {fmt(entry['submitted_at'])} · processed: {fmt(entry['processed_at'])}"
            ),
            styles["KSmall"],
        ))

    # Appendix G — human decisions.
    flow.append(Paragraph("Appendix G — Human decision history", styles["KH"]))
    if not workspace["decisions"]:
        flow.append(Paragraph("No analyst decisions recorded.", styles["KBody"]))
    for d in workspace["decisions"]:
        flow.append(Paragraph(
            esc(f"{d['created_at'].strftime('%Y-%m-%d %H:%M')} · {d['actor_name'] or 'analyst'} · {d['action']} · {d['rationale']}"),
            styles["KBody"],
        ))

    # Appendix H — activity history.
    flow.append(Paragraph("Appendix H — Activity history", styles["KH"]))
    for a in workspace["activity"][:40]:
        flow.append(Paragraph(
            esc(f"{a['occurred_at'].strftime('%Y-%m-%d %H:%M')} · {a['action']} · {a['actor_service'] or 'system'}"),
            styles["KSmall"],
        ))

    flow.append(Spacer(1, 4 * mm))
    flow.append(Paragraph(
        "Original evidence is never modified. Machine-generated observations and analytic assessments are "
        "kept strictly apart in this briefing.",
        styles["KSmall"],
    ))

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, title=f"ICD203 {dossier.title}", author="KAUTILYA")
    doc.build(flow)
    return buffer.getvalue()
