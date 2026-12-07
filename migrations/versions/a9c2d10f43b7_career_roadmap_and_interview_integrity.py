"""Persist roadmap progress, consent, and interview review events."""

from alembic import op
import sqlalchemy as sa


revision = "a9c2d10f43b7"
down_revision = "5be8d6a11c42"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("interview", sa.Column("review_notes", sa.Text(), nullable=True))
    op.execute("UPDATE interview SET review_notes = '' WHERE review_notes IS NULL")
    op.alter_column("interview", "review_notes", existing_type=sa.Text(), nullable=False)

    op.create_table(
        "career_roadmap_task",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("roadmap_key", sa.String(length=100), nullable=False),
        sa.Column("task_key", sa.String(length=120), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["candidate_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "candidate_id", "roadmap_key", "task_key",
            name="unique_candidate_roadmap_task",
        ),
    )
    op.create_index(
        "ix_career_roadmap_task_candidate_id",
        "career_roadmap_task",
        ["candidate_id"],
    )

    op.create_table(
        "interview_consent",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("interview_id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("browser_monitoring", sa.Boolean(), nullable=False),
        sa.Column("device_status_monitoring", sa.Boolean(), nullable=False),
        sa.Column("consent_version", sa.String(length=32), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["candidate_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["interview_id"], ["interview.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "interview_id", "candidate_id",
            name="unique_interview_candidate_consent",
        ),
    )

    op.create_table(
        "interview_integrity_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("interview_id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["candidate_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["interview_id"], ["interview.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_interview_integrity_event_candidate_id",
        "interview_integrity_event",
        ["candidate_id"],
    )
    op.create_index(
        "ix_interview_integrity_event_interview_id",
        "interview_integrity_event",
        ["interview_id"],
    )
    op.create_index(
        "ix_interview_integrity_event_occurred_at",
        "interview_integrity_event",
        ["occurred_at"],
    )


def downgrade():
    op.drop_index("ix_interview_integrity_event_occurred_at", table_name="interview_integrity_event")
    op.drop_index("ix_interview_integrity_event_interview_id", table_name="interview_integrity_event")
    op.drop_index("ix_interview_integrity_event_candidate_id", table_name="interview_integrity_event")
    op.drop_table("interview_integrity_event")
    op.drop_table("interview_consent")
    op.drop_index("ix_career_roadmap_task_candidate_id", table_name="career_roadmap_task")
    op.drop_table("career_roadmap_task")
    op.drop_column("interview", "review_notes")
