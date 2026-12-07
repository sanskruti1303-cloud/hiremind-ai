import hashlib
import secrets
from datetime import timedelta
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask import session
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, or_
from urllib.parse import urlsplit
from email_validator import EmailNotValidError, validate_email

from app import db
from app.models import (
    ActivityLog,
    CandidateProfile,
    CareerRoadmapTask,
    ChatMessage,
    EmailLog,
    EmailOutbox,
    InterviewAnswer,
    Interview,
    Notification,
    PasswordResetToken,
    SavedJob,
    Application,
    User,
    utcnow,
)
from app.services.emailer import deliver_queued_email, notify_user, queue_email

bp = Blueprint("auth", __name__)
PASSWORD_RESET_MAX_AGE = 3600


def _token_digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _get_valid_reset(token):
    reset = PasswordResetToken.query.filter_by(token_hash=_token_digest(token), used_at=None).first()
    if not reset:
        return None
    expires_at = reset.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=utcnow().tzinfo)
    if expires_at <= utcnow():
        return None
    return reset


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        try:
            email = validate_email(email, check_deliverability=False).normalized.lower()
        except EmailNotValidError:
            email = ""
        password = request.form.get("password", "")
        role = request.form.get("role", "candidate")
        if not name or len(name) > 120 or not email:
            flash("Enter a valid name and email address.", "danger")
        elif len(password) < 8:
            flash("Password must contain at least 8 characters.", "danger")
        elif role not in {"candidate", "hr"}:
            flash("Choose a valid account type.", "danger")
        elif db.session.scalar(db.select(User).where(func.lower(User.email) == email)):
            flash("An account with that email already exists.", "danger")
        else:
            user = User(name=name, email=email, role=role)
            user.set_password(password)
            db.session.add(user)
            if role == "candidate":
                db.session.add(CandidateProfile(user=user))
            db.session.flush()
            email_log = notify_user(
                user,
                "Welcome to HireMind AI",
                f"Hello {user.name},\n\nYour HireMind AI account is ready. Sign in at "
                f"{current_app.config['PUBLIC_BASE_URL'].rstrip('/')}{url_for('auth.login')} "
                "to complete your profile and explore the platform.",
                dedupe_key=f"registration-confirmation-{user.id}",
                email_type="registration_confirmation",
            )
            db.session.commit()
            email_log = deliver_queued_email(email_log.id)
            login_user(user)
            flash(f"Your account is ready. Confirmation email status: {email_log.status.title()}.", "success")
            return redirect(url_for("main.dashboard"))
    return render_template("auth/register.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = db.session.scalar(db.select(User).where(func.lower(User.email) == email))
        if user and user.check_password(password):
            login_user(user, remember=request.form.get("remember") == "on")
            target = request.args.get("next", "")
            parsed = urlsplit(target)
            if target.startswith("/") and not target.startswith("//") and not parsed.netloc and not parsed.scheme:
                return redirect(target)
            return redirect(url_for("main.dashboard"))
        flash("Email or password is incorrect.", "danger")
    return render_template("auth/login.html")


@bp.post("/logout")
def logout():
    logout_user()
    session.clear()
    flash("You are signed out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = db.session.scalar(
            db.select(User).where(func.lower(User.email) == email).with_for_update()
        )
        email_log = None
        if user:
            recent_reset_email = EmailLog.query.filter_by(
                owner_id=user.id,
                email_type="password_reset",
            ).filter(EmailLog.created_at >= utcnow() - timedelta(minutes=1)).first()
            if not recent_reset_email:
                token = secrets.token_urlsafe(32)
                for old_token in PasswordResetToken.query.filter_by(user_id=user.id, used_at=None).all():
                    old_token.used_at = utcnow()
                reset = PasswordResetToken(
                    user_id=user.id,
                    token_hash=_token_digest(token),
                    expires_at=utcnow() + timedelta(seconds=PASSWORD_RESET_MAX_AGE),
                )
                db.session.add(reset)
                db.session.flush()
                reset_path = url_for("auth.reset_password", token=token)
                public_url = current_app.config["PUBLIC_BASE_URL"].rstrip("/")
                email_log = queue_email(
                    user.email,
                    "Reset your HireMind AI password",
                    f"Hello {user.name},\n\nUse the following link within one hour to reset your HireMind AI password:\n\n"
                    f"{public_url}{reset_path}\n\nIf you did not request this, you can ignore this email.",
                    dedupe_key=f"password-reset-{reset.id}",
                    email_type="password_reset",
                    owner_id=user.id,
                    reset_token_id=reset.id,
                )
        db.session.commit()
        if email_log:
            deliver_queued_email(email_log.id)
        flash("If an account exists for that email and email delivery is configured, password reset instructions will be sent.", "info")
    return render_template("auth/forgot_password.html")


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    reset = _get_valid_reset(token)
    user = db.session.get(User, reset.user_id) if reset else None
    if not reset or not user:
        flash("That password reset link is invalid, expired, or already used. Request a new one.", "danger")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("confirmation", "")
        if len(password) < 8:
            flash("Password must contain at least 8 characters.", "danger")
        elif password != confirmation:
            flash("The password confirmation does not match.", "danger")
        else:
            user.set_password(password)
            user.session_version += 1
            reset.used_at = utcnow()
            db.session.commit()
            logout_user()
            flash("Your password was reset. Sign in with your new password.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset_password.html")


@bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        try:
            email = validate_email(email, check_deliverability=False).normalized.lower()
        except EmailNotValidError:
            email = ""
        if not name or len(name) > 120 or not email:
            flash("Enter a valid name and email address.", "danger")
        elif db.session.scalar(
            db.select(User).where(func.lower(User.email) == email, User.id != current_user.id)
        ):
            flash("That email address is already associated with another account.", "danger")
        else:
            email_changed = email != current_user.email.lower()
            new_password = request.form.get("new_password", "")
            current_password = request.form.get("current_password", "")
            credentials_changed = email_changed or bool(new_password)
            if (email_changed or new_password) and not current_user.check_password(current_password):
                flash("Enter your current password to change your email or password.", "danger")
                return render_template("auth/settings.html", profile=current_user.profile)
            if new_password:
                if new_password != request.form.get("confirm_password", ""):
                    flash("The new password confirmation does not match.", "danger")
                    return render_template("auth/settings.html", profile=current_user.profile)
                if len(new_password) < 8:
                    flash("New password must contain at least 8 characters.", "danger")
                    return render_template("auth/settings.html", profile=current_user.profile)
            current_user.name = name
            current_user.email = email
            if new_password:
                current_user.set_password(new_password)
            if credentials_changed:
                current_user.session_version += 1
            if current_user.role == "candidate":
                profile = current_user.profile
                if not profile:
                    profile = CandidateProfile(user=current_user)
                    db.session.add(profile)
                for field in ("phone", "education", "skills", "projects", "certifications", "experience", "career_goal"):
                    setattr(profile, field, request.form.get(field, "").strip()[:10000])
            db.session.commit()
            if credentials_changed:
                login_user(db.session.get(User, current_user.id))
            flash("Account settings saved.", "success")
            return redirect(url_for("auth.settings"))
    return render_template("auth/settings.html", profile=current_user.profile)


@bp.post("/account/delete")
@login_required
def delete_account():
    password = request.form.get("password", "")
    confirmation = request.form.get("confirmation", "").strip()
    if not current_user.check_password(password):
        flash("Your password is incorrect; the account was not changed.", "danger")
        return redirect(url_for("auth.settings"))
    if confirmation != "DELETE":
        flash("Type DELETE exactly to confirm account anonymization.", "danger")
        return redirect(url_for("auth.settings"))

    user = db.session.get(User, current_user.id)
    if not user:
        logout_user()
        return redirect(url_for("auth.register"))
    old_email = user.email
    resume_path = user.profile.resume_path if user.profile else None
    tombstone_email = f"deleted-{user.id}-{secrets.token_hex(8)}@invalid.local"
    db.session.add(ActivityLog(
        actor_id=user.id,
        action="Account anonymized",
        detail=f"Self-service account anonymization; role={user.role}.",
    ))
    if user.profile:
        for field in ("phone", "education", "skills", "projects", "certifications", "experience", "resume_text", "career_goal"):
            setattr(user.profile, field, "")
        user.profile.resume_path = None
    SavedJob.query.filter_by(candidate_id=user.id).delete(synchronize_session=False)
    CareerRoadmapTask.query.filter_by(candidate_id=user.id).delete(synchronize_session=False)
    ChatMessage.query.filter_by(user_id=user.id).delete(synchronize_session=False)
    Notification.query.filter_by(user_id=user.id).delete(synchronize_session=False)
    related_email_logs = EmailLog.query.filter(
        or_(EmailLog.owner_id == user.id, EmailLog.recipient == old_email)
    ).all()
    for email_log in related_email_logs:
        outbox = db.session.get(EmailOutbox, email_log.id)
        if outbox:
            db.session.delete(outbox)
        if email_log.recipient.casefold() == old_email.casefold():
            email_log.recipient = tombstone_email
        email_log.owner_id = None
        email_log.reset_token_id = None
        if email_log.status == "pending":
            email_log.status = "failed"
        email_log.next_attempt_at = None
        email_log.detail = "Email payload removed during account anonymization."
    PasswordResetToken.query.filter_by(user_id=user.id).delete(synchronize_session=False)
    candidate_interview_ids = db.select(Interview.id).join(Application).where(Application.candidate_id == user.id)
    InterviewAnswer.query.filter(InterviewAnswer.interview_id.in_(candidate_interview_ids)).update(
        {InterviewAnswer.answer_text: "[Removed during account anonymization]", InterviewAnswer.feedback: ""},
        synchronize_session=False,
    )
    user.name = "Deleted account"
    user.email = tombstone_email
    user.role = "deleted"
    user.set_password(secrets.token_urlsafe(48))
    user.session_version += 1
    db.session.commit()
    logout_user()
    session.clear()
    if resume_path:
        try:
            import os
            if os.path.isfile(resume_path):
                os.remove(resume_path)
        except OSError:
            current_app.logger.exception("Could not remove resume file during account anonymization.")
    flash("Your account was anonymized. Recruitment records remain with personal details removed.", "info")
    return redirect(url_for("auth.register"))
