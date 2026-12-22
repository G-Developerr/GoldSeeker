"""decision journal

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-22 14:01:12.388528
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import app.core.db

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "decision_entries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("action", sa.String(length=8), nullable=False),
        sa.Column("symbol", sa.String(length=24), nullable=False),
        sa.Column("coingecko_id", sa.String(length=120), nullable=True),
        sa.Column("pair", sa.String(length=32), nullable=True),
        sa.Column("tx_id", sa.Integer(), nullable=True),
        sa.Column("paper_trade_id", sa.Integer(), nullable=True),
        sa.Column("decided_at", app.core.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column("created_at", app.core.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("next_check_at", app.core.db.UTCDateTime(timezone=True), nullable=True),
        sa.Column("data", app.core.db.EncryptedJSON(), nullable=False),
        sa.ForeignKeyConstraint(["paper_trade_id"], ["paper_trades.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tx_id"], ["portfolio_transactions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("paper_trade_id", name="uq_decision_entries_paper_trade"),
        sa.UniqueConstraint("tx_id", name="uq_decision_entries_tx"),
    )
    with op.batch_alter_table("decision_entries", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_decision_entries_decided_at"), ["decided_at"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_decision_entries_next_check_at"), ["next_check_at"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_decision_entries_user_id"), ["user_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("decision_entries", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_decision_entries_user_id"))
        batch_op.drop_index(batch_op.f("ix_decision_entries_next_check_at"))
        batch_op.drop_index(batch_op.f("ix_decision_entries_decided_at"))

    op.drop_table("decision_entries")
