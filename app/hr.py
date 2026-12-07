from datetime import datetime, timezone
import secrets

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from app import db
from app.models import (
    ActivityLog,
    Application,
    EmailLog,
    EmailOutbox,
    Interview,
    InterviewAnswer,
    InterviewIntegrityEvent,
    Job,
    Question,
)
from app.services.emailer import (
    deliver_queued_email,
    email_logs_for_user,
    notify_user,
    queue_email,
    retry_failed_email,
    smtp_configuration_status,
    user_can_manage_email_log,
)
from app.services.matching import compare_profile_to_job

bp = Blueprint("hr", __name__)
VALID_STATUSES = {
    "Applied", "Shortlisted", "Rejected", "On hold", "Interview Round 1",
    "Interview 1 failed", "Round 2 eligible", "Interview 2 completed",
    "Interview 2 failed", "Hired",
}


def _interview_status(interview):
    if not interview.submitted:
        return "In Progress" if interview.question_ids else interview.schedule_status
    status = interview.application.status
    if status in {"Interview 1 failed", "Interview 2 failed"}:
        return "Failed"
    if (interview.round_number == 1 and status == "Round 2 eligible") or (
        interview.round_number == 2 and status == "Interview 2 completed"
    ):
        return "Passed"
    return "Completed"


@bp.before_request
@login_required
def require_hr():
    if current_user.role not in {"hr", "admin"}:
        abort(403)


@bp.get("/email")
def email_center():
    logs = email_logs_for_user(current_user)
    retryable_ids = {
        log_id for (log_id,) in db.session.query(EmailOutbox.log_id)
        .filter(EmailOutbox.log_id.in_([log.id for log in logs])).all()
    } if logs else set()
    test_nonce = session.get("email_test_nonce")
    if not test_nonce:
        test_nonce = secrets.token_urlsafe(24)
        session["email_test_nonce"] = test_nonce
    return render_template(
        "hr/email_center.html",
        smtp=smtp_configuration_status(current_app.config),
        email_logs=logs,
        retryable_ids=retryable_ids,
        test_nonce=test_nonce,
    )


@bp.post("/email/test")
def send_test_email():
    recipient = request.form.get("recipient", "").strip()
    nonce = request.form.get("test_nonce", "")
    dedupe_key = f"email-test-{current_user.id}-{nonce}" if nonce else ""
    log = EmailLog.query.filter_by(dedupe_key=dedupe_key).first() if dedupe_key else None
    duplicate = log is not None
    if not duplicate and (not nonce or nonce != session.get("email_test_nonce")):
        abort(400)
    if not log:
        log = queue_email(
            recipient,
            "HireMind AI SMTP configuration test",
            "This test confirms that HireMind AI connected to the configured SMTP server and that the server accepted this message.",
            email_type="configuration_test",
            dedupe_key=dedupe_key,
            owner_id=current_user.id,
        )
    db.session.commit()
    if not duplicate:
        log = deliver_queued_email(log.id)
    session.pop("email_test_nonce", None)
    if log.status == "sent":
        flash("Test email sent: the SMTP server accepted the message.", "success")
    elif log.status == "pending":
        flash(f"Test email pending retry: {log.detail}", "warning")
    else:
        flash(f"Test email failed: {log.detail}", "danger")
    return redirect(url_for("hr.email_center"))


@bp.post("/email/<int:email_log_id>/retry")
def retry_email(email_log_id):
    log = db.get_or_404(EmailLog, email_log_id)
    if not user_can_manage_email_log(current_user, log):
        abort(403)
    log, error = retry_failed_email(log)
    if error:
        flash(error, "warning")
    elif log.status == "sent":
        flash("Retry succeeded: the SMTP server accepted the message.", "success")
    elif log.status == "pending":
        flash(f"Retry pending: {log.detail}", "warning")
    else:
        flash(f"Retry failed: {log.detail}", "danger")
    return redirect(url_for("hr.email_center"))


