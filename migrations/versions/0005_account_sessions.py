"""Add expiring account sessions."""

import sqlalchemy as sa
from alembic import op

revision = "0005_account_sessions"
down_revision = "0004_payment_followup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "account_sessions",
        sa.Column("token_digest", sa.LargeBinary(32), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.user_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_account_sessions_expires_at", "account_sessions", ["expires_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_account_sessions_expires_at", table_name="account_sessions")
    op.drop_table("account_sessions")
