"""KAUTILYA data model (report Annex B).

Every table has a UUID primary key (except the audit log, which is ordered by a
sequence number so it can form a hash chain). Workflow states are protected by
CHECK constraints; agency-defined vocabularies (roles, classification) are not.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base

# ---- workflow vocabularies -------------------------------------------------
CHANNELS = ("portal", "api", "open_source", "stream", "replay")
SUBMISSION_STATUS = ("received", "validated", "quarantined", "processing", "processed", "failed")
DOSSIER_STATUS = ("open", "under_review", "approved", "closed")
REVIEW_STATE = ("proposed", "machine_matched", "analyst_confirmed", "rejected")
LINK_STATUS = ("candidate", "accepted", "rejected")
GALLERY_KIND = ("gallery", "persons_of_interest")
GALLERY_STATUS = ("active", "retired")
ENTRY_STATUS = ("machine_generated", "analyst_ratified", "retired", "rejected")
MATCH_STATUS = ("candidate", "machine_matched", "analyst_confirmed", "rejected", "deferred")
SEARCH_TRIGGER = ("automatic", "analyst")
RUN_STATUS = ("running", "completed", "failed")

EMPTY_OBJECT = text("'{}'::jsonb")
EMPTY_ARRAY = text("'[]'::jsonb")


def one_of(column: str, values: tuple) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def fk(target: str):
    """Foreign key column; indexed because PostgreSQL does not index them itself."""
    return mapped_column(ForeignKey(target), index=True)


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())


class CreatedMixin:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


# ---- people and cases ------------------------------------------------------
class User(IdMixin, CreatedMixin, Base):
    __tablename__ = "users"

    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))
    clearance: Mapped[int] = mapped_column(Integer, server_default="0")
    jurisdiction: Mapped[str | None] = mapped_column(String(64))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))


class Dossier(IdMixin, CreatedMixin, Base):
    """A dossier is the case: reports, evidence, galleries and analysis hang off it."""

    __tablename__ = "dossiers"
    __table_args__ = (CheckConstraint(one_of("status", DOSSIER_STATUS), name="status_valid"),)

    title: Mapped[str] = mapped_column(String(256))
    scope: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), server_default="open")
    classification: Mapped[str] = mapped_column(String(32), server_default="unclassified")
    owner_id: Mapped[uuid.UUID | None] = fk("users.id")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class DossierVersion(IdMixin, CreatedMixin, Base):
    __tablename__ = "dossier_versions"
    __table_args__ = (UniqueConstraint("dossier_id", "version"),)

    dossier_id: Mapped[uuid.UUID] = fk("dossiers.id")
    version: Mapped[int] = mapped_column(Integer)
    summary: Mapped[str | None] = mapped_column(Text)
    content: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    model_version: Mapped[str | None] = mapped_column(String(64))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    generated_by: Mapped[uuid.UUID | None] = fk("users.id")


# ---- collection, intake and evidence ---------------------------------------
class CollectorRun(IdMixin, Base):
    __tablename__ = "collector_runs"
    __table_args__ = (CheckConstraint(one_of("status", RUN_STATUS), name="status_valid"),)

    collector: Mapped[str] = mapped_column(String(96))
    schedule: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    items_fetched: Mapped[int] = mapped_column(Integer, server_default="0")
    duplicates: Mapped[int] = mapped_column(Integer, server_default="0")
    failures: Mapped[int] = mapped_column(Integer, server_default="0")
    source_terms_ref: Mapped[str | None] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(32), server_default="running")


class Submission(IdMixin, CreatedMixin, Base):
    __tablename__ = "submissions"
    __table_args__ = (
        CheckConstraint(one_of("channel", CHANNELS), name="channel_valid"),
        CheckConstraint(one_of("status", SUBMISSION_STATUS), name="status_valid"),
    )

    channel: Mapped[str] = mapped_column(String(32))
    submitter_ref: Mapped[str | None] = mapped_column(String(128))
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    status: Mapped[str] = mapped_column(String(32), server_default="received", index=True)
    jurisdiction: Mapped[str | None] = mapped_column(String(64))
    classification: Mapped[str] = mapped_column(String(32), server_default="unclassified")
    language: Mapped[str | None] = mapped_column(String(16))
    text_body: Mapped[str | None] = mapped_column(Text)
    integrity: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    dossier_id: Mapped[uuid.UUID | None] = fk("dossiers.id")
    collector_run_id: Mapped[uuid.UUID | None] = fk("collector_runs.id")


class EvidenceItem(IdMixin, CreatedMixin, Base):
    __tablename__ = "evidence_items"
    __table_args__ = (CheckConstraint("length(sha256) = 64", name="sha256_length"),)

    submission_id: Mapped[uuid.UUID] = fk("submissions.id")
    storage_key: Mapped[str] = mapped_column(String(512))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    media_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    source_metadata: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    retention_class: Mapped[str] = mapped_column(String(32), server_default="standard")


class DerivedArtefact(IdMixin, CreatedMixin, Base):
    __tablename__ = "derived_artefacts"
    __table_args__ = (
        CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"),
    )

    evidence_id: Mapped[uuid.UUID] = fk("evidence_items.id")
    artefact_type: Mapped[str] = mapped_column(String(48))
    source_offset: Mapped[dict | None]
    content: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    tool_name: Mapped[str] = mapped_column(String(64))
    tool_version: Mapped[str | None] = mapped_column(String(64))
    model_version: Mapped[str | None] = mapped_column(String(64))
    confidence: Mapped[float | None] = mapped_column(Float)


# ---- claims, entities and relationships ------------------------------------
class Claim(IdMixin, CreatedMixin, Base):
    __tablename__ = "claims"

    submission_id: Mapped[uuid.UUID] = fk("submissions.id")
    artefact_id: Mapped[uuid.UUID | None] = fk("derived_artefacts.id")
    text: Mapped[str] = mapped_column(Text)
    claim_type: Mapped[str] = mapped_column(String(48))
    source_span: Mapped[dict | None]
    source_modality: Mapped[str] = mapped_column(String(32))
    stated_certainty: Mapped[str | None] = mapped_column(String(32))
    extraction_version: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), server_default="extracted")


class Entity(IdMixin, CreatedMixin, Base):
    """People, places, organisations, objects, vehicles and events."""

    __tablename__ = "entities"

    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    canonical_label: Mapped[str] = mapped_column(String(256), index=True)
    aliases: Mapped[list] = mapped_column(server_default=EMPTY_ARRAY)
    attributes: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    normalisation_status: Mapped[str] = mapped_column(String(32), server_default="raw")
    review_status: Mapped[str] = mapped_column(String(32), server_default="unreviewed")


class ClaimEntity(Base):
    """Which entities a claim mentions."""

    __tablename__ = "claim_entities"

    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id"), primary_key=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id"), primary_key=True, index=True)
    role: Mapped[str | None] = mapped_column(String(32))


class EntityRelationship(IdMixin, CreatedMixin, Base):
    __tablename__ = "relationships"
    __table_args__ = (CheckConstraint(one_of("review_state", REVIEW_STATE), name="review_state_valid"),)

    subject_id: Mapped[uuid.UUID] = fk("entities.id")
    predicate: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[uuid.UUID] = fk("entities.id")
    basis: Mapped[str | None] = mapped_column(Text)
    evidence_refs: Mapped[list] = mapped_column(server_default=EMPTY_ARRAY)
    confidence: Mapped[float | None] = mapped_column(Float)
    method: Mapped[str] = mapped_column(String(64))
    review_state: Mapped[str] = mapped_column(String(32), server_default="proposed")
    dossier_id: Mapped[uuid.UUID | None] = fk("dossiers.id")


class SubmissionLink(IdMixin, CreatedMixin, Base):
    """Candidate cross-report link. The pair is stored in canonical order (a < b)."""

    __tablename__ = "submission_links"
    __table_args__ = (
        CheckConstraint("submission_a_id < submission_b_id", name="ordered_pair"),
        CheckConstraint(one_of("status", LINK_STATUS), name="status_valid"),
        UniqueConstraint("submission_a_id", "submission_b_id"),
    )

    submission_a_id: Mapped[uuid.UUID] = fk("submissions.id")
    submission_b_id: Mapped[uuid.UUID] = fk("submissions.id")
    score: Mapped[float] = mapped_column(Float)
    signals: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    counter_evidence: Mapped[list] = mapped_column(server_default=EMPTY_ARRAY)
    status: Mapped[str] = mapped_column(String(32), server_default="candidate")
    decided_by: Mapped[uuid.UUID | None] = fk("users.id")


# ---- face intelligence -----------------------------------------------------
class FaceRecord(IdMixin, CreatedMixin, Base):
    __tablename__ = "face_records"

    evidence_id: Mapped[uuid.UUID] = fk("evidence_items.id")
    media_offset_ms: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    quality: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    template_ref: Mapped[str | None] = mapped_column(String(128))
    model_name: Mapped[str] = mapped_column(String(64))
    model_version: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[uuid.UUID | None] = fk("entities.id")


class Gallery(IdMixin, CreatedMixin, Base):
    """Case-scoped gallery or persons-of-interest list. A purpose is mandatory."""

    __tablename__ = "galleries"
    __table_args__ = (
        CheckConstraint(one_of("kind", GALLERY_KIND), name="kind_valid"),
        CheckConstraint(one_of("status", GALLERY_STATUS), name="status_valid"),
    )

    dossier_id: Mapped[uuid.UUID] = fk("dossiers.id")
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(32), server_default="gallery")
    purpose: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), server_default="active")
    created_by: Mapped[uuid.UUID | None] = fk("users.id")


class GalleryEntry(IdMixin, CreatedMixin, Base):
    __tablename__ = "gallery_entries"
    __table_args__ = (CheckConstraint(one_of("status", ENTRY_STATUS), name="status_valid"),)

    gallery_id: Mapped[uuid.UUID] = fk("galleries.id")
    label: Mapped[str] = mapped_column(String(256))
    face_record_id: Mapped[uuid.UUID | None] = fk("face_records.id")
    entity_id: Mapped[uuid.UUID | None] = fk("entities.id")
    source: Mapped[str | None] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), server_default="machine_generated")
    created_by: Mapped[uuid.UUID | None] = fk("users.id")  # NULL = created by a rule
    review_date: Mapped[date | None] = mapped_column(Date)
    expires_at: Mapped[datetime | None]


class FaceSearch(IdMixin, CreatedMixin, Base):
    __tablename__ = "face_searches"
    __table_args__ = (CheckConstraint(one_of("trigger", SEARCH_TRIGGER), name="trigger_valid"),)

    dossier_id: Mapped[uuid.UUID] = fk("dossiers.id")
    gallery_id: Mapped[uuid.UUID] = fk("galleries.id")
    query_face_id: Mapped[uuid.UUID] = fk("face_records.id")
    actor_id: Mapped[uuid.UUID | None] = fk("users.id")  # NULL = automatic search
    purpose: Mapped[str] = mapped_column(Text)
    trigger: Mapped[str] = mapped_column(String(16), server_default="automatic")


class FaceMatch(IdMixin, CreatedMixin, Base):
    __tablename__ = "face_matches"
    __table_args__ = (
        CheckConstraint(one_of("status", MATCH_STATUS), name="status_valid"),
        UniqueConstraint("search_id", "entry_id"),
    )

    search_id: Mapped[uuid.UUID] = fk("face_searches.id")
    entry_id: Mapped[uuid.UUID] = fk("gallery_entries.id")
    score: Mapped[float] = mapped_column(Float)
    rank: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), server_default="candidate")
    decided_by: Mapped[uuid.UUID | None] = fk("users.id")
    decided_at: Mapped[datetime | None]
    rationale: Mapped[str | None] = mapped_column(Text)


# ---- analysis, decisions and audit -----------------------------------------
class AnalysisResult(IdMixin, CreatedMixin, Base):
    __tablename__ = "analysis_results"

    analysis_type: Mapped[str] = mapped_column(String(48), index=True)
    dossier_id: Mapped[uuid.UUID | None] = fk("dossiers.id")
    inputs: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    assumptions: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    outputs: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    rule_version: Mapped[str | None] = mapped_column(String(64))
    model_version: Mapped[str | None] = mapped_column(String(64))
    confidence: Mapped[float | None] = mapped_column(Float)
    limitations: Mapped[str | None] = mapped_column(Text)


class AnalystDecision(IdMixin, CreatedMixin, Base):
    __tablename__ = "analyst_decisions"

    actor_id: Mapped[uuid.UUID] = fk("users.id")
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str] = mapped_column(String(48))
    target_id: Mapped[uuid.UUID]
    rationale: Mapped[str] = mapped_column(Text)
    prior_state: Mapped[dict | None]
    new_state: Mapped[dict | None]


class AuditEvent(Base):
    """Append-only, hash-chained audit log (the database blocks UPDATE, DELETE, TRUNCATE)."""

    __tablename__ = "audit_events"

    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now())
    actor_id: Mapped[uuid.UUID | None] = fk("users.id")
    actor_service: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(96), index=True)
    target_type: Mapped[str | None] = mapped_column(String(48))
    target_id: Mapped[str | None] = mapped_column(String(64))
    purpose: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    correlation_id: Mapped[uuid.UUID | None]
    prev_hash: Mapped[str] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64), unique=True)
