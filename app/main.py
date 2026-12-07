import os
from pathlib import Path
from uuid import uuid4

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_, text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.utils import secure_filename

from app import db
from app.models import Application, CareerRoadmapTask, CandidateProfile, Job, Notification, SavedJob, User, utcnow
from app.services.matching import compare_profile_to_job
from app.services.resume_parser import parse_resume
from app.services.emailer import deliver_queued_email, notify_user

bp = Blueprint("main", __name__)
ALLOWED_EXTENSIONS = {".pdf", ".docx"}


@bp.get("/")
def index():
    query = request.args.get("q", "").strip()[:100]
    jobs_query = Job.query.order_by(Job.created_at.desc())
    if query:
        pattern = f"%{query}%"
        jobs_query = jobs_query.filter(or_(Job.title.ilike(pattern), Job.company.ilike(pattern), Job.location.ilike(pattern), Job.required_skills.ilike(pattern)))
    jobs = jobs_query.limit(30).all()
    stats = {
        "open_roles": Job.query.filter_by(is_demo=False).count(),
        "candidate_count": User.query.filter_by(role="candidate", is_demo=False).count(),
        "hr_count": User.query.filter_by(role="hr", is_demo=False).count(),
    }
    return render_template("index.html", jobs=jobs, query=query, stats=stats)


@bp.get("/jobs")
def jobs():
    query = request.args.get("q", "").strip()[:100]
    location = request.args.get("location", "").strip()[:100]
    sort = request.args.get("sort", "recent")
    statement = Job.query.order_by(Job.created_at.desc())
    if query:
        pattern = f"%{query}%"
        statement = statement.filter(or_(
            Job.title.ilike(pattern), Job.company.ilike(pattern),
            Job.required_skills.ilike(pattern), Job.description.ilike(pattern),
        ))
    if location:
        statement = statement.filter(Job.location.ilike(f"%{location}%"))
    openings = statement.limit(100).all()

    scores = {}
    applied_ids = set()
    saved_ids = set()
    if current_user.is_authenticated and current_user.role == "candidate":
        if current_user.profile:
            scores = {job.id: compare_profile_to_job(current_user.profile, job) for job in openings}
        applied_ids = {
            application.job_id
            for application in Application.query.filter_by(candidate_id=current_user.id).all()
        }
        saved_ids = {
            saved.job_id for saved in SavedJob.query.filter_by(candidate_id=current_user.id).all()
        }
        if sort == "match":
            openings.sort(key=lambda job: scores.get(job.id, {}).get("score", 0), reverse=True)

    return render_template(
        "jobs/list.html", jobs=openings, query=query, location=location,
        sort=sort, scores=scores, applied_ids=applied_ids, saved_ids=saved_ids,
    )


@bp.get("/dashboard")
@login_required
def dashboard():
    if current_user.role == "hr":
        return redirect(url_for("hr.dashboard"))
    if current_user.role == "admin":
        return redirect(url_for("admin.dashboard"))
    profile = current_user.profile
    jobs = Job.query.order_by(Job.created_at.desc()).all()
    matches = sorted(((compare_profile_to_job(profile, job), job) for job in jobs), key=lambda item: item[0]["score"], reverse=True)
    applications = Application.query.filter_by(candidate_id=current_user.id).order_by(Application.created_at.desc()).all()
    interviews = [
        interview
        for application in applications
        for interview in application.interviews
        if interview.submitted
    ]
    saved = SavedJob.query.filter_by(candidate_id=current_user.id).all()
    saved_jobs = [db.session.get(Job, item.job_id) for item in saved]
    notices = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(5).all()
    return render_template(
        "candidate/dashboard.html",
        profile=profile,
        matches=matches[:5],
        applications=applications,
        interviews=interviews,
        saved=saved,
        saved_jobs=saved_jobs,
        notices=notices,
    )


@bp.get("/skill-gap")
@login_required
def skill_gap():
    if current_user.role != "candidate":
        abort(403)
    jobs = Job.query.order_by(Job.title).all()
    job_id = request.values.get("job_id", type=int)
    job = db.get_or_404(Job, job_id) if job_id else None
    result = compare_profile_to_job(current_user.profile, job) if job and current_user.profile else None
    return render_template("candidate/skill_gap.html", jobs=jobs, job=job, result=result)


@bp.get("/resume-analysis")
@login_required
def resume_analysis():
    if current_user.role != "candidate":
        abort(403)
    profile = current_user.profile
    jobs = Job.query.order_by(Job.title).all()
    job_id = request.args.get("job_id", type=int)
    job = db.get_or_404(Job, job_id) if job_id else None
    result = compare_profile_to_job(profile, job) if profile and job else None
    suggestions = []
    if result:
        if result["missing_skills"]:
            suggestions.append(f"Build evidence for {', '.join(result['missing_skills'][:3])} through a small project or coursework.")
        if not profile.resume_text:
            suggestions.append("Upload a current PDF or DOCX resume so the analysis can use resume text as well as profile fields.")
        if not profile.projects:
            suggestions.append("Add one or two projects with your contribution, tools used, and a measurable outcome.")
        if not suggestions:
            suggestions.append("Keep your resume concise and add concrete outcomes for the skills that match this role.")
    return render_template(
        "candidate/resume_analysis.html", profile=profile, jobs=jobs,
        job=job, result=result, suggestions=suggestions,
    )


