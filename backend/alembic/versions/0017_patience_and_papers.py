# ruff: noqa: E501
"""waits, the monthly plan and the papers that prove a purchase

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-24 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import app.core.db

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "waits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("coingecko_id", sa.String(length=120), nullable=False),
        sa.Column("symbol", sa.String(length=24), nullable=False),
        sa.Column("pair", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("started_at", app.core.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column("until", app.core.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column("told_at", app.core.db.UTCDateTime(timezone=True), nullable=True),
        sa.Column("data", app.core.db.EncryptedJSON(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("waits", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_waits_until"), ["until"], unique=False)
        batch_op.create_index(batch_op.f("ix_waits_user_id"), ["user_id"], unique=False)

    op.create_table(
        "monthly_plans",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("told_month", sa.String(length=7), nullable=True),
        sa.Column("created_at", app.core.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column("updated_at", app.core.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column("data", app.core.db.EncryptedJSON(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_monthly_plans_user"),
    )
    with op.batch_alter_table("monthly_plans", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_monthly_plans_user_id"), ["user_id"], unique=False)

    op.create_table(
        "proof_documents",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("created_at", app.core.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column("data", app.core.db.EncryptedJSON(), nullable=False),
        sa.Column("content", app.core.db.EncryptedText(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("proof_documents", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_proof_documents_user_id"), ["user_id"], unique=False)


def downgrade() -> None:
    for table, columns in (("proof_documents", ("user_id",)), ("monthly_plans", ("user_id",)), ("waits", ("user_id", "until"))):
        with op.batch_alter_table(table, schema=None) as batch_op:
            for c in columns:
                batch_op.drop_index(batch_op.f(f"ix_{table}_{c}"))
        op.drop_table(table)
