"""Черновики программирования анкет.

Revision ID: 0004_survey_drafts
Revises: 0003_auth
"""

import sqlalchemy as sa
from alembic import op

revision = "0004_survey_drafts"
down_revision = "0003_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "survey_drafts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner", sa.String(36), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("turn", sa.Integer, nullable=False),
        sa.Column("document", sa.Text, nullable=False),
    )
    op.create_index("ix_survey_drafts_owner", "survey_drafts", ["owner"])
    op.create_index("ix_survey_drafts_expires_at", "survey_drafts", ["expires_at"])


def downgrade() -> None:
    op.drop_table("survey_drafts")
