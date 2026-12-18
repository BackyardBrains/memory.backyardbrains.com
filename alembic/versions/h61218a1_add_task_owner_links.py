"""add task owner, links and create/update timestamps

All four columns are nullable and have no server default, so existing rows
keep NULL (meaning "not recorded") instead of being stamped with the
migration time, and current callers that send none of them keep working.

Revision ID: h61218a1
Revises: g61207a1
Create Date: 2026-12-18 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op


revision = "h61218a1"
down_revision = "g61207a1"
branch_labels = depends_on = None


def upgrade() -> None:
    op.add_column("task", sa.Column("owner", sa.Text(), nullable=True))
    op.add_column("task", sa.Column("links", sa.JSON(), nullable=True))
    op.add_column("task", sa.Column("created_at", sa.DateTime(), nullable=True))
    op.add_column("task", sa.Column("updated_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("task", "updated_at")
    op.drop_column("task", "created_at")
    op.drop_column("task", "links")
    op.drop_column("task", "owner")
