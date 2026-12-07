from flask import Blueprint, abort, render_template
from flask_login import current_user, login_required

from app.models import Application, Job, User

bp = Blueprint("admin", __name__)


@bp.before_request
@login_required
def require_admin():
    if current_user.role != "admin":
        abort(403)


@bp.get("/")
def dashboard():
    stats = {
        "users": User.query.filter_by(is_demo=False).count(),
        "candidates": User.query.filter_by(role="candidate", is_demo=False).count(),
        "hr_users": User.query.filter_by(role="hr", is_demo=False).count(),
        "admins": User.query.filter_by(role="admin", is_demo=False).count(),
        "jobs": Job.query.filter_by(is_demo=False).count(),
        "applications": Application.query.join(Job).filter(Job.is_demo.is_(False)).count(),
        "demo_users": User.query.filter_by(is_demo=True).count(),
        "demo_jobs": Job.query.filter_by(is_demo=True).count(),
    }
    return render_template("admin/dashboard.html", stats=stats)
