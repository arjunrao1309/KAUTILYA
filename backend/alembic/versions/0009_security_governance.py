"""security, governance and face-infrastructure removal

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-16 23:30:00.000000

Phase 6 (§22–§25):

* Authentication hardening — officer lockout, last-login, TOTP multi-factor
  state on ``users``; a single-use ``password_reset_tokens`` table shared by the
  portal and the workstation.
* Data governance — a deletion/anonymisation request marker on ``citizens``; a
  legal hold and retention window on ``submissions``; a legal hold on
  ``evidence_items``. A held submission is never purged by a retention sweep.
* Face-infrastructure removal — the legacy ``face_matches``, ``face_searches``,
  ``gallery_entries``, ``galleries`` and ``face_records`` tables were verified
  unused by every route, service and frontend screen and are dropped. The
  product must not perform facial identification, biometric matching or person
  identification. The downgrade recreates them verbatim so the change is
  reversible and no migration or data history is discarded.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: Union[str, Sequence[str], None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    """Upgrade schema."""
    # ---- authentication hardening (users) ---------------------------------
    op.add_column("users", sa.Column("failed_logins", sa.Integer(), server_default="0", nullable=False))
    op.add_column("users", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("mfa_secret", sa.String(length=64), nullable=True))
    op.add_column("users", sa.Column("mfa_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("users", sa.Column("mfa_last_step", sa.Integer(), nullable=True))

    op.create_table(
        "password_reset_tokens",
        sa.Column("subject_type", sa.String(length=16), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_ip", sa.String(length=64), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("length(token_hash) = 64", name=op.f("ck_password_reset_tokens_token_hash_length")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_password_reset_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_password_reset_tokens_token_hash")),
    )
    op.create_index(op.f("ix_password_reset_tokens_subject_type"), "password_reset_tokens", ["subject_type"])
    op.create_index(op.f("ix_password_reset_tokens_subject_id"), "password_reset_tokens", ["subject_id"])

    # ---- data governance --------------------------------------------------
    op.add_column("citizens", sa.Column("deletion_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("citizens", sa.Column("anonymized_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("submissions", sa.Column("legal_hold", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("submissions", sa.Column("retention_class", sa.String(length=32), server_default="standard", nullable=False))
    op.add_column("submissions", sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("evidence_items", sa.Column("legal_hold", sa.Boolean(), server_default=sa.text("false"), nullable=False))

    # ---- face-infrastructure removal (§25) --------------------------------
    op.drop_index(op.f("ix_face_matches_search_id"), table_name="face_matches")
    op.drop_index(op.f("ix_face_matches_entry_id"), table_name="face_matches")
    op.drop_index(op.f("ix_face_matches_decided_by"), table_name="face_matches")
    op.drop_table("face_matches")
    op.drop_index(op.f("ix_face_searches_query_face_id"), table_name="face_searches")
    op.drop_index(op.f("ix_face_searches_gallery_id"), table_name="face_searches")
    op.drop_index(op.f("ix_face_searches_dossier_id"), table_name="face_searches")
    op.drop_index(op.f("ix_face_searches_actor_id"), table_name="face_searches")
    op.drop_table("face_searches")
    op.drop_index(op.f("ix_gallery_entries_gallery_id"), table_name="gallery_entries")
    op.drop_index(op.f("ix_gallery_entries_face_record_id"), table_name="gallery_entries")
    op.drop_index(op.f("ix_gallery_entries_entity_id"), table_name="gallery_entries")
    op.drop_index(op.f("ix_gallery_entries_created_by"), table_name="gallery_entries")
    op.drop_table("gallery_entries")
    op.drop_table("galleries")
    op.drop_index(op.f("ix_face_records_evidence_id"), table_name="face_records")
    op.drop_index(op.f("ix_face_records_entity_id"), table_name="face_records")
    op.drop_table("face_records")


def downgrade() -> None:
    """Downgrade schema."""
    # ---- recreate the face tables verbatim (dependency order) -------------
    op.create_table(
        "face_records",
        sa.Column("evidence_id", sa.Uuid(), nullable=False),
        sa.Column("media_offset_ms", sa.Integer(), nullable=True),
        sa.Column("bbox", _JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("quality", _JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("template_ref", sa.String(length=128), nullable=True),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], name=op.f("fk_face_records_entity_id_entities")),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence_items.id"], name=op.f("fk_face_records_evidence_id_evidence_items")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_face_records")),
    )
    op.create_index(op.f("ix_face_records_entity_id"), "face_records", ["entity_id"], unique=False)
    op.create_index(op.f("ix_face_records_evidence_id"), "face_records", ["evidence_id"], unique=False)
    op.create_table(
        "galleries",
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("kind", sa.String(length=32), server_default="gallery", nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="active", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('gallery', 'persons_of_interest')", name=op.f("ck_galleries_kind_valid")),
        sa.CheckConstraint("status IN ('active', 'retired')", name=op.f("ck_galleries_status_valid")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_galleries_created_by_users")),
        sa.ForeignKeyConstraint(["dossier_id"], ["dossiers.id"], name=op.f("fk_galleries_dossier_id_dossiers")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_galleries")),
    )
    op.create_index(op.f("ix_galleries_dossier_id"), "galleries", ["dossier_id"], unique=False)
    op.create_table(
        "gallery_entries",
        sa.Column("gallery_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=256), nullable=False),
        sa.Column("face_record_id", sa.Uuid(), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="machine_generated", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("review_date", sa.Date(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('machine_generated', 'analyst_ratified', 'retired', 'rejected')", name=op.f("ck_gallery_entries_status_valid")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_gallery_entries_created_by_users")),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], name=op.f("fk_gallery_entries_entity_id_entities")),
        sa.ForeignKeyConstraint(["face_record_id"], ["face_records.id"], name=op.f("fk_gallery_entries_face_record_id_face_records")),
        sa.ForeignKeyConstraint(["gallery_id"], ["galleries.id"], name=op.f("fk_gallery_entries_gallery_id_galleries")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gallery_entries")),
    )
    op.create_index(op.f("ix_gallery_entries_created_by"), "gallery_entries", ["created_by"], unique=False)
    op.create_index(op.f("ix_gallery_entries_entity_id"), "gallery_entries", ["entity_id"], unique=False)
    op.create_index(op.f("ix_gallery_entries_face_record_id"), "gallery_entries", ["face_record_id"], unique=False)
    op.create_index(op.f("ix_gallery_entries_gallery_id"), "gallery_entries", ["gallery_id"], unique=False)
    op.create_table(
        "face_searches",
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("gallery_id", sa.Uuid(), nullable=False),
        sa.Column("query_face_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("trigger", sa.String(length=16), server_default="automatic", nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("trigger IN ('automatic', 'analyst')", name=op.f("ck_face_searches_trigger_valid")),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], name=op.f("fk_face_searches_actor_id_users")),
        sa.ForeignKeyConstraint(["dossier_id"], ["dossiers.id"], name=op.f("fk_face_searches_dossier_id_dossiers")),
        sa.ForeignKeyConstraint(["gallery_id"], ["galleries.id"], name=op.f("fk_face_searches_gallery_id_galleries")),
        sa.ForeignKeyConstraint(["query_face_id"], ["face_records.id"], name=op.f("fk_face_searches_query_face_id_face_records")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_face_searches")),
    )
    op.create_index(op.f("ix_face_searches_actor_id"), "face_searches", ["actor_id"], unique=False)
    op.create_index(op.f("ix_face_searches_dossier_id"), "face_searches", ["dossier_id"], unique=False)
    op.create_index(op.f("ix_face_searches_gallery_id"), "face_searches", ["gallery_id"], unique=False)
    op.create_index(op.f("ix_face_searches_query_face_id"), "face_searches", ["query_face_id"], unique=False)
    op.create_table(
        "face_matches",
        sa.Column("search_id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="candidate", nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('candidate', 'machine_matched', 'analyst_confirmed', 'rejected', 'deferred')", name=op.f("ck_face_matches_status_valid")),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], name=op.f("fk_face_matches_decided_by_users")),
        sa.ForeignKeyConstraint(["entry_id"], ["gallery_entries.id"], name=op.f("fk_face_matches_entry_id_gallery_entries")),
        sa.ForeignKeyConstraint(["search_id"], ["face_searches.id"], name=op.f("fk_face_matches_search_id_face_searches")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_face_matches")),
        sa.UniqueConstraint("search_id", "entry_id", name=op.f("uq_face_matches_search_id")),
    )
    op.create_index(op.f("ix_face_matches_decided_by"), "face_matches", ["decided_by"], unique=False)
    op.create_index(op.f("ix_face_matches_entry_id"), "face_matches", ["entry_id"], unique=False)
    op.create_index(op.f("ix_face_matches_search_id"), "face_matches", ["search_id"], unique=False)

    # ---- governance columns -----------------------------------------------
    op.drop_column("evidence_items", "legal_hold")
    op.drop_column("submissions", "retention_until")
    op.drop_column("submissions", "retention_class")
    op.drop_column("submissions", "legal_hold")
    op.drop_column("citizens", "anonymized_at")
    op.drop_column("citizens", "deletion_requested_at")

    # ---- authentication columns -------------------------------------------
    op.drop_index(op.f("ix_password_reset_tokens_subject_id"), table_name="password_reset_tokens")
    op.drop_index(op.f("ix_password_reset_tokens_subject_type"), table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")
    op.drop_column("users", "mfa_last_step")
    op.drop_column("users", "mfa_enabled")
    op.drop_column("users", "mfa_secret")
    op.drop_column("users", "last_login_at")
    op.drop_column("users", "locked_until")
    op.drop_column("users", "failed_logins")
