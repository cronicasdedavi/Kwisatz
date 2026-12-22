"""daily counter of paid model calls

Revision ID: 0005_paid_calls
Revises: 0004_indexes
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_paid_calls"
down_revision = "0004_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("paid_calls", sa.Column("day", sa.String(10), primary_key=True),
                    sa.Column("calls", sa.Integer(), nullable=False))


def downgrade() -> None:
    op.drop_table("paid_calls")
