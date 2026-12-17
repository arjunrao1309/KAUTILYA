"""Clustering: turn strong cross-report links into dossiers with unified reports.

Connected submissions (by machine-matched links) are grouped; each group becomes
one dossier whose latest version holds the consolidated picture — counts,
timeline, entities, evidence index and the contradictions the grinder surfaced.
"""
from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.analysis.admiralty import rate_dossier
from app.analysis.gazetteer import CATEGORY_LABELS, geocode
from app.core.config import settings
from app.db.models import (
    AnalysisResult,
    AnalystNote,
    Claim,
    ClaimEntity,
    Dossier,
    DossierVersion,
    Entity,
    EntityRelationship,
    EvidenceChunk,
    EvidenceItem,
    Submission,
    SubmissionLink,
)


# Bump when the dossier content shape changes so stale versions are rebuilt.
CONTENT_SCHEMA = "dossier-content-v2"


class _UnionFind:
    def __init__(self, items: list[uuid.UUID]) -> None:
        self.parent = {item: item for item in items}

    def find(self, item: uuid.UUID) -> uuid.UUID:
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != root:
            self.parent[item], item = root, self.parent[item]
        return root

    def union(self, a: uuid.UUID, b: uuid.UUID) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _groups(db: Session) -> list[list[uuid.UUID]]:
    # A pair joins a dossier when the engine is confident (score above the machine
    # threshold and not rejected) or when an analyst has explicitly accepted it.
    links = db.scalars(
        select(SubmissionLink).where(
            or_(
                SubmissionLink.status == "accepted",
                and_(
                    SubmissionLink.score >= settings.link_machine_threshold,
                    SubmissionLink.status != "rejected",
                ),
            )
        )
    ).all()
    links = [link for link in links if link.status != "rejected"]
    if not links:
        return []

    nodes = {link.submission_a_id for link in links} | {link.submission_b_id for link in links}
    union = _UnionFind(sorted(nodes))
    for link in links:
        union.union(link.submission_a_id, link.submission_b_id)

    buckets: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for node in nodes:
        buckets[union.find(node)].append(node)
    return [sorted(group) for group in buckets.values() if len(group) >= 2]


def _entity_counts(db: Session, submission_ids: list[uuid.UUID]) -> tuple[Counter, dict[uuid.UUID, Entity], dict[uuid.UUID, set[uuid.UUID]]]:
    rows = db.execute(
        select(Claim.submission_id, Entity)
        .join(ClaimEntity, ClaimEntity.claim_id == Claim.id)
        .join(Entity, Entity.id == ClaimEntity.entity_id)
        .where(Claim.submission_id.in_(submission_ids))
    ).all()
    counts: Counter = Counter()
    entities: dict[uuid.UUID, Entity] = {}
    per_submission: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for submission_id, entity in rows:
        counts[entity.id] += 1
        entities[entity.id] = entity
        per_submission[submission_id].add(entity.id)
    return counts, entities, per_submission


