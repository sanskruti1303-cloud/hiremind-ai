"""Add secure email retry metadata and encrypted outbox."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = "c847f23a910d"
down_revision = "a9c2d10f43b7"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "email_log",
        sa.Column("email_type", sa.String(length=64), nullable=False, server_default="general"),
    )
    op.add_column("email_log", sa.Column("owner_id", sa.Integer(), nullable=True))
    op.add_column("email_log", sa.Column("reset_token_id", sa.Integer(), nullable=True))
    op.add_column(
        "email_log",
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("email_log", sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("email_log", sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("email_log", sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_email_log_owner_id_user",
        "email_log",
        "user",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_email_log_reset_token_id_password_reset_token",
        "email_log",
        "password_reset_token",
        ["reset_token_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_email_log_owner_id", "email_log", ["owner_id"])
    op.create_index("ix_email_log_reset_token_id", "email_log", ["reset_token_id"])
    op.create_index("ix_email_log_next_attempt_at", "email_log", ["next_attempt_at"])
    op.create_table(
        "email_outbox",
        sa.Column("log_id", sa.Integer(), nullable=False),
        sa.Column("encrypted_payload", sa.Text().with_variant(mysql.LONGTEXT(), "mysql"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["log_id"], ["email_log.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("log_id"),
    )


def downgrade():
    op.drop_table("email_outbox")
    op.drop_index("ix_email_log_next_attempt_at", table_name="email_log")
    op.drop_index("ix_email_log_reset_token_id", table_name="email_log")
    op.drop_index("ix_email_log_owner_id", table_name="email_log")
    op.drop_constraint(
        "fk_email_log_reset_token_id_password_reset_token", "email_log", type_="foreignkey"
    )
    op.drop_constraint("fk_email_log_owner_id_user", "email_log", type_="foreignkey")
    op.drop_column("email_log", "next_attempt_at")
    op.drop_column("email_log", "sent_at")
    op.drop_column("email_log", "last_attempt_at")
    op.drop_column("email_log", "attempt_count")
    op.drop_column("email_log", "reset_token_id")
    op.drop_column("email_log", "owner_id")
    op.drop_column("email_log", "email_type")
