"""allow 'machine_matched' as a submission link status

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-16 22:00:00.000000

The correlation engine classifies a strong auto-link (score at or above the
machine threshold) as ``machine_matched`` so it is kept distinct from a weak
``candidate``. The original check constraint only permitted
``candidate/accepted/rejected``, so any strong match raised a CheckViolation and
aborted ingestion. This widens the constraint to match the engine's vocabulary.
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CONSTRAINT = "ck_submission_links_status_valid"
_OLD = "status IN ('candidate', 'accepted', 'rejected')"
_NEW = "status IN ('candidate', 'machine_matched', 'accepted', 'rejected')"


def upgrade() -> None:
    """Upgrade schema."""
    # Raw SQL avoids the metadata naming convention double-prefixing the name.
    op.execute(f"ALTER TABLE submission_links DROP CONSTRAINT {_CONSTRAINT}")
    op.execute(f"ALTER TABLE submission_links ADD CONSTRAINT {_CONSTRAINT} CHECK ({_NEW})")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(f"ALTER TABLE submission_links DROP CONSTRAINT {_CONSTRAINT}")
    op.execute(f"ALTER TABLE submission_links ADD CONSTRAINT {_CONSTRAINT} CHECK ({_OLD})")
