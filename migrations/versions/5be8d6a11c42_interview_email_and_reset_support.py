"""Add interview scheduling, email idempotency, and reset-token records."""

from alembic import op
import sqlalchemy as sa


revision = "5be8d6a11c42"
down_revision = "09f33c028700"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "user",
        sa.Column("session_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column("interview", sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "interview",
        sa.Column("schedule_status", sa.String(length=24), nullable=False, server_default="Pending"),
    )
    op.add_column("email_log", sa.Column("dedupe_key", sa.String(length=200), nullable=True))
    op.create_index("ix_email_log_dedupe_key", "email_log", ["dedupe_key"], unique=True)
    op.create_table(
        "password_reset_token",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_password_reset_token_user_id", "password_reset_token", ["user_id"])


def downgrade():
    op.drop_index("ix_password_reset_token_user_id", table_name="password_reset_token")
    op.drop_table("password_reset_token")
    op.drop_index("ix_email_log_dedupe_key", table_name="email_log")
    op.drop_column("email_log", "dedupe_key")
    op.drop_column("interview", "schedule_status")
    op.drop_column("interview", "scheduled_at")
    op.drop_column("user", "session_version")
