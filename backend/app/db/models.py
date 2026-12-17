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
LINK_STATUS = ("candidate", "machine_matched", "accepted", "rejected")
RUN_STATUS = ("running", "completed", "failed")
EVIDENCE_KINDS = ("text", "image", "audio", "video", "document", "other")
CITIZEN_STATUS = ("pending_verification", "active", "suspended")
CHECK_TYPES = ("identity", "background")
CHECK_STATUS = ("pending", "passed", "failed", "review")

# ---- multimodal observation vocabularies (Phase 1) -------------------------
OBSERVATION_MODALITIES = ("visual", "audio", "text", "document", "container")
OBSERVATION_TYPES = (
    "container_metadata",
    "frame_caption",
    "scene_change",
    "transcript_segment",
    "ocr_line",
    "image_caption",
    "exif_metadata",
    "document_text",
    "document_page",
    "audio_metadata",
)
OBSERVATION_STATUS = ("machine_generated", "analyst_reviewed", "analyst_corrected", "rejected")

# ---- retrieval chunk vocabulary (Phase 2) ----------------------------------
CHUNK_KINDS = ("report", "claim", "observation", "evidence")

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
    # Officer login. NULL for service accounts that never sign in interactively.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    # ---- authentication hardening (Phase 6 §22) ---------------------------
    failed_logins: Mapped[int] = mapped_column(Integer, server_default="0")
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    # Multi-factor sign-in. The secret is base32 (a TOTP seed); it is only ever
    # set through the audited enrolment flow and never returned except once.
    mfa_secret: Mapped[str | None] = mapped_column(String(64))
    mfa_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    # A hash of the most recently accepted TOTP step, so a code cannot be replayed.
    mfa_last_step: Mapped[int | None] = mapped_column(Integer)


class AnalystSession(IdMixin, CreatedMixin, Base):
    """A signed-in officer session. Only a hash of the cookie token is stored."""

    __tablename__ = "analyst_sessions"
    __table_args__ = (CheckConstraint("length(token_hash) = 64", name="token_hash_length"),)

    analyst_id: Mapped[uuid.UUID] = fk("users.id")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    revoked_at: Mapped[datetime | None]
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))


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
    # Portal intake (citizen reports); NULL for the other channels.
    citizen_id: Mapped[uuid.UUID | None] = fk("citizens.id")
    reference_code: Mapped[str | None] = mapped_column(String(24), unique=True)
    title: Mapped[str | None] = mapped_column(String(200))
    category: Mapped[str | None] = mapped_column(String(48))
    incident_at: Mapped[datetime | None]
    incident_location: Mapped[str | None] = mapped_column(String(300))
    # ---- data governance (Phase 6 §24) ------------------------------------
    # A legal hold freezes a submission: it is exempted from any retention-based
    # deletion until the hold is explicitly released by an administrator.
    legal_hold: Mapped[bool] = mapped_column(server_default=text("false"))
    retention_class: Mapped[str] = mapped_column(String(32), server_default="standard")
    retention_until: Mapped[datetime | None]


class EvidenceItem(IdMixin, CreatedMixin, Base):
    __tablename__ = "evidence_items"
    __table_args__ = (
        CheckConstraint("length(sha256) = 64", name="sha256_length"),
        CheckConstraint(one_of("kind", EVIDENCE_KINDS), name="kind_valid"),
        UniqueConstraint("submission_id", "sha256"),
    )

    submission_id: Mapped[uuid.UUID] = fk("submissions.id")
    storage_key: Mapped[str] = mapped_column(String(512))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    media_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    source_metadata: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)
    retention_class: Mapped[str] = mapped_column(String(32), server_default="standard")
    original_filename: Mapped[str | None] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16), server_default="other")
    caption: Mapped[str | None] = mapped_column(Text)
    # Original evidence is never deleted while a legal hold is in force (§24).
    legal_hold: Mapped[bool] = mapped_column(server_default=text("false"))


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