@bp.get("/")
def dashboard():
    jobs = Job.query.filter_by(hr_id=current_user.id).order_by(Job.created_at.desc()).all() if current_user.role == "hr" else Job.query.all()
    job_ids = [job.id for job in jobs]
    applications = Application.query.filter(Application.job_id.in_(job_ids)).order_by(Application.created_at.desc()).all() if job_ids else []
    stats = {
        "jobs": len(jobs),
        "applications": len(applications),
        "pending": sum(app.status == "Applied" for app in applications),
        "shortlisted": sum(app.status in {"Shortlisted", "Round 2 eligible", "Interview Round 1"} for app in applications),
        "rejected": sum(app.status in {"Rejected", "Interview 1 failed", "Interview 2 failed"} for app in applications),
        "interviews": Interview.query.join(Application).filter(Application.job_id.in_(job_ids), Interview.submitted.is_(True)).count() if job_ids else 0,
    }
    return render_template("hr/dashboard.html", jobs=jobs, applications=applications, stats=stats)


@bp.get("/interviews")
def interviews_dashboard():
    query = Interview.query.join(Application).join(Job).order_by(Interview.scheduled_at.desc(), Interview.created_at.desc())
    jobs = Job.query if current_user.role == "admin" else Job.query.filter_by(hr_id=current_user.id)
    job_ids = [job.id for job in jobs.all()]
    query = query.filter(Job.id.in_(job_ids)) if job_ids else query.filter(Interview.id == -1)
    view = request.args.get("view", "all")
    if view == "upcoming":
        query = query.filter(Interview.submitted.is_(False), Interview.schedule_status == "Scheduled")
    elif view == "round1":
        query = query.filter(Interview.round_number == 1)
    elif view == "round2":
        query = query.filter(Interview.round_number == 2)
    elif view == "completed":
        query = query.filter(Interview.submitted.is_(True))
    elif view == "integrity":
        managed_application_ids = {
            application_id for (application_id,) in db.session.query(Application.id).filter(Application.job_id.in_(job_ids)).all()
        } if job_ids else set()
        integrity_logs = ActivityLog.query.filter(ActivityLog.action.like("Interview integrity:%")).all()
        integrity_application_ids = set()
        for log in integrity_logs:
            marker = "Application "
            if marker in (log.detail or ""):
                try:
                    application_id = int(log.detail.split(marker, 1)[1].split()[0])
                except (ValueError, IndexError):
                    continue
                if application_id in managed_application_ids:
                    integrity_application_ids.add(application_id)
        event_interview_ids = {
            interview_id for (interview_id,) in db.session.query(InterviewIntegrityEvent.interview_id)
            .join(Interview, Interview.id == InterviewIntegrityEvent.interview_id)
            .join(Application, Application.id == Interview.application_id)
            .filter(Application.job_id.in_(job_ids)).distinct().all()
        } if job_ids else set()
        if integrity_application_ids or event_interview_ids:
            query = query.filter(
                (Interview.application_id.in_(integrity_application_ids) if integrity_application_ids else Interview.id == -1)
                | Interview.id.in_(event_interview_ids)
            )
        else:
            query = query.filter(Interview.id == -1)
    interviews = query.all()
    pending_applications = []
    if view == "schedule" and job_ids:
        pending_applications = Application.query.filter(
            Application.job_id.in_(job_ids),
            Application.status.in_(["Applied", "Shortlisted", "Round 2 eligible"]),
        ).order_by(Application.created_at.desc()).all()
    return render_template(
        "hr/interviews.html", interviews=interviews,
        pending_applications=pending_applications, view=view, status_for=_interview_status,
    )