@bp.route("/career-guidance", methods=["GET", "POST"])
@login_required
def career_guidance():
    if current_user.role != "candidate":
        abort(403)
    profile = current_user.profile
    if not profile:
        profile = CandidateProfile(user=current_user)
        db.session.add(profile)
        db.session.commit()
    if request.method == "POST":
        goal = request.form.get("career_goal", "").strip()
        if not goal or len(goal) > 200:
            flash("Enter a career goal of 1–200 characters.", "warning")
        else:
            profile.career_goal = goal
            db.session.commit()
            flash("Career goal saved. Your roadmap has been refreshed.", "success")
            return redirect(url_for("main.career_guidance"))

    from app.services.career_guidance import build_career_plan
    plan = build_career_plan(profile, Job.query.order_by(Job.created_at.desc()).all())
    task_ids = {task["id"] for task in plan["tasks"]}
    completed_ids = {
        row.task_key for row in CareerRoadmapTask.query.filter_by(
            candidate_id=current_user.id,
            roadmap_key=plan["roadmap_key"],
        ).filter(CareerRoadmapTask.completed_at.is_not(None)).all()
    } & task_ids
    plan["completed_task_ids"] = completed_ids
    plan["progress"] = {
        "completed": len(completed_ids),
        "total": len(task_ids),
        "percentage": round(100 * len(completed_ids) / len(task_ids)) if task_ids else 0,
    }
    plan["next_action"] = next(
        (task["title"] for task in plan["tasks"] if task["id"] not in completed_ids),
        "All roadmap tasks are complete. Review your resume and apply to suitable roles.",
    )
    return render_template("candidate/career_guidance.html", profile=profile, plan=plan)


@bp.post("/career-guidance/tasks/<path:task_id>")
@login_required
def update_career_task(task_id):
    if current_user.role != "candidate":
        abort(403)
    profile = current_user.profile
    if not profile:
        abort(404)
    from app.services.career_guidance import build_career_plan
    plan = build_career_plan(profile, Job.query.order_by(Job.created_at.desc()).all())
    valid_task_ids = {task["id"] for task in plan["tasks"]}
    if task_id not in valid_task_ids:
        abort(404)
    action = request.form.get("action", "")
    if action not in {"complete", "pending"}:
        abort(400)
    task = CareerRoadmapTask.query.filter_by(
        candidate_id=current_user.id,
        roadmap_key=plan["roadmap_key"],
        task_key=task_id,
    ).first()
    if action == "complete":
        if not task:
            task = CareerRoadmapTask(
                candidate_id=current_user.id,
                roadmap_key=plan["roadmap_key"],
                task_key=task_id,
                completed_at=utcnow(),
            )
            db.session.add(task)
        else:
            task.completed_at = utcnow()
    elif task:
        db.session.delete(task)
    db.session.commit()
    return redirect(url_for("main.career_guidance"))


@bp.post("/profile")
@login_required
def update_profile():
    if current_user.role != "candidate":
        abort(403)
    profile = current_user.profile
    if not profile:
        profile = CandidateProfile(user=current_user)
        db.session.add(profile)
    current_user.name = request.form.get("name", "").strip()[:120] or current_user.name
    for field in ("phone", "education", "skills", "projects", "certifications", "experience", "career_goal"):
        setattr(profile, field, request.form.get(field, "").strip()[:10000])
    db.session.commit()
    flash("Profile updated.", "success")
    return redirect(url_for("main.dashboard"))


@bp.post("/resume")
@login_required
def upload_resume():
    if current_user.role != "candidate":
        abort(403)
    upload = request.files.get("resume")
    if not upload or not upload.filename:
        flash("Choose a PDF or DOCX resume to upload.", "warning")
        return redirect(url_for("main.dashboard"))
    suffix = Path(upload.filename).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        flash("Only PDF and DOCX resumes are accepted.", "danger")
        return redirect(url_for("main.dashboard"))
    destination = os.path.join(current_app.config["UPLOAD_FOLDER"], f"{uuid4().hex}{suffix}")
    previous_path = current_user.profile.resume_path if current_user.profile else None
    try:
        upload.save(destination)
        extracted = parse_resume(destination)
    except (ValueError, OSError) as exc:
        if os.path.exists(destination):
            os.remove(destination)
        flash(f"Resume could not be parsed: {exc}", "danger")
        return redirect(url_for("main.dashboard"))
    profile = current_user.profile
    if not profile:
        profile = CandidateProfile(user=current_user)
        db.session.add(profile)
    profile.resume_path = destination
    profile.resume_text = extracted["text"]
    profile.skills = extracted["skills"] or profile.skills
    profile.education = extracted["education"] or profile.education
    profile.projects = extracted["projects"] or profile.projects
    profile.experience = extracted["experience"] or profile.experience
    profile.phone = extracted["phone"] or profile.phone
    if extracted["name"]:
        current_user.name = extracted["name"]
    if extracted["email"] and extracted["email"].lower() != current_user.email:
        flash(f"Parsed resume email: {extracted['email']}. Update your account email separately if needed.", "info")
    db.session.commit()
    if previous_path and previous_path != destination and os.path.isfile(previous_path):
        try:
            os.remove(previous_path)
        except OSError as exc:
            current_app.logger.warning("Could not remove replaced resume file %s: %s", previous_path, exc)
    flash("Resume parsed. Please review and correct the extracted profile fields below.", "success")
    return redirect(url_for("main.dashboard"))


