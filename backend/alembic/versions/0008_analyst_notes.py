"""analyst notes

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-16 23:00:00.000000

Adds ``analyst_notes``: an attributed, timestamped free-text note an analyst
attaches to a dossier. Notes are the analyst's own working record — they are
never fed to the correlation engine and never mutate a dossier on their own.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "analyst_notes",
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["dossier_id"], ["dossiers.id"], name=op.f("fk_analyst_notes_dossier_id_dossiers")),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], name=op.f("fk_analyst_notes_author_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analyst_notes")),
    )
    op.create_index(op.f("ix_analyst_notes_dossier_id"), "analyst_notes", ["dossier_id"], unique=False)
    op.create_index(op.f("ix_analyst_notes_author_id"), "analyst_notes", ["author_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_analyst_notes_author_id"), table_name="analyst_notes")
    op.drop_index(op.f("ix_analyst_notes_dossier_id"), table_name="analyst_notes")
    op.drop_table("analyst_notes")