def _unified_content(db: Session, submissions: list[Submission]) -> dict:
    ids = [s.id for s in submissions]
    categories = Counter(s.category or "other" for s in submissions)
    locations = sorted({s.incident_location for s in submissions if s.incident_location})
    timeline = sorted(
        (
            {
                "submission_id": str(s.id),
                "reference_code": s.reference_code,
                "title": s.title,
                "category": s.category,
                "incident_at": s.incident_at.isoformat() if s.incident_at else None,
                "location": s.incident_location,
            }
            for s in submissions
        ),
        key=lambda row: row["incident_at"] or "",
    )
    evidence = db.scalars(select(EvidenceItem).where(EvidenceItem.submission_id.in_(ids))).all()
    evidence_index = [
        {
            "evidence_id": str(item.id),
            "submission_id": str(item.submission_id),
            "kind": item.kind,
            "media_type": item.media_type,
            "original_filename": item.original_filename,
            "size_bytes": item.size_bytes,
            "sha256_prefix": item.sha256[:12],
        }
        for item in evidence
    ]
    counts, entities, per_submission = _entity_counts(db, ids)
    top_entities = [
        {
            "entity_id": str(entity_id),
            "type": entities[entity_id].entity_type,
            "label": entities[entity_id].canonical_label,
            "mentions": mention_count,
        }
        for entity_id, mention_count in counts.most_common(15)
    ]

    links = db.scalars(
        select(SubmissionLink).where(
            SubmissionLink.submission_a_id.in_(ids),
            SubmissionLink.submission_b_id.in_(ids),
        )
    ).all()
    reference_by_id = {s.id: s.reference_code for s in submissions}
    corroboration = [
        {
            "link_id": str(link.id),
            "a": str(link.submission_a_id),
            "b": str(link.submission_b_id),
            "a_reference": reference_by_id.get(link.submission_a_id),
            "b_reference": reference_by_id.get(link.submission_b_id),
            "score": round(link.score, 3),
            "status": link.status,
            "relationship": (link.signals or {}).get("relationship", "independent"),
            "independent_corroboration": (link.signals or {}).get("independent_corroboration", True),
            "signals": link.signals,
        }
        for link in sorted(links, key=lambda link: link.score, reverse=True)
    ]
    # A shared-source link (identical SHA-256 on both sides) is a dependency, not
    # corroboration: the two reports cannot confirm one another. Report the two
    # kinds separately so the dossier never overstates how many independent
    # accounts back the picture.
    independent_links = [row for row in corroboration if row["independent_corroboration"]]
    shared_source_links = [row for row in corroboration if not row["independent_corroboration"]]
    open_questions = sorted({note for link in links for note in (link.counter_evidence or [])})

    # Admiralty (NATO) grading — source reliability and information credibility,
    # graded independently for every report so the dossier carries its own
    # statement of how much each input can be trusted.
    source_ratings = rate_dossier(submissions, list(links))
    rating_by_submission = {row["submission_id"]: row for row in source_ratings}
    for row in timeline:
        rating = rating_by_submission.get(row["submission_id"])
        if rating:
            row["admiralty"] = rating["code"]
            row["source_grade"] = rating["source_grade"]
            row["information_grade"] = rating["information_grade"]

    # Geocoded points for the dossier map. Each recognised incident location
    # becomes a plotted point; unrecognised locations are simply omitted so the
    # map never invents a position it cannot support.
    map_points: list[dict] = []
    for submission in submissions:
        point = geocode(submission.incident_location)
        if point is None:
            continue
        map_points.append(
            {
                "submission_id": str(submission.id),
                "reference_code": submission.reference_code,
                "title": submission.title,
                "category": submission.category,
                "category_label": CATEGORY_LABELS.get(submission.category or "", submission.category),
                "incident_at": submission.incident_at.isoformat() if submission.incident_at else None,
                "location": submission.incident_location,
                "place": point["name"],
                "latitude": point["latitude"],
                "longitude": point["longitude"],
            }
        )
    map_centre = None
    if map_points:
        map_centre = {
            "latitude": round(sum(p["latitude"] for p in map_points) / len(map_points), 4),
            "longitude": round(sum(p["longitude"] for p in map_points) / len(map_points), 4),
        }

    return {
        "schema": CONTENT_SCHEMA,
        "counts": {
            "submissions": len(submissions),
            "evidence": len(evidence),
            "entities": len(counts),
        },
        "categories": [
            {"category": key, "label": CATEGORY_LABELS.get(key, key), "count": value}
            for key, value in categories.most_common()
        ],
        "locations": locations,
        "timeline": timeline,
        "entities": top_entities,
        "evidence_index": evidence_index,
        "corroboration": corroboration,
        "corroboration_count": len(independent_links),
        "shared_source_count": len(shared_source_links),
        "shared_source_links": shared_source_links,
        "open_questions": open_questions,
        "source_ratings": source_ratings,
        "map_points": map_points,
        "map_centre": map_centre,
    }


def _summary(submissions: list[Submission], content: dict) -> str:
    category = content["categories"][0]["label"] if content["categories"] else "Unclassified"
    places = ", ".join(content["locations"][:3]) or "location not stated"
    if len(submissions) == 1:
        return (
            f"Standalone report, '{category}', around {places}. "
            f"{len(content['evidence_index'])} evidence item(s) attached; "
            "no independent corroborating link yet — awaiting analyst review."
        )
    corroborating = content.get("corroboration_count", len(content["corroboration"]))
    shared = content.get("shared_source_count", 0)
    links_note = f"{corroborating} independent corroborating link(s)"
    if shared:
        links_note += f" and {shared} shared-source dependency link(s)"
    return (
        f"{len(submissions)} correlated reports, predominantly '{category}', around {places}. "
        f"{len(content['evidence_index'])} evidence item(s) attached; "
        f"{links_note} recorded."
    )


