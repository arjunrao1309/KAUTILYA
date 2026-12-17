"""Request and response shapes for the analyst workstation API."""
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


# ---- authentication --------------------------------------------------------
class AnalystLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    # Present only on the second step, when multi-factor is enabled for the account.
    code: str | None = Field(default=None, max_length=10)


class AnalystOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    display_name: str
    role: str
    jurisdiction: str | None
    clearance: int


# ---- multi-factor, password and session management (§22) -------------------
class MfaSetupOut(BaseModel):
    secret: str
    otpauth_uri: str
    enabled: bool
    detail: str


class MfaStatusOut(BaseModel):
    enabled: bool
    enrolled: bool


class MfaConfirmRequest(BaseModel):
    code: str = Field(min_length=6, max_length=10)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class AnalystResetRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class AnalystSessionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked: bool = False
    current: bool = False
    ip: str | None = None
    user_agent: str | None = None


class AnalystSessionListOut(BaseModel):
    items: list[AnalystSessionOut]


# ---- overview --------------------------------------------------------------
class OverviewCounts(BaseModel):
    submissions: int
    processed: int
    dossiers: int
    evidence: int
    open_links: int
    flood_alerts: int
    osint_items: int


class OverviewOut(BaseModel):
    counts: OverviewCounts
    recent_dossiers: list[dict]
    recent_submissions: list[dict]
    llm_provider: str
    llm_enabled: bool
    llm_model: str | None = None
    embedding: dict | None = None
    vector_store: dict | None = None
    capabilities: dict | None = None
    providers: list[dict] | None = None


