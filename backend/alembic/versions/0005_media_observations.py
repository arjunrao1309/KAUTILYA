"""unified multimodal observation schema

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16 18:30:00.000000

Adds ``media_observations``: the single structured schema every modality
(video, image, audio, document, container) collapses into. Each row links back
to its evidence item and repeats the original's SHA-256, so a derivative is
always traceable to the immutable bytes it came from.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: Union[str, Sequence[str], None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "media_observations",
        sa.Column("evidence_id", sa.Uuid(), nullable=False),
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("observation_code", sa.String(length=32), nullable=False),
        sa.Column("modality", sa.String(length=16), nullable=False),
        sa.Column("observation_type", sa.String(length=32), nullable=False),
        sa.Column("media_type", sa.String(length=128), nullable=False),
        sa.Column("timestamp_start", sa.Float(), nullable=True),
        sa.Column("timestamp_end", sa.Float(), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("observation_text", sa.Text(), nullable=False),
        sa.Column("extraction_method", sa.String(length=64), nullable=False),
        sa.Column("extraction_engine", sa.String(length=64), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("review_status", sa.String(length=32), server_default="machine_generated", nullable=False),
        sa.Column("is_synthetic", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("derivative_keys", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name=op.f("ck_media_observations_confidence_range")),
        sa.CheckConstraint(
            "review_status IN ('machine_generated', 'analyst_reviewed', 'analyst_corrected', 'rejected')",
            name=op.f("ck_media_observations_review_status_valid"),
        ),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence_items.id"], name=op.f("fk_media_observations_evidence_id_evidence_items")),
        sa.ForeignKeyConstraint(["submission_id"], ["submissions.id"], name=op.f("fk_media_observations_submission_id_submissions")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_observations")),
    )
    op.create_index(op.f("ix_media_observations_evidence_id"), "media_observations", ["evidence_id"], unique=False)
    op.create_index(op.f("ix_media_observations_submission_id"), "media_observations", ["submission_id"], unique=False)
    op.create_index(op.f("ix_media_observations_observation_code"), "media_observations", ["observation_code"], unique=False)
    op.create_index(op.f("ix_media_observations_observation_type"), "media_observations", ["observation_type"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_media_observations_observation_type"), table_name="media_observations")
    op.drop_index(op.f("ix_media_observations_observation_code"), table_name="media_observations")
    op.drop_index(op.f("ix_media_observations_submission_id"), table_name="media_observations")
    op.drop_index(op.f("ix_media_observations_evidence_id"), table_name="media_observations")
    op.drop_table("media_observations")