def _build_relationships(db: Session, dossier_id: uuid.UUID, submission_ids: list[uuid.UUID]) -> None:
    """Record which entities travel together across the dossier's reports."""
    _, entities, per_submission = _entity_counts(db, submission_ids)
    pair_support: Counter = Counter()
    for entity_ids in per_submission.values():
        ordered = sorted(entity_ids)
        for i, first in enumerate(ordered):
            for second in ordered[i + 1:]:
                pair_support[(first, second)] += 1

    existing = {
        (row.subject_id, row.object_id)
        for row in db.scalars(select(EntityRelationship).where(EntityRelationship.dossier_id == dossier_id))
    }
    for (first, second), support in pair_support.most_common(20):
        if support < 2 or (first, second) in existing:
            continue
        db.add(
            EntityRelationship(
                id=uuid.uuid4(),
                subject_id=first,
                predicate="co_occurs_with",
                object_id=second,
                basis=f"Co-mentioned across {support} correlated reports.",
                evidence_refs=[],
                confidence=min(0.9, 0.4 + 0.1 * support),
                method="cooccurrence-v1",
                review_state="proposed",
                dossier_id=dossier_id,
            )
        )
    db.flush()


def _title_for(submissions: list[Submission]) -> str:
    """A readable auto-title: category and place (or first report title) for the dossier."""
    if len(submissions) == 1:
        submission = submissions[0]
        label = CATEGORY_LABELS.get(submission.category or "", submission.category or "Unclassified")
        place = submission.incident_location or submission.title or submission.reference_code or "report"
        return f"{label} — {place}"[:256]
    categories = Counter(s.category or "other" for s in submissions)
    label = CATEGORY_LABELS.get(categories.most_common(1)[0][0], categories.most_common(1)[0][0])
    locations = sorted({s.incident_location for s in submissions if s.incident_location})
    if locations:
        return f"{label} — {locations[0]}"[:256]
    return f"{label} — {len(submissions)} reports"[:256]


def _absorb_dossier(db: Session, old_id: uuid.UUID, target_id: uuid.UUID) -> None:
    """Retire an emptied dossier, carrying analyst work over to the surviving dossier."""
    old = db.get(Dossier, old_id)
    target = db.get(Dossier, target_id)
    if old is None or target is None:
        return

    db.execute(
        update(AnalystNote).where(AnalystNote.dossier_id == old_id).values(dossier_id=target_id)
    )
    db.execute(
        update(AnalysisResult).where(AnalysisResult.dossier_id == old_id).values(dossier_id=target_id)
    )
    db.execute(
        update(EvidenceChunk).where(EvidenceChunk.dossier_id == old_id).values(dossier_id=target_id)
    )
    # Move relationship rows, dropping duplicates that already exist on the target.
    target_keys = {
        (row.subject_id, row.predicate, row.object_id)
        for row in db.scalars(select(EntityRelationship).where(EntityRelationship.dossier_id == target_id))
    }
    for row in db.scalars(select(EntityRelationship).where(EntityRelationship.dossier_id == old_id)).all():
        key = (row.subject_id, row.predicate, row.object_id)
        if key in target_keys:
            db.delete(row)
        else:
            row.dossier_id = target_id
            target_keys.add(key)

    db.execute(delete(DossierVersion).where(DossierVersion.dossier_id == old_id))
    db.delete(old)
    db.flush()


