import random
from datetime import datetime, timezone

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db
from app.models import (
    Application,
    Interview,
    InterviewAnswer,
    InterviewConsent,
    InterviewIntegrityEvent,
    Question,
    utcnow,
)
from app.services.emailer import deliver_queued_email, notify_user
from app.services.evaluation import evaluate_answer

bp = Blueprint("interviews", __name__)
CONSENT_VERSION = "2026-01"
BROWSER_EVENTS = {
    "tab-hidden", "tab-visible", "window-blur", "window-focus",
    "copy", "paste", "fullscreen-exit",
}
DEVICE_EVENTS = {
    "camera-connected", "camera-disabled", "camera-ended", "camera-error",
    "microphone-connected", "microphone-disabled", "microphone-ended", "microphone-error",
    "screen-share-started", "screen-share-ended", "screen-share-error",
}


def _authorized_application(application_id):
    application = db.get_or_404(Application, application_id)
    if current_user.role != "candidate" or application.candidate_id != current_user.id:
        abort(403)
    return application


def _status(interview):
    if interview.schedule_status == "Cancelled" and not interview.submitted:
        return "Cancelled"
    if not interview.submitted:
        if interview.schedule_status == "Scheduled":
            return "In Progress" if interview.question_ids else "Scheduled"
        return "Pending"
    application_status = interview.application.status
    if application_status in {"Interview 1 failed", "Interview 2 failed"}:
        return "Failed"
    if application_status == "Round 2 eligible" and interview.round_number == 1:
        return "Passed"
    if application_status == "Interview 2 completed" and interview.round_number == 2:
        return "Passed"
    return "Completed"


@bp.get("/")
@login_required
def interview_list():
    if current_user.role != "candidate":
        abort(403)
    applications = Application.query.filter_by(candidate_id=current_user.id).all()
    interviews = sorted(
        [interview for application in applications for interview in application.interviews],
        key=lambda item: (item.scheduled_at or item.created_at, item.round_number),
        reverse=True,
    )
    view = request.args.get("view", "all")
    if view == "upcoming":
        interviews = [item for item in interviews if _status(item) == "Scheduled"]
    elif view == "completed":
        interviews = [item for item in interviews if item.submitted]
    round_number = request.args.get("round", type=int)
    if round_number in {1, 2}:
        interviews = [item for item in interviews if item.round_number == round_number]
    return render_template("interviews/list.html", interviews=interviews, status_for=_status, view=view)


@bp.route("/<int:application_id>/<int:round_number>", methods=["GET", "POST"])
@login_required
def take_interview(application_id, round_number):
    application = _authorized_application(application_id)
    if round_number not in {1, 2}:
        abort(404)
    interview = Interview.query.filter_by(application_id=application.id, round_number=round_number).first()
    if not interview:
        flash("An HR team member must schedule this interview before you can start it.", "info")
        return redirect(url_for("main.dashboard"))
    if interview.submitted:
        return render_template("interviews/result.html", interview=interview)
    eligible = (
        application.status in {"Applied", "Shortlisted", "Interview Round 1"}
        if round_number == 1
        else application.status in {"Round 2 eligible", "Interview Round 2"}
    )
    if not eligible:
        flash(f"Round {round_number} is not available for your current application status.", "warning")
        return redirect(url_for("main.dashboard"))
    if interview.schedule_status != "Scheduled" or not interview.scheduled_at:
        flash("This interview is not currently scheduled.", "warning")
        return redirect(url_for("interviews.interview_list"))
    scheduled_at = interview.scheduled_at
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
    if scheduled_at > datetime.now(timezone.utc):
        flash(f"Your interview is scheduled for {scheduled_at.astimezone().strftime('%b %d, %Y at %I:%M %p')}.", "info")
        return redirect(url_for("interviews.interview_list"))
    if request.method == "POST" and not interview.consent:
        abort(403)
    if request.method == "GET" and not interview.consent:
        return render_template(
            "interviews/take.html", application=application, interview=interview,
            questions=[], consent_pending=True,
        )
    if not interview.question_ids:
        excluded = set()
        if round_number == 2:
            first = Interview.query.filter_by(application_id=application.id, round_number=1).first()
            excluded = set(first.question_ids or []) if first else set()
        role = application.job.title
        candidates = [
            question for question in Question.query.all()
            if question.id not in excluded and question.role in {role, "General"}
        ]
        if len(candidates) < 5:
            more = [question for question in Question.query.all() if question.id not in excluded]
            candidates = list({question.id: question for question in candidates + more}.values())
        if len(candidates) < 5:
            flash("The question bank needs at least five available questions. Ask HR to add questions.", "danger")
            return redirect(url_for("interviews.interview_list"))
        selected = random.sample(candidates, min(6, len(candidates)))
        interview.question_ids = [question.id for question in selected]
        db.session.commit()
    questions = [db.session.get(Question, question_id) for question_id in interview.question_ids]
    if request.method == "POST":
        total, answer_count = 0, 0
        for question in questions:
            answer_text = request.form.get(f"answer_{question.id}", "").strip()[:12000]
            score, feedback = evaluate_answer(answer_text)
            total += score
            answer_count += 1
            db.session.add(InterviewAnswer(
                interview_id=interview.id, question_id=question.id, answer_text=answer_text, score=score, feedback=feedback
            ))
        interview.score = round(total / max(answer_count, 1), 1)
        interview.feedback = "Local rubric-based feedback, not an AI or validated hiring decision. " + (
            "Overall answers were sufficiently developed; HR retains final decision authority."
            if interview.score >= 60 else "Add more detail, reasoning, and concrete examples to strengthen answers."
        )
        interview.submitted = True
        application.status = "Interview Round 1" if round_number == 1 else "Interview Round 2"
        subject = f"Interview Round {round_number} submitted for HR review"
        body = (
            f"Your Round {round_number} answers were saved. The local practice rubric score is "
            f"{interview.score}/100; this score is advisory and does not determine the outcome. "
            "A hiring team member will review your interview and update your application."
        )
        candidate_email = notify_user(
            application.candidate, subject, body,
            dedupe_key=f"interview-submitted-{interview.id}",
            email_type="interview_submission",
            owner_id=application.job.hr_id,
        )
        hr_email = notify_user(
            application.job.hr,
            f"Candidate interview report: {application.job.title}",
            f"{application.candidate.name} completed Round {round_number} with a local rubric score of {interview.score}/100. "
            f"Feedback: {interview.feedback}\n\nReview answers and record the final decision here: "
            f"{current_app.config['PUBLIC_BASE_URL'].rstrip('/')}{url_for('hr.candidate_report', application_id=application.id)}",
            dedupe_key=f"interview-report-{interview.id}",
            email_type="interview_evaluation_report",
            owner_id=application.job.hr_id,
        )
        db.session.commit()
        deliver_queued_email(candidate_email.id)
        deliver_queued_email(hr_email.id)
        flash("Interview responses saved and evaluation generated.", "success")
        return redirect(url_for("interviews.take_interview", application_id=application.id, round_number=round_number))
    return render_template(
        "interviews/take.html", application=application, interview=interview,
        questions=questions, consent_pending=False,
    )