@bp.post("/applications/<int:application_id>/interviews/<int:round_number>/schedule")
def schedule_interview(application_id, round_number):
    application = db.get_or_404(Application, application_id)
    if application.job.hr_id != current_user.id and current_user.role != "admin":
        abort(403)
    if round_number not in {1, 2}:
        abort(404)
    eligible = (
        application.status in {"Applied", "Shortlisted", "Interview Round 1"}
        if round_number == 1
        else application.status == "Round 2 eligible"
    )
    if not eligible:
        flash(f"Application status does not allow scheduling Round {round_number}.", "warning")
        return redirect(url_for("hr.candidate_report", application_id=application.id))
    try:
        scheduled_at = datetime.fromisoformat(request.form.get("scheduled_at", "").strip())
        scheduled_at = scheduled_at.astimezone(timezone.utc)
    except ValueError:
        flash("Choose a valid interview date and time.", "danger")
        return redirect(url_for("hr.candidate_report", application_id=application.id))
    if scheduled_at <= datetime.now(timezone.utc):
        flash("Choose a future interview date and time.", "warning")
        return redirect(url_for("hr.candidate_report", application_id=application.id))

    interview = Interview.query.filter_by(application_id=application.id, round_number=round_number).first()
    if interview and interview.submitted:
        flash("A completed interview cannot be rescheduled.", "warning")
        return redirect(url_for("hr.candidate_report", application_id=application.id))
    if not interview:
        interview = Interview(application_id=application.id, round_number=round_number, question_ids=[])
        db.session.add(interview)
        db.session.flush()
    previous_schedule = interview.schedule_status == "Scheduled"
    interview.scheduled_at = scheduled_at
    interview.schedule_status = "Scheduled"
    verb = "rescheduled" if previous_schedule else "scheduled"
    body = (
        f"Hello {application.candidate.name},\n\nYour Round {round_number} interview for "
        f"{application.job.title} at {application.job.company} is {verb} for "
        f"{scheduled_at.astimezone().strftime('%A, %B %d, %Y at %I:%M %p %Z')}.\n\n"
        f"Open your interview page: {current_app.config['PUBLIC_BASE_URL'].rstrip('/')}"
        f"{url_for('interviews.interview_list', view='upcoming')}"
    )
    email_log = notify_user(
        application.candidate,
        f"Round {round_number} interview {verb}",
        body,
        dedupe_key=f"interview-schedule-{interview.id}-{scheduled_at.isoformat()}",
        email_type="interview_rescheduled" if previous_schedule else "interview_scheduled",
        owner_id=current_user.id,
    )
    db.session.add(ActivityLog(
        actor_id=current_user.id,
        action=f"Interview {verb}",
        detail=f"Application {application.id}; round={round_number}; scheduled_at={scheduled_at.isoformat()}",
    ))
    db.session.commit()
    email_log = deliver_queued_email(email_log.id)
    flash(f"Round {round_number} {verb}. Candidate email status: {email_log.status.title()}.", "success")
    return redirect(url_for("hr.candidate_report", application_id=application.id))


@bp.post("/applications/<int:application_id>/interviews/<int:round_number>/cancel")
def cancel_interview(application_id, round_number):
    application = db.get_or_404(Application, application_id)
    if application.job.hr_id != current_user.id and current_user.role != "admin":
        abort(403)
    interview = Interview.query.filter_by(application_id=application.id, round_number=round_number).first_or_404()
    if interview.submitted:
        flash("A completed interview cannot be cancelled.", "warning")
        return redirect(url_for("hr.candidate_report", application_id=application.id))
    interview.schedule_status = "Cancelled"
    scheduled_label = interview.scheduled_at.isoformat() if interview.scheduled_at else "unscheduled"
    email_log = notify_user(
        application.candidate,
        f"Round {round_number} interview cancelled",
        f"Your Round {round_number} interview for {application.job.title} at {application.job.company} has been cancelled by HR. Contact the hiring team if you have questions.",
        dedupe_key=f"interview-cancel-{interview.id}-{scheduled_label}",
        email_type="interview_cancelled",
        owner_id=current_user.id,
    )
    db.session.add(ActivityLog(
        actor_id=current_user.id,
        action="Interview cancelled",
        detail=f"Application {application.id}; round={round_number}",
    ))
    db.session.commit()
    email_log = deliver_queued_email(email_log.id)
    flash(f"Interview cancelled. Candidate email status: {email_log.status.title()}.", "info")
    return redirect(url_for("hr.candidate_report", application_id=application.id))


