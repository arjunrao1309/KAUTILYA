"""evidence chunks for hybrid retrieval

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16 21:00:00.000000

Adds ``evidence_chunks``: the retrievable passages (report body, claims and
timestamped observations) that back hybrid RAG. Each chunk stores its embedding
inline and an optional ChromaDB id, plus the reference code and timestamp/page
needed to build a strict citation.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "evidence_chunks",
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_id", sa.Uuid(), nullable=True),
        sa.Column("dossier_id", sa.Uuid(), nullable=True),
        sa.Column("observation_id", sa.Uuid(), nullable=True),
        sa.Column("reference_code", sa.String(length=64), nullable=True),
        sa.Column("chunk_kind", sa.String(length=24), nullable=False),
        sa.Column("source_ref", sa.String(length=64), nullable=True),
        sa.Column("label", sa.String(length=160), nullable=True),
        sa.Column("timestamp_start", sa.Float(), nullable=True),
        sa.Column("timestamp_end", sa.Float(), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.String(length=64), nullable=False),
        sa.Column("vector", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("is_synthetic", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("chroma_id", sa.String(length=64), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "chunk_kind IN ('report', 'claim', 'observation', 'evidence')",
            name=op.f("ck_evidence_chunks_chunk_kind_valid"),
        ),
        sa.ForeignKeyConstraint(["submission_id"], ["submissions.id"], name=op.f("fk_evidence_chunks_submission_id_submissions")),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence_items.id"], name=op.f("fk_evidence_chunks_evidence_id_evidence_items")),
        sa.ForeignKeyConstraint(["dossier_id"], ["dossiers.id"], name=op.f("fk_evidence_chunks_dossier_id_dossiers")),
        sa.ForeignKeyConstraint(["observation_id"], ["media_observations.id"], name=op.f("fk_evidence_chunks_observation_id_media_observations")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evidence_chunks")),
    )
    op.create_index(op.f("ix_evidence_chunks_submission_id"), "evidence_chunks", ["submission_id"], unique=False)
    op.create_index(op.f("ix_evidence_chunks_evidence_id"), "evidence_chunks", ["evidence_id"], unique=False)
    op.create_index(op.f("ix_evidence_chunks_dossier_id"), "evidence_chunks", ["dossier_id"], unique=False)
    op.create_index(op.f("ix_evidence_chunks_observation_id"), "evidence_chunks", ["observation_id"], unique=False)
    op.create_index(op.f("ix_evidence_chunks_reference_code"), "evidence_chunks", ["reference_code"], unique=False)
    op.create_index(op.f("ix_evidence_chunks_chunk_kind"), "evidence_chunks", ["chunk_kind"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_evidence_chunks_chunk_kind"), table_name="evidence_chunks")
    op.drop_index(op.f("ix_evidence_chunks_reference_code"), table_name="evidence_chunks")
    op.drop_index(op.f("ix_evidence_chunks_observation_id"), table_name="evidence_chunks")
    op.drop_index(op.f("ix_evidence_chunks_dossier_id"), table_name="evidence_chunks")
    op.drop_index(op.f("ix_evidence_chunks_evidence_id"), table_name="evidence_chunks")
    op.drop_index(op.f("ix_evidence_chunks_submission_id"), table_name="evidence_chunks")
    op.drop_table("evidence_chunks")
