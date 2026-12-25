"""Usage counts: the question and model-spend counters behind the usage limits, so a restart does not reset them.

One row per key and window length. A new window overwrites the row, so the table does not grow with time. The person key holds the hashed
requester tag that run ids already carry, never the user id; no question text is stored.

Revision ID: 0016_usage_counts
Revises: 0015_connect_warm_up
"""

import sqlalchemy as sa
from alembic import op

revision = "0016_usage_counts"
down_revision = "0015_connect_warm_up"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "usage_counts",
        sa.Column("usage_key", sa.String(length=300), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("window_index", sa.BigInteger(), nullable=False),
        sa.Column("used", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("usage_key", "window_seconds"),
    )


def downgrade() -> None:
    op.drop_table("usage_counts")