@bp.get("/analytics")
def analytics():
    jobs = Job.query.all() if current_user.role == "admin" else Job.query.filter_by(hr_id=current_user.id).all()
    job_ids = [job.id for job in jobs]
    applications = Application.query.filter(Application.job_id.in_(job_ids)).all() if job_ids else []
    completed = Interview.query.join(Application).filter(
        Application.job_id.in_(job_ids), Interview.submitted.is_(True)
    ).order_by(Interview.created_at.asc()).all() if job_ids else []

    status_counts = {}
    for application in applications:
        status_counts[application.status] = status_counts.get(application.status, 0) + 1
    round_counts = {
        round_number: {
            "passed": sum(interview.round_number == round_number and (interview.score or 0) >= 60 for interview in completed),
            "not_passed": sum(interview.round_number == round_number and (interview.score or 0) < 60 for interview in completed),
        }
        for round_number in (1, 2)
    }
    job_counts = [
        {"title": job.title, "applications": len(job.applications)}
        for job in jobs
    ]
    score_trend = [
        {
            "label": f"{interview.application.candidate.name} · R{interview.round_number}",
            "score": interview.score or 0,
        }
        for interview in completed[-12:]
    ]
    stats = {
        "jobs": len(jobs),
        "applications": len(applications),
        "completed_interviews": len(completed),
        "pending": status_counts.get("Applied", 0),
    }
    return render_template(
        "hr/analytics.html", stats=stats, status_counts=status_counts,
        round_counts=round_counts, job_counts=job_counts, score_trend=score_trend,
    )


@bp.get("/compare")
def compare_candidates():
    if current_user.role == "admin":
        jobs = Job.query.order_by(Job.title).all()
    else:
        jobs = Job.query.filter_by(hr_id=current_user.id).order_by(Job.title).all()
    job_id = request.args.get("job_id", type=int)
    job = next((item for item in jobs if item.id == job_id), None)
    if job_id and not job:
        abort(404)

    comparisons = []
    if job:
        for application in job.applications:
            profile = application.candidate.profile
            match = compare_profile_to_job(profile, job) if profile else {
                "score": 0, "matched_skills": [], "missing_skills": [],
            }
            round_scores = {
                interview.round_number: interview.score
                for interview in application.interviews
                if interview.submitted
            }
            comparisons.append({
                "application": application,
                "score": match["score"],
                "matched": match["matched_skills"],
                "missing": match["missing_skills"],
                "round_scores": round_scores,
            })
        comparisons.sort(key=lambda item: item["score"], reverse=True)
    return render_template("hr/compare.html", jobs=jobs, job=job, comparisons=comparisons)


@bp.route("/jobs/new", methods=["GET", "POST"])
def new_job():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        company = request.form.get("company", "").strip()
        description = request.form.get("description", "").strip()
        skills = request.form.get("required_skills", "").strip()
        if not all((title, company, description, skills)):
            flash("Title, company, description, and required skills are required.", "danger")
        else:
            job = Job(
                hr_id=current_user.id, title=title[:160], company=company[:160],
                location=request.form.get("location", "Remote").strip()[:160],
                description=description[:12000], required_skills=skills[:2000],
            )
            db.session.add(job)
            db.session.add(ActivityLog(actor_id=current_user.id, action="Created job", detail=title[:200]))
            db.session.commit()
            flash("Job opening created.", "success")
            return redirect(url_for("hr.dashboard"))
    return render_template("hr/job_form.html", job=None)


@bp.route("/jobs/<int:job_id>/edit", methods=["GET", "POST"])
def edit_job(job_id):
    job = db.get_or_404(Job, job_id)
    if job.hr_id != current_user.id and current_user.role != "admin":
        abort(403)
    if request.method == "POST":
        for field in ("title", "company", "location", "description", "required_skills"):
            setattr(job, field, request.form.get(field, "").strip())
        if not all((job.title, job.company, job.description, job.required_skills)):
            flash("Complete every required job field.", "danger")
        else:
            db.session.add(ActivityLog(actor_id=current_user.id, action="Edited job", detail=job.title[:200]))
            db.session.commit()
            flash("Job updated.", "success")
            return redirect(url_for("hr.dashboard"))
    return render_template("hr/job_form.html", job=job)