class SubmissionEmbedding(IdMixin, CreatedMixin, Base):
    """One dense vector per submission, used by the correlation engine.

    Stored as JSONB so the prototype needs no extension; the vector is small
    (a few hundred dimensions) and only ever read back whole.
    """

    __tablename__ = "submission_embeddings"

    submission_id: Mapped[uuid.UUID] = fk("submissions.id")
    model: Mapped[str] = mapped_column(String(64))
    dim: Mapped[int] = mapped_column(Integer)
    doc_text: Mapped[str] = mapped_column(Text)
    vector: Mapped[list] = mapped_column(server_default=EMPTY_ARRAY)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class MediaObservation(IdMixin, CreatedMixin, Base):
    """One structured observation derived from an evidence item.

    This is the unified schema every modality collapses into: a container probe,
    a keyframe caption, a transcript segment, an OCR line or a document page all
    become rows here. Each row points back at the original evidence item by
    ``evidence_id`` and repeats that item's SHA-256 in ``source_sha256``, so a
    derivative can always be traced to the exact immutable bytes it came from
    without those bytes ever being modified. ``is_synthetic`` marks an
    observation produced by the deterministic offline engine rather than a real
    extraction tool, so the distinction is never lost.
    """

    __tablename__ = "media_observations"
    __table_args__ = (
        CheckConstraint(one_of("review_status", OBSERVATION_STATUS), name="review_status_valid"),
        CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"),
    )

    evidence_id: Mapped[uuid.UUID] = fk("evidence_items.id")
    submission_id: Mapped[uuid.UUID] = fk("submissions.id")
    observation_code: Mapped[str] = mapped_column(String(32), index=True)
    modality: Mapped[str] = mapped_column(String(16))
    observation_type: Mapped[str] = mapped_column(String(32), index=True)
    media_type: Mapped[str] = mapped_column(String(128))
    # Seconds into the media (video/audio) — NULL for stills and documents.
    timestamp_start: Mapped[float | None] = mapped_column(Float)
    timestamp_end: Mapped[float | None] = mapped_column(Float)
    page_number: Mapped[int | None] = mapped_column(Integer)
    observation_text: Mapped[str] = mapped_column(Text)
    extraction_method: Mapped[str] = mapped_column(String(64))
    extraction_engine: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[float | None] = mapped_column(Float)
    review_status: Mapped[str] = mapped_column(String(32), server_default="machine_generated")
    is_synthetic: Mapped[bool] = mapped_column(server_default=text("false"))
    source_sha256: Mapped[str] = mapped_column(String(64))
    # Storage keys of derivative objects (thumbnails, extracted frames) in object storage.
    derivative_keys: Mapped[list] = mapped_column(server_default=EMPTY_ARRAY)
    data: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)


class EvidenceChunk(IdMixin, CreatedMixin, Base):
    """One retrievable passage of evidence, for hybrid (vector + keyword) RAG.

    A submission is split into chunks: the report body, each extracted claim and
    each timestamped observation. The chunk keeps its vector inline (JSONB, so no
    extension is needed) and a ``chroma_id`` mirrors it into ChromaDB when that
    service is reachable. ``reference_code`` plus ``timestamp_start`` /
    ``page_number`` give every chunk a precise citation token, so a retrieved
    passage can always be traced back to the second of a video or the page of a
    document.
    """

    __tablename__ = "evidence_chunks"
    __table_args__ = (CheckConstraint(one_of("chunk_kind", CHUNK_KINDS), name="chunk_kind_valid"),)

    submission_id: Mapped[uuid.UUID] = fk("submissions.id")
    evidence_id: Mapped[uuid.UUID | None] = fk("evidence_items.id")
    dossier_id: Mapped[uuid.UUID | None] = fk("dossiers.id")
    observation_id: Mapped[uuid.UUID | None] = fk("media_observations.id")
    reference_code: Mapped[str | None] = mapped_column(String(64), index=True)
    chunk_kind: Mapped[str] = mapped_column(String(24), index=True)
    source_ref: Mapped[str | None] = mapped_column(String(64))
    label: Mapped[str | None] = mapped_column(String(160))
    timestamp_start: Mapped[float | None] = mapped_column(Float)
    timestamp_end: Mapped[float | None] = mapped_column(Float)
    page_number: Mapped[int | None] = mapped_column(Integer)
    embedding_model: Mapped[str] = mapped_column(String(64))
    vector: Mapped[list] = mapped_column(server_default=EMPTY_ARRAY)
    is_synthetic: Mapped[bool] = mapped_column(server_default=text("false"))
    chroma_id: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)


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