# ---- dossiers --------------------------------------------------------------
class DossierSummaryOut(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    classification: str
    version: int
    created_at: datetime
    updated_at: datetime
    submission_count: int
    evidence_count: int
    primary_category: str | None
    primary_category_label: str | None
    locations: list[str]
    max_link_score: float


class DossierListOut(BaseModel):
    items: list[DossierSummaryOut]
    total: int


class DossierDetailOut(DossierSummaryOut):
    scope: str | None
    summary: str | None
    content: dict
    submissions: list[dict]
    evidence: list[dict]
    flood_alerts: list[dict]


class LinkDecisionRequest(BaseModel):
    decision: str = Field(description="'accepted' or 'rejected'.")
    rationale: str = Field(min_length=3, max_length=2000)


class LinkDecisionOut(BaseModel):
    link_id: uuid.UUID
    status: str
    decided_by: uuid.UUID | None


class DebriefRequest(BaseModel):
    focus: str | None = Field(default=None, max_length=400)


class AiTrace(BaseModel):
    """Provenance for one AI output: which provider, which model, which prompt,
    how slow, how many tokens — and whether this was a deterministic fallback
    rather than a model call."""

    provider: str
    model_id: str
    prompt_version: str
    latency_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    is_fallback: bool = False
    fallback_reason: str | None = None


class DebriefOut(BaseModel):
    dossier_id: uuid.UUID
    narrative: str
    model: str
    generated_by: str  # 'llm' | 'offline'
    generated_at: datetime
    citations: list[dict]
    trace: AiTrace | None = None
    retrieved: int = 0
    citation_tokens: list[str] = Field(default_factory=list)
    citation_validation: dict | None = None


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[ChatMessage] = Field(default_factory=list)


class ChatSource(BaseModel):
    kind: str
    ref: str
    title: str
    snippet: str
    citation: str | None = None
    timestamp_start: float | None = None
    page_number: int | None = None
    score: float | None = None
    is_synthetic: bool = False
    model_consistent: bool = True


class ChatOut(BaseModel):
    reply: str
    sources: list[ChatSource]
    model: str
    generated_by: str
    trace: AiTrace | None = None
    citation_tokens: list[str] = Field(default_factory=list)
    citation_validation: dict | None = None


# ---- evidence laboratory (Phase 3) -----------------------------------------
class ObservationOut(BaseModel):
    """One structured, timestamped/paged reading extracted from a media item."""

    id: str
    observation_code: str | None = None
    evidence_id: str
    submission_id: str
    reference_code: str | None = None
    modality: str
    observation_type: str
    media_type: str
    timestamp_start: float | None = None
    timestamp_end: float | None = None
    page_number: int | None = None
    observation_text: str
    extraction_method: str
    extraction_engine: str
    epistemic_class: str = "detection"
    processing_version: str = "kautilya-multimodal-v1"
    confidence: float | None = None
    review_status: str
    is_synthetic: bool = False
    source_sha256: str | None = None
    derivative_keys: list[str] = Field(default_factory=list)
    data: dict = Field(default_factory=dict)


class ObservationReviewRequest(BaseModel):
    """An analyst's verification decision on one machine observation."""

    status: str = Field(pattern="^(analyst_reviewed|analyst_corrected|rejected)$")
    note: str | None = Field(default=None, max_length=2000)
    corrected_text: str | None = Field(default=None, max_length=8000)


class ClaimOut(BaseModel):
    id: str
    submission_id: str
    reference_code: str | None = None
    text: str
    claim_type: str
    source_modality: str
    stated_certainty: str | None = None
    status: str


class ProcessingStepOut(BaseModel):
    """One stage of the processing pipeline for a stored original."""

    stage: str
    at: datetime | None = None
    engine: str | None = None
    detail: str | None = None


class LabEvidenceOut(BaseModel):
    id: str
    submission_id: str
    reference_code: str | None = None
    kind: str
    media_type: str
    original_filename: str | None = None
    size_bytes: int
    sha256_prefix: str
    full_sha256: str | None = None
    has_video: bool = False
    has_audio: bool = False
    has_pdf: bool = False
    frame_keys: list[str] = Field(default_factory=list)
    thumbnail_key: str | None = None
    ingested_at: datetime | None = None
    observation_count: int = 0
    processing_history: list[ProcessingStepOut] = Field(default_factory=list)


class SourceDependencyOut(BaseModel):
    """Two or more reports trace back to the same underlying file or URL."""

    kind: str  # 'file' | 'url'
    value: str
    submission_ids: list[str]
    references: list[str]


# ---- claim-level reconciliation (Phase 3 §13) and contradictions (§14) -----
class ReconciliationGroupOut(BaseModel):
    """A set of claims that state the same thing or support one another."""

    claims: list[str]
    references: list[str]
    cross_report: bool
    summary: str
    reason: str | None = None


class ReconciliationPairOut(BaseModel):
    """One conflicting claim pair (originals preserved)."""

    left: dict
    right: dict
    reason: str
    similarity: float
    term_overlap: float
    shared_subject_terms: int = 0
    source_dependency: bool = False


class DependencyPairOut(BaseModel):
    claims: list[str]
    references: list[str | None]
    reason: str


class ReconciliationOut(BaseModel):
    """Claim-by-claim reconciliation of a dossier (a proposal, never a verdict)."""

    method: str
    limitations: str
    claims: list[dict]
    agreements: list[ReconciliationGroupOut]
    repeats: list[ReconciliationGroupOut]
    conflicts: list[ReconciliationPairOut]
    dependency_pairs: list[DependencyPairOut]


class ContradictionOut(BaseModel):
    """A preserved, human-reviewable inconsistency or information gap."""

    id: str
    kind: str  # 'genuine_contradiction' | 'missing_information'
    is_genuine: bool
    status: str
    review_status: str
    reason: str | None = None
    similarity: float | None = None
    term_overlap: float | None = None
    source_dependency: bool = False
    left: dict
    right: dict
    supporting_evidence: list[dict]
    contrary_evidence: list[dict]
    alternative_explanations: list[str]
    unresolved_question: str


class LaboratoryOut(BaseModel):
    dossier_id: str
    observations: list[ObservationOut]
    claims: list[ClaimOut]
    evidence: list[LabEvidenceOut]
    source_dependencies: list[SourceDependencyOut]
    contradictions: list[str]
    reconciliation: ReconciliationOut | None = None
    structured_contradictions: list[ContradictionOut] = Field(default_factory=list)
    contradiction_summary: dict = Field(default_factory=dict)
    counts: dict


# ---- evidence --------------------------------------------------------------
class OsintRequest(BaseModel):
    query: str = Field(min_length=2, max_length=200)
    limit: int | None = Field(default=None, ge=1, le=25)


class OsintOut(BaseModel):
    enabled: bool
    run_id: str
    query: str
    count: int
    items: list[dict]
    submission_id: str | None
    notice: str | None = None


class FloodAlertOut(BaseModel):
    """An algorithmic anomaly alert. Frequency is never treated as malice, and an
    alert never suppresses a report or changes a dossier on its own."""

    id: uuid.UUID
    created_at: datetime
    location: str | None
    count: int
    assessment: str
    submission_ids: list[str]
    algorithmic: bool = True
    rule_version: str | None = None
    confidence: float | None = None
    limitations: str | None = None
    review_status: str = "pending_human_review"
    suppresses_reporting: bool = False


# ---- relationship explorer (Phase 4 §17) -----------------------------------
class GraphNodeOut(BaseModel):
    id: str
    kind: str  # dossier | report | evidence | claim | entity
    label: str
    subtitle: str | None = None
    status: str | None = None
    meta: dict = Field(default_factory=dict)


class GraphEdgeOut(BaseModel):
    id: str
    source: str
    target: str
    kind: str  # membership | correlation | source_dependency | contradiction | evidence | claim | entity
    label: str
    status: str | None = None
    # A machine-proposed relationship is a proposal; a human-confirmed one was
    # decided by an analyst. The two are never conflated.
    machine_proposed: bool = False
    human_confirmed: bool = False
    explanation: str | None = None
    meta: dict = Field(default_factory=dict)


class DossierGraphOut(BaseModel):
    dossier_id: str
    nodes: list[GraphNodeOut]
    edges: list[GraphEdgeOut]
    counts: dict = Field(default_factory=dict)
    notices: list[str] = Field(default_factory=list)


# ---- dossier workspace and timeline (Phase 4 §18) --------------------------
class TimelineEntryOut(BaseModel):
    """One report placed on the dossier timeline.

    The four clocks are kept strictly separate: when the incident was reported to
    have happened, when the source was published, when the report was submitted
    and when the pipeline finished processing it.
    """

    submission_id: str
    reference_code: str | None = None
    title: str | None = None
    category: str | None = None
    category_label: str | None = None
    location: str | None = None
    status: str
    event_reported_at: datetime | None = None
    source_published_at: datetime | None = None
    submitted_at: datetime | None = None
    processed_at: datetime | None = None


class NoteCreate(BaseModel):
    body: str = Field(min_length=1, max_length=8000)


class NoteOut(BaseModel):
    id: str
    author_id: str | None = None
    author_name: str | None = None
    body: str
    created_at: datetime


class DecisionOut(BaseModel):
    id: str
    actor_id: str | None = None
    actor_name: str | None = None
    action: str
    target_type: str
    target_id: str
    rationale: str
    prior_state: dict | None = None
    new_state: dict | None = None
    created_at: datetime


class ActivityOut(BaseModel):
    seq: int
    occurred_at: datetime
    actor_service: str | None = None
    action: str
    target_type: str | None = None
    target_id: str | None = None
    details: dict = Field(default_factory=dict)


class ProvenanceLinkOut(BaseModel):
    kind: str  # report | evidence
    id: str
    label: str
    reference_code: str | None = None


class WorkspaceOut(BaseModel):
    dossier_id: str
    timeline: list[TimelineEntryOut]
    notes: list[NoteOut]
    decisions: list[DecisionOut]
    activity: list[ActivityOut]
    provenance: list[ProvenanceLinkOut]
    counts: dict = Field(default_factory=dict)