@bp.post("/jobs/<int:job_id>/delete")
def delete_job(job_id):
    job = db.get_or_404(Job, job_id)
    if job.hr_id != current_user.id and current_user.role != "admin":
        abort(403)
    if job.applications:
        flash("This job has applications and cannot be deleted. Close it by editing its description instead.", "warning")
    else:
        db.session.delete(job)
        db.session.commit()
        flash("Job deleted.", "success")
    return redirect(url_for("hr.dashboard"))


@bp.post("/applications/<int:application_id>/status")
def update_application(application_id):
    application = db.get_or_404(Application, application_id)
    if application.job.hr_id != current_user.id and current_user.role != "admin":
        abort(403)
    status = request.form.get("status", "")
    if status not in VALID_STATUSES:
        flash("Choose a valid application status.", "danger")
        return redirect(url_for("hr.dashboard"))
    if status in {"Interview 1 failed", "Round 2 eligible", "Interview 2 completed", "Interview 2 failed"}:
        flash("Record interview pass/fail decisions from the candidate's interview report.", "warning")
        return redirect(url_for("hr.dashboard"))
    remarks = request.form.get("remarks", "").strip()
    if len(remarks) > 400:
        flash("Decision remarks must be 400 characters or fewer.", "danger")
        return redirect(url_for("hr.dashboard"))
    if status in {"Rejected", "Hired"} and not remarks:
        flash("Add HR remarks for a final rejection or selection.", "warning")
        return redirect(url_for("hr.dashboard"))
    if status == application.status:
        flash("That application already has this status.", "info")
        return redirect(url_for("hr.dashboard"))
    application.status = status
    details = f"Application {application.id}: {status}"
    if remarks:
        details += f" · HR remarks: {remarks}"
    db.session.add(ActivityLog(actor_id=current_user.id, action="Changed application status", detail=details[:500]))
    message = f"Your application for {application.job.title} is now: {status}."
    if remarks:
        message += f" HR remarks: {remarks}"
    email_log = notify_user(
        application.candidate,
        "Application update",
        message,
        dedupe_key=f"application-{application.id}-{status}",
        email_type="final_selection" if status == "Hired" else (
            "final_rejection" if status == "Rejected" else "application_status"
        ),
        owner_id=current_user.id,
    )
    db.session.commit()
    email_log = deliver_queued_email(email_log.id)
    flash(f"Candidate status updated. Email status: {email_log.status.title()}.", "success")
    return redirect(url_for("hr.dashboard"))