def rebuild_dossiers(db: Session, *, submission_ids: list[uuid.UUID] | None = None) -> list[Dossier]:
    """Recompute dossiers. When ``submission_ids`` is given, only affected groups are touched.

    Every processed report ends up in exactly one dossier: reports joined by a strong
    (or analyst-accepted) link share a dossier; any report without such a link gets a
    standalone dossier of its own. When an existing dossier is still the best home for
    a group, its members are absorbed into it rather than a duplicate being created;
    an emptied dossier is retired after its analyst notes and analysis results move to
    the surviving dossier.
    """
    touched: list[Dossier] = []
    touched_ids: set[uuid.UUID] = set()
    focus = set(submission_ids) if submission_ids else None

    linked_groups = _groups(db)
    if focus is not None:
        linked_groups = [group for group in linked_groups if focus & set(group)]
    linked_members = {sid for group in linked_groups for sid in group}

    if focus is None:
        candidates = db.scalars(select(Submission.id).where(Submission.status == "processed")).all()
        standalone_ids = [sid for sid in candidates if sid not in linked_members]
    else:
        standalone_ids = [
            sid
            for sid in focus
            if sid not in linked_members
            and db.scalar(select(Submission.status).where(Submission.id == sid)) == "processed"
        ]

    work: list[list[Submission]] = []
    for group in sorted(linked_groups, key=lambda g: (g[0], len(g))):
        members = db.scalars(select(Submission).where(Submission.id.in_(group))).all()
        if len(members) >= 2:
            work.append(list(members))
    for sid in sorted(standalone_ids):
        submission = db.get(Submission, sid)
        if submission is not None:
            work.append([submission])

    claimed: set[uuid.UUID] = set()
    merge_sources: dict[uuid.UUID, uuid.UUID] = {}

    for submissions in work:
        dossier = _resolve_dossier(db, submissions, claimed=claimed)
        claimed.add(dossier.id)
        content = _unified_content(db, submissions)
        signature = ",".join(sorted(str(s.id) for s in submissions))
        content["signature"] = signature

        latest = db.scalar(
            select(DossierVersion)
            .where(DossierVersion.dossier_id == dossier.id)
            .order_by(DossierVersion.version.desc())
            .limit(1)
        )
        membership_changed = any(s.dossier_id != dossier.id for s in submissions)
        unchanged = (
            latest is not None
            and not membership_changed
            and (latest.content or {}).get("signature") == signature
            and (latest.content or {}).get("schema") == CONTENT_SCHEMA
        )

        for submission in submissions:
            if submission.dossier_id and submission.dossier_id != dossier.id:
                merge_sources.setdefault(submission.dossier_id, dossier.id)
            submission.dossier_id = dossier.id
        db.execute(
            update(EvidenceChunk)
            .where(
                EvidenceChunk.submission_id.in_([s.id for s in submissions]),
                or_(EvidenceChunk.dossier_id.is_(None), EvidenceChunk.dossier_id != dossier.id),
            )
            .values(dossier_id=dossier.id)
        )

        if unchanged:
            if dossier.id not in touched_ids:
                touched.append(dossier)
                touched_ids.add(dossier.id)
            continue

        version_number = (latest.version + 1) if latest is not None else 1
        summary = _summary(submissions, content)
        db.add(
            DossierVersion(
                id=uuid.uuid4(),
                dossier_id=dossier.id,
                version=version_number,
                summary=summary,
                content=content,
                model_version="correlation-v1",
                prompt_version=None,
                generated_by=None,
            )
        )
        dossier.version = version_number
        dossier.updated_at = datetime.now(timezone.utc)
        if dossier.title.startswith("Correlated cluster"):
            dossier.title = _title_for(submissions)
        _build_relationships(db, dossier.id, [s.id for s in submissions])
        if dossier.id not in touched_ids:
            touched.append(dossier)
            touched_ids.add(dossier.id)

    db.flush()

    # Retire any old dossier that was left without members by a merge.
    for old_id, target_id in merge_sources.items():
        if old_id == target_id:
            continue
        remaining = db.scalar(
            select(func.count()).select_from(Submission).where(Submission.dossier_id == old_id)
        ) or 0
        if remaining == 0:
            _absorb_dossier(db, old_id, target_id)

    db.flush()
    return touched


def _resolve_dossier(
    db: Session, submissions: list[Submission], *, claimed: set[uuid.UUID] | None = None
) -> Dossier:
    """Pick the dossier a group belongs to, or create one.

    Existing dossiers already claimed by another group in this pass are skipped, so a
    rejected/removed link can split a report out into its own fresh dossier.
    """
    claimed = claimed or set()
    existing = [
        s.dossier_id for s in submissions if s.dossier_id and s.dossier_id not in claimed
    ]
    if existing:
        counts = Counter(existing)
        candidates = db.scalars(select(Dossier).where(Dossier.id.in_(list(counts)))).all()
        if candidates:
            candidates.sort(
                key=lambda d: (
                    -counts[d.id],
                    d.created_at or datetime.min.replace(tzinfo=timezone.utc),
                    str(d.id),
                )
            )
            return candidates[0]

    dossier = Dossier(
        id=uuid.uuid4(),
        title=_title_for(submissions),
        scope=(
            "Standalone report awaiting correlation or analyst review."
            if len(submissions) == 1
            else "Auto-formed by the correlation engine; pending analyst review."
        ),
        status="open",
        classification="unclassified",
    )
    db.add(dossier)
    db.flush()
    return dossier