@bp.get("/jobs/<int:job_id>")
def job_detail(job_id):
    job = db.get_or_404(Job, job_id)
    score = None
    if current_user.is_authenticated and current_user.role == "candidate" and current_user.profile:
        score = compare_profile_to_job(current_user.profile, job)
    applied = False
    saved = False
    if current_user.is_authenticated and current_user.role == "candidate":
        applied = Application.query.filter_by(candidate_id=current_user.id, job_id=job_id).first() is not None
        saved = SavedJob.query.filter_by(candidate_id=current_user.id, job_id=job_id).first() is not None
    return render_template("jobs/detail.html", job=job, score=score, applied=applied, saved=saved)


@bp.post("/jobs/<int:job_id>/apply")
@login_required
def apply_job(job_id):
    if current_user.role != "candidate":
        abort(403)
    job = db.get_or_404(Job, job_id)
    existing = Application.query.filter_by(candidate_id=current_user.id, job_id=job.id).first()
    if existing:
        flash("You have already applied for this job.", "info")
    else:
        score = compare_profile_to_job(current_user.profile, job)["score"] if current_user.profile else 0
        application = Application(candidate_id=current_user.id, job_id=job.id, match_score=score)
        db.session.add(application)
        db.session.flush()
        candidate_email = notify_user(
            current_user,
            f"Application received: {job.title}",
            f"Hello {current_user.name},\n\nYour application for {job.title} at {job.company} has been received. "
            "You can track its status in your HireMind dashboard.",
            dedupe_key=f"application-received-candidate-{application.id}",
            email_type="job_application_confirmation",
            owner_id=job.hr_id,
        )
        hr_email = notify_user(
            job.hr,
            f"New application: {job.title}",
            f"{current_user.name} applied for {job.title} at {job.company}. Review the application in your HR dashboard.",
            dedupe_key=f"application-received-hr-{application.id}",
            email_type="hr_new_application",
            owner_id=job.hr_id,
        )
        db.session.commit()
        candidate_email = deliver_queued_email(candidate_email.id)
        hr_email = deliver_queued_email(hr_email.id)
        flash(
            "Application submitted. Track its status from your dashboard. "
            f"Email statuses — candidate: {candidate_email.status.title()}, HR: {hr_email.status.title()}.",
            "success",
        )
    return redirect(url_for("main.job_detail", job_id=job.id))


@bp.post("/jobs/<int:job_id>/save")
@login_required
def save_job(job_id):
    if current_user.role != "candidate":
        abort(403)
    db.get_or_404(Job, job_id)
    saved = SavedJob.query.filter_by(candidate_id=current_user.id, job_id=job_id).first()
    if saved:
        db.session.delete(saved)
        flash("Job removed from saved jobs.", "info")
    else:
        db.session.add(SavedJob(candidate_id=current_user.id, job_id=job_id))
        flash("Job saved.", "success")
    db.session.commit()
    return redirect(url_for("main.job_detail", job_id=job_id))


@bp.get("/resume/<int:candidate_id>")
@login_required
def download_resume(candidate_id):
    candidate = db.get_or_404(User, candidate_id)
    if current_user.id != candidate.id:
        if current_user.role not in {"hr", "admin"} or (
            current_user.role != "admin" and not Application.query.join(Job).filter(
                Application.candidate_id == candidate.id, Job.hr_id == current_user.id
            ).first()
        ):
            abort(403)
    profile = candidate.profile
    if not profile or not profile.resume_path or not os.path.isfile(profile.resume_path):
        abort(404)
    return send_file(profile.resume_path, as_attachment=True, download_name=secure_filename(f"{candidate.name}-resume{Path(profile.resume_path).suffix}"))


@bp.post("/notifications/<int:notification_id>/read")
@login_required
def read_notification(notification_id):
    notification = db.get_or_404(Notification, notification_id)
    if notification.user_id != current_user.id:
        abort(403)
    notification.read = True
    db.session.commit()
    return redirect(url_for("main.dashboard"))


@bp.get("/health")
def health():
    try:
        db.session.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error("Database health check failed: %s", type(error).__name__)
        return {"status": "unavailable"}, 503
    return {"status": "ok", "database": db.engine.url.get_backend_name()}
