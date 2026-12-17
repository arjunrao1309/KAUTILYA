"""analyst sessions, officer credentials and submission embeddings

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("users", sa.Column("password_hash", sa.String(length=255), nullable=True))

    op.create_table(
        "submission_embeddings",
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("doc_text", sa.Text(), nullable=False),
        sa.Column("vector", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["submission_id"], ["submissions.id"], name=op.f("fk_submission_embeddings_submission_id_submissions")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_submission_embeddings")),
    )
    op.create_index(op.f("ix_submission_embeddings_submission_id"), "submission_embeddings", ["submission_id"], unique=False)

    op.create_table(
        "analyst_sessions",
        sa.Column("analyst_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("length(token_hash) = 64", name=op.f("ck_analyst_sessions_token_hash_length")),
        sa.ForeignKeyConstraint(["analyst_id"], ["users.id"], name=op.f("fk_analyst_sessions_analyst_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analyst_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_analyst_sessions_token_hash")),
    )
    op.create_index(op.f("ix_analyst_sessions_analyst_id"), "analyst_sessions", ["analyst_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_analyst_sessions_analyst_id"), table_name="analyst_sessions")
    op.drop_table("analyst_sessions")
    op.drop_index(op.f("ix_submission_embeddings_submission_id"), table_name="submission_embeddings")
    op.drop_table("submission_embeddings")
    op.drop_column("users", "password_hash")
