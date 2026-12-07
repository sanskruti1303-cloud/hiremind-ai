from datetime import datetime, timezone

from flask_login import UserMixin
from sqlalchemy.dialects.mysql import LONGTEXT
from werkzeug.security import check_password_hash, generate_password_hash

from app import db


def utcnow():
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    session_version = db.Column(db.Integer, nullable=False, default=1)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="candidate")
    is_demo = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    profile = db.relationship("CandidateProfile", back_populates="user", uselist=False, cascade="all, delete-orphan")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def get_id(self):
        return f"{self.id}:{self.session_version}"


class CandidateProfile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    phone = db.Column(db.String(40), default="")
    education = db.Column(db.Text, default="")
    skills = db.Column(db.Text, default="")
    projects = db.Column(db.Text, default="")
    certifications = db.Column(db.Text, default="")
    experience = db.Column(db.Text, default="")
    resume_path = db.Column(db.String(500))
    resume_text = db.Column(db.Text, default="")
    career_goal = db.Column(db.String(200), default="")
    user = db.relationship("User", back_populates="profile")


class Job(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    hr_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    company = db.Column(db.String(160), nullable=False)
    location = db.Column(db.String(160), default="Remote")
    description = db.Column(db.Text, nullable=False)
    required_skills = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    is_demo = db.Column(db.Boolean, nullable=False, default=False)
    hr = db.relationship("User", backref="posted_jobs")


class Application(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    candidate_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    status = db.Column(db.String(32), nullable=False, default="Applied")
    match_score = db.Column(db.Float, nullable=False, default=0)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    candidate = db.relationship("User", backref="applications")
    job = db.relationship("Job", backref="applications")
    __table_args__ = (db.UniqueConstraint("candidate_id", "job_id", name="unique_candidate_job"),)


class SavedJob(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    candidate_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    __table_args__ = (db.UniqueConstraint("candidate_id", "job_id", name="unique_saved_job"),)


class Question(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    role = db.Column(db.String(100), nullable=False, default="General")
    topic = db.Column(db.String(100), nullable=False, default="Technical")
    difficulty = db.Column(db.String(20), nullable=False, default="Medium")
    prompt = db.Column(db.String(700), nullable=False, unique=True)
    is_demo = db.Column(db.Boolean, nullable=False, default=False)


class Interview(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("application.id"), nullable=False)
    round_number = db.Column(db.Integer, nullable=False)
    question_ids = db.Column(db.JSON, nullable=False, default=list)
    submitted = db.Column(db.Boolean, nullable=False, default=False)
    score = db.Column(db.Float)
    feedback = db.Column(db.Text, default="")
    review_notes = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    scheduled_at = db.Column(db.DateTime(timezone=True))
    schedule_status = db.Column(db.String(24), nullable=False, default="Pending")
    application = db.relationship("Application", backref="interviews")
    answers = db.relationship("InterviewAnswer", back_populates="interview", cascade="all, delete-orphan")
    consent = db.relationship("InterviewConsent", back_populates="interview", uselist=False, cascade="all, delete-orphan")
    integrity_events = db.relationship("InterviewIntegrityEvent", back_populates="interview", cascade="all, delete-orphan")
    __table_args__ = (db.UniqueConstraint("application_id", "round_number", name="unique_application_round"),)


class InterviewAnswer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    interview_id = db.Column(db.Integer, db.ForeignKey("interview.id"), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey("question.id"), nullable=False)
    answer_text = db.Column(db.Text, nullable=False, default="")
    score = db.Column(db.Float, nullable=False, default=0)
    feedback = db.Column(db.Text, default="")
    interview = db.relationship("Interview", back_populates="answers")
    question = db.relationship("Question")


class ChatMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    role = db.Column(db.String(16), nullable=False)
    content = db.Column(db.Text, nullable=False)
    agent_name = db.Column(db.String(80), default="")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    user = db.relationship("User", backref="chat_messages")


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    user = db.relationship("User", backref="notifications")


class EmailLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    recipient = db.Column(db.String(254), nullable=False)
    subject = db.Column(db.String(250), nullable=False)
    status = db.Column(db.String(30), nullable=False)
    detail = db.Column(db.String(500), default="")
    dedupe_key = db.Column(db.String(200), unique=True, index=True)
    email_type = db.Column(db.String(64), nullable=False, default="general")
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"), index=True)
    reset_token_id = db.Column(
        db.Integer, db.ForeignKey("password_reset_token.id", ondelete="SET NULL"), index=True
    )
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    last_attempt_at = db.Column(db.DateTime(timezone=True))
    sent_at = db.Column(db.DateTime(timezone=True))
    next_attempt_at = db.Column(db.DateTime(timezone=True), index=True)
    is_demo = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class EmailOutbox(db.Model):
    log_id = db.Column(
        db.Integer, db.ForeignKey("email_log.id", ondelete="CASCADE"), primary_key=True
    )
    encrypted_payload = db.Column(db.Text().with_variant(LONGTEXT(), "mysql"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class ActivityLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    action = db.Column(db.String(120), nullable=False)
    detail = db.Column(db.String(500), default="")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class PasswordResetToken(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    used_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class CareerRoadmapTask(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    candidate_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    roadmap_key = db.Column(db.String(100), nullable=False)
    task_key = db.Column(db.String(120), nullable=False)
    completed_at = db.Column(db.DateTime(timezone=True))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    __table_args__ = (
        db.UniqueConstraint("candidate_id", "roadmap_key", "task_key", name="unique_candidate_roadmap_task"),
    )


class InterviewConsent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    interview_id = db.Column(db.Integer, db.ForeignKey("interview.id", ondelete="CASCADE"), nullable=False)
    candidate_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    browser_monitoring = db.Column(db.Boolean, nullable=False, default=False)
    device_status_monitoring = db.Column(db.Boolean, nullable=False, default=False)
    consent_version = db.Column(db.String(32), nullable=False)
    decided_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    interview = db.relationship("Interview", back_populates="consent")
    candidate = db.relationship("User")
    __table_args__ = (
        db.UniqueConstraint("interview_id", "candidate_id", name="unique_interview_candidate_consent"),
    )


class InterviewIntegrityEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    interview_id = db.Column(db.Integer, db.ForeignKey("interview.id", ondelete="CASCADE"), nullable=False, index=True)
    candidate_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = db.Column(db.String(48), nullable=False)
    category = db.Column(db.String(24), nullable=False)
    occurred_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    duration_ms = db.Column(db.Integer, nullable=False, default=0)
    interview = db.relationship("Interview", back_populates="integrity_events")
    candidate = db.relationship("User")
