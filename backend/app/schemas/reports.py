"""Request and response shapes for citizen reports."""
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class EvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    media_type: str
    original_filename: str | None
    size_bytes: int
    sha256_prefix: str
    caption: str | None


class ReportSummaryOut(BaseModel):
    id: uuid.UUID
    reference_code: str | None
    title: str | None
    category: str | None
    status: str
    incident_at: datetime | None
    incident_location: str | None
    created_at: datetime
    evidence_count: int
    dossier_id: uuid.UUID | None


class ReportDetailOut(ReportSummaryOut):
    description: str | None
    evidence: list[EvidenceOut]
    pipeline: dict | None = None


class ReportCreatedOut(BaseModel):
    id: uuid.UUID
    reference_code: str | None
    status: str
    title: str | None
    category: str | None
    incident_at: datetime | None
    incident_location: str | None
    created_at: datetime
    evidence: list[EvidenceOut]
    pipeline: dict | None = None


class ReportListOut(BaseModel):
    items: list[ReportSummaryOut]
    total: int


class CategoryOut(BaseModel):
    value: str
    label: str


class CategoryListOut(BaseModel):
    categories: list[CategoryOut]


class MetaOut(BaseModel):
    """Everything the report form needs to render itself."""

    categories: list[CategoryOut]
    max_files: int = Field(description="Maximum number of files per report.")
    max_file_bytes: int = Field(description="Maximum size of a single file, in bytes.")
    accepted_kinds: list[str]
    llm_enabled: bool