@bp.post("/<int:interview_id>/consent")
@login_required
def record_interview_consent(interview_id):
    interview = db.get_or_404(Interview, interview_id)
    if current_user.role != "candidate" or interview.application.candidate_id != current_user.id:
        abort(403)
    if interview.submitted:
        abort(409)
    if interview.schedule_status != "Scheduled" or not interview.scheduled_at:
        abort(409)
    scheduled_at = interview.scheduled_at
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
    if scheduled_at > datetime.now(timezone.utc):
        abort(409)
    if request.form.get("consent_submitted") != "1":
        abort(400)
    consent = InterviewConsent.query.filter_by(
        interview_id=interview.id,
        candidate_id=current_user.id,
    ).first()
    if not consent:
        consent = InterviewConsent(
            interview_id=interview.id,
            candidate_id=current_user.id,
            consent_version=CONSENT_VERSION,
        )
        db.session.add(consent)
    consent.browser_monitoring = request.form.get("browser_monitoring") == "yes"
    consent.device_status_monitoring = request.form.get("device_status_monitoring") == "yes"
    consent.consent_version = CONSENT_VERSION
    consent.decided_at = utcnow()
    db.session.commit()
    flash(
        "Your monitoring choices were saved. You can continue without optional integrity monitoring.",
        "success",
    )
    return redirect(url_for(
        "interviews.take_interview",
        application_id=interview.application_id,
        round_number=interview.round_number,
    ))


def _record_integrity_event(interview, event_type, duration_ms):
    if event_type in BROWSER_EVENTS:
        category = "browser"
        consented = interview.consent and interview.consent.browser_monitoring
    elif event_type in DEVICE_EVENTS:
        category = "technical"
        consented = interview.consent and interview.consent.device_status_monitoring
    else:
        abort(400)
    if not consented:
        abort(403)
    if interview.submitted:
        abort(409)
    if interview.schedule_status != "Scheduled" or not interview.scheduled_at:
        abort(409)
    scheduled_at = interview.scheduled_at
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
    if scheduled_at > datetime.now(timezone.utc):
        abort(409)
    if interview.round_number == 1:
        eligible = interview.application.status in {"Applied", "Shortlisted", "Interview Round 1"}
    else:
        eligible = interview.application.status in {"Round 2 eligible", "Interview Round 2"}
    if not eligible:
        abort(409)
    db.session.add(InterviewIntegrityEvent(
        interview_id=interview.id,
        candidate_id=current_user.id,
        event_type=event_type,
        category=category,
        occurred_at=utcnow(),
        duration_ms=duration_ms,
    ))
    db.session.commit()
    return {"saved": True}, 201


@bp.post("/events")
@login_required
def interview_event():
    if current_user.role != "candidate":
        abort(403)
    interview_id = request.form.get("interview_id", type=int)
    interview = db.get_or_404(Interview, interview_id)
    if interview.application.candidate_id != current_user.id:
        abort(403)
    event_type = request.form.get("event", "").strip()
    duration_ms = request.form.get("duration_ms", default="0")
    try:
        duration_ms = int(duration_ms)
    except (TypeError, ValueError):
        abort(400)
    if not 0 <= duration_ms <= 3_600_000:
        abort(400)
    return _record_integrity_event(interview, event_type, duration_ms)


@bp.post("/integrity")
@login_required
def integrity_event():
    if current_user.role != "candidate":
        abort(403)
    event = request.form.get("event", "").strip()
    application_id = request.form.get("application_id", type=int)
    application = _authorized_application(application_id)
    interview = Interview.query.filter_by(
        application_id=application.id,
        submitted=False,
    ).order_by(Interview.round_number).first()
    if not interview:
        abort(404)
    legacy_events = {
        "tab-hidden": "tab-hidden",
        "window-blur": "window-blur",
        "copy": "copy",
        "paste": "paste",
        "fullscreen-exit": "fullscreen-exit",
        "camera-ended": "camera-ended",
        "microphone-ended": "microphone-ended",
    }
    if event not in legacy_events:
        abort(400)
    result, status = _record_integrity_event(interview, legacy_events[event], 0)
    return result, status