@bp.post("/applications/<int:application_id>/interview-decision")
def interview_decision(application_id):
    application = db.get_or_404(Application, application_id)
    if application.job.hr_id != current_user.id and current_user.role != "admin":
        abort(403)
    round_number = request.form.get("round_number", type=int)
    decision = request.form.get("decision", "")
    remarks = request.form.get("remarks", "").strip()
    if round_number not in {1, 2} or decision not in {"pass", "fail", "hold"}:
        abort(400)
    if len(remarks) > 400:
        flash("Decision remarks must be 400 characters or fewer.", "danger")
        return redirect(url_for("hr.candidate_report", application_id=application.id))

    interview = Interview.query.filter_by(application_id=application.id, round_number=round_number).first()
    expected_status = "Interview Round 1" if round_number == 1 else "Interview Round 2"
    if not interview or not interview.submitted or application.status != expected_status:
        flash("This interview is not awaiting an HR decision.", "warning")
        return redirect(url_for("hr.candidate_report", application_id=application.id))

    recommendation = "pass" if (interview.score or 0) >= 60 else "fail"
    if decision != recommendation and not remarks:
        flash("A reason is required when your decision differs from the local rubric suggestion.", "warning")
        return redirect(url_for("hr.candidate_report", application_id=application.id))
    if decision == "hold" and not remarks:
        flash("Add remarks when placing an interview decision on hold.", "warning")
        return redirect(url_for("hr.candidate_report", application_id=application.id))

    target_status = {
        (1, "pass"): "Round 2 eligible",
        (1, "fail"): "Interview 1 failed",
        (1, "hold"): "On hold",
        (2, "pass"): "Interview 2 completed",
        (2, "fail"): "Interview 2 failed",
        (2, "hold"): "On hold",
    }[(round_number, decision)]
    application.status = target_status
    audit_detail = (
        f"Application {application.id}: Round {round_number}; rubric suggestion={recommendation}; "
        f"HR decision={decision}; score={interview.score or 0:.1f}/100; remarks={remarks or 'aligned with rubric suggestion'}"
    )
    db.session.add(ActivityLog(
        actor_id=current_user.id,
        action="HR interview decision",
        detail=audit_detail[:500],
    ))
    result_text = {
        "pass": "passed the HR interview review",
        "fail": "did not pass the HR interview review",
        "hold": "has been placed on hold after interview review",
    }[decision]
    candidate_email = notify_user(
        application.candidate,
        f"Round {round_number} interview decision",
        f"Hello {application.candidate.name},\n\nYour Round {round_number} interview for {application.job.title} "
        f"at {application.job.company} has been reviewed. You {result_text}. "
        + ("You are eligible for Round 2; HR will schedule it separately." if round_number == 1 and decision == "pass" else "")
        + ("The recruitment team will contact you about the next stage." if round_number == 2 and decision == "pass" else "")
        + (f"Practice feedback: {interview.feedback}" if decision == "fail" else "")
        + (f"\n\nHR feedback: {remarks}" if remarks else "")
        + "\n\nHR retains final hiring authority.",
        dedupe_key=f"interview-decision-candidate-{interview.id}-{decision}",
        email_type=f"round_{round_number}_{'pass' if decision == 'pass' else 'fail' if decision == 'fail' else 'hold'}",
        owner_id=current_user.id,
    )
    all_rounds = Interview.query.filter_by(application_id=application.id, submitted=True).order_by(Interview.round_number).all()
    combined_report = "\n\n".join(
        f"Round {item.round_number}: {item.score or 0:.1f}/100\n{item.feedback}\n"
        + "\n".join(
            f"Q: {answer.question.prompt}\nA: {answer.answer_text}\nRubric: {answer.score:.1f}/100 — {answer.feedback}"
            for answer in item.answers
        )
        for item in all_rounds
    )
    hr_email = notify_user(
        application.job.hr,
        f"Interview evaluation report: {application.job.title}",
        f"HR review recorded for {application.candidate.name}, Round {round_number}: {decision.upper()}.\n"
        f"Application status: {target_status}\nHR remarks: {remarks or 'None'}\n\n"
        f"Combined interview report:\n{combined_report}\n\nOpen report: "
        f"{current_app.config['PUBLIC_BASE_URL'].rstrip('/')}"
        f"{url_for('hr.candidate_report', application_id=application.id)}",
        dedupe_key=f"interview-decision-hr-{interview.id}-{decision}",
        email_type=f"round_{round_number}_evaluation_report",
        owner_id=current_user.id,
    )
    db.session.commit()
    candidate_email = deliver_queued_email(candidate_email.id)
    hr_email = deliver_queued_email(hr_email.id)
    flash(
        f"Round {round_number} HR decision saved. Candidate email: {candidate_email.status.title()}; "
        f"HR report email: {hr_email.status.title()}. AI scores did not make this decision.",
        "success",
    )
    return redirect(url_for("hr.candidate_report", application_id=application.id))