# ---- authentication support (Phase 6 §22) ----------------------------------
class PasswordResetToken(IdMixin, CreatedMixin, Base):
    """A single-use password-reset / account-recovery token.

    Only the SHA-256 hash of the token is stored. ``subject_type`` is a small
    polymorphic discriminator ('citizen' | 'user') so the same table serves both
    portals. A token is retired the moment it is consumed or superseded.
    """

    __tablename__ = "password_reset_tokens"
    __table_args__ = (CheckConstraint("length(token_hash) = 64", name="token_hash_length"),)

    subject_type: Mapped[str] = mapped_column(String(16), index=True)
    subject_id: Mapped[uuid.UUID] = mapped_column(index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    requested_ip: Mapped[str | None] = mapped_column(String(64))


# NOTE (§25): the legacy face_records / galleries / gallery_entries /
# face_searches / face_matches tables and their models were removed. They were
# verified unused by every route, service and frontend screen, and the product
# must not perform facial identification, biometric matching or person
# identification. Migration 0009 drops the tables; no live data referenced them.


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


class AnalystNote(IdMixin, CreatedMixin, Base):
    """A free-text note an analyst attaches to a dossier.

    Notes are the analyst's own working record. They are never fed to the
    correlation engine and never change a dossier on their own — they are
    attributed, timestamped and kept distinct from machine output.
    """

    __tablename__ = "analyst_notes"

    dossier_id: Mapped[uuid.UUID] = fk("dossiers.id")
    author_id: Mapped[uuid.UUID | None] = fk("users.id")
    body: Mapped[str] = mapped_column(Text)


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


# ---- citizen portal: accounts and verification ------------------------------
class Citizen(IdMixin, CreatedMixin, Base):
    """A portal account holder. Full government ID numbers are never stored anywhere."""

    __tablename__ = "citizens"
    __table_args__ = (
        CheckConstraint(one_of("status", CITIZEN_STATUS), name="status_valid"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    email: Mapped[str] = mapped_column(String(254), unique=True)
    phone: Mapped[str | None] = mapped_column(String(20))
    full_name: Mapped[str] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), server_default="pending_verification", index=True)
    consent_version: Mapped[str | None] = mapped_column(String(32))
    consented_at: Mapped[datetime | None]
    failed_logins: Mapped[int] = mapped_column(Integer, server_default="0")
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    # ---- data governance (Phase 6 §24) ------------------------------------
    # A portal self-service deletion/anonymisation request. The account is never
    # erased while a legal hold or retention rule forbids it; the request is
    # recorded and actioned by an administrator with an audit trail.
    deletion_requested_at: Mapped[datetime | None]
    anonymized_at: Mapped[datetime | None]


class CitizenVerification(IdMixin, CreatedMixin, Base):
    """One identity or background check for a citizen, run by a provider (a mock in development)."""

    __tablename__ = "citizen_verifications"
    __table_args__ = (
        CheckConstraint(one_of("check_type", CHECK_TYPES), name="check_type_valid"),
        CheckConstraint(one_of("status", CHECK_STATUS), name="status_valid"),
        CheckConstraint("id_last4 IS NULL OR id_last4 ~ '^[0-9]{4}$'", name="id_last4_format"),
    )

    citizen_id: Mapped[uuid.UUID] = fk("citizens.id")
    check_type: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    id_last4: Mapped[str | None] = mapped_column(String(4))
    provider_ref: Mapped[str | None] = mapped_column(String(128))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    expires_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    details: Mapped[dict] = mapped_column(server_default=EMPTY_OBJECT)


class CitizenSession(IdMixin, CreatedMixin, Base):
    """A signed-in browser session. Only a hash of the cookie token is stored."""

    __tablename__ = "citizen_sessions"
    __table_args__ = (CheckConstraint("length(token_hash) = 64", name="token_hash_length"),)

    citizen_id: Mapped[uuid.UUID] = fk("citizens.id")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    revoked_at: Mapped[datetime | None]
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
