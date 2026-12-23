"""improvement requests

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-23 06:54:26.341787
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import app.core.db

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "improvement_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("uid", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("auto", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("data", app.core.db.EncryptedJSON(), nullable=False),
        sa.Column("issue_number", sa.Integer(), nullable=True),
        sa.Column("fixed_in", sa.String(length=16), nullable=True),
        sa.Column("created_at", app.core.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column("last_at", app.core.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column("sent_at", app.core.db.UTCDateTime(timezone=True), nullable=True),
        sa.Column("checked_at", app.core.db.UTCDateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("uid"),
    )
    with op.batch_alter_table("improvement_requests", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_improvement_requests_created_at"), ["created_at"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_improvement_requests_fingerprint"), ["fingerprint"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_improvement_requests_user_id"), ["user_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("improvement_requests", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_improvement_requests_user_id"))
        batch_op.drop_index(batch_op.f("ix_improvement_requests_fingerprint"))
        batch_op.drop_index(batch_op.f("ix_improvement_requests_created_at"))

    op.drop_table("improvement_requests")