@bp.get("/applications/<int:application_id>")
def candidate_report(application_id):
    application = db.get_or_404(Application, application_id)
    if application.job.hr_id != current_user.id and current_user.role != "admin":
        abort(403)
    interviews = Interview.query.filter_by(application_id=application.id).order_by(Interview.round_number).all()
    integrity = ActivityLog.query.filter_by(actor_id=application.candidate_id).filter(
        ActivityLog.action.like("Interview integrity:%")
    ).order_by(ActivityLog.created_at.desc()).all()
    integrity_events = InterviewIntegrityEvent.query.join(Interview).filter(
        Interview.application_id == application.id
    ).order_by(InterviewIntegrityEvent.occurred_at.asc(), InterviewIntegrityEvent.id.asc()).all()
    decisions = ActivityLog.query.filter_by(action="HR interview decision").filter(
        ActivityLog.detail.like(f"Application {application.id}:%")
    ).order_by(ActivityLog.created_at.desc()).all()
    email_logs = EmailLog.query.filter(EmailLog.recipient.in_({
        application.candidate.email, application.job.hr.email
    })).order_by(EmailLog.created_at.desc()).limit(20).all()
    return render_template(
        "hr/report.html", application=application, interviews=interviews,
        integrity=integrity, integrity_events=integrity_events,
        decisions=decisions, email_logs=email_logs,
    )


@bp.post("/interviews/<int:interview_id>/review-notes")
def update_interview_review_notes(interview_id):
    interview = db.get_or_404(Interview, interview_id)
    if interview.application.job.hr_id != current_user.id and current_user.role != "admin":
        abort(403)
    notes = request.form.get("review_notes", "").strip()
    if len(notes) > 2000:
        flash("Interview review notes must be 2,000 characters or fewer.", "danger")
        return redirect(url_for("hr.candidate_report", application_id=interview.application_id))
    interview.review_notes = notes
    db.session.add(ActivityLog(
        actor_id=current_user.id,
        action="Interview integrity review note updated",
        detail=f"Interview {interview.id} review notes updated.",
    ))
    db.session.commit()
    flash("HR interview review notes saved.", "success")
    return redirect(url_for("hr.candidate_report", application_id=interview.application_id))


@bp.get("/questions")
def questions():
    return render_template("hr/questions.html", questions=Question.query.order_by(Question.role, Question.topic).all())


@bp.post("/questions")
def add_question():
    prompt = request.form.get("prompt", "").strip()
    role = request.form.get("role", "General").strip()
    topic = request.form.get("topic", "Technical").strip()
    difficulty = request.form.get("difficulty", "Medium")
    if not prompt or len(prompt) > 700 or difficulty not in {"Easy", "Medium", "Hard"}:
        flash("Enter a question of at most 700 characters and choose a valid difficulty.", "danger")
    elif Question.query.filter_by(prompt=prompt).first():
        flash("That question already exists.", "warning")
    else:
        db.session.add(Question(role=role[:100], topic=topic[:100], difficulty=difficulty, prompt=prompt[:700]))
        db.session.commit()
        flash("Question added to the bank.", "success")
    return redirect(url_for("hr.questions"))


@bp.post("/questions/<int:question_id>/delete")
def delete_question(question_id):
    question = db.get_or_404(Question, question_id)
    if InterviewAnswer.query.filter_by(question_id=question_id).first() or any(
        question_id in (interview.question_ids or []) for interview in Interview.query.all()
    ):
        flash("This question is part of an interview record and cannot be deleted.", "warning")
    else:
        db.session.delete(question)
        db.session.commit()
        flash("Question deleted.", "success")
    return redirect(url_for("hr.questions"))


@bp.route("/questions/<int:question_id>/edit", methods=["GET", "POST"])
def edit_question(question_id):
    question = db.get_or_404(Question, question_id)
    if request.method == "POST":
        prompt = request.form.get("prompt", "").strip()
        difficulty = request.form.get("difficulty", "")
        duplicate = Question.query.filter(Question.prompt == prompt, Question.id != question.id).first()
        if not prompt or len(prompt) > 700 or difficulty not in {"Easy", "Medium", "Hard"}:
            flash("Enter a question of at most 700 characters and choose a valid difficulty.", "danger")
        elif duplicate:
            flash("Another question already has that wording.", "warning")
        else:
            question.prompt = prompt
            question.role = request.form.get("role", "General").strip()[:100]
            question.topic = request.form.get("topic", "Technical").strip()[:100]
            question.difficulty = difficulty
            db.session.commit()
            flash("Question updated.", "success")
            return redirect(url_for("hr.questions"))
    return render_template("hr/question_edit.html", question=question)
