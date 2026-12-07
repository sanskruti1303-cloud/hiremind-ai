import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import click
from dotenv import load_dotenv
from flask import Flask, request

from app.database import engine_options, normalize_database_url
from app.extensions import csrf, db, login_manager, migrate

load_dotenv()


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    instance_path = Path(app.instance_path)
    instance_path.mkdir(parents=True, exist_ok=True)
    uploads = Path(os.getenv("UPLOAD_FOLDER", str(instance_path / "uploads")))
    if not uploads.is_absolute():
        uploads = Path(app.root_path).parent / uploads
    uploads.mkdir(parents=True, exist_ok=True)

    production = os.getenv("FLASK_ENV") == "production"
    database_url, database_tls_required = normalize_database_url(os.getenv("DATABASE_URL"))
    if production and not database_url:
        raise RuntimeError("Set DATABASE_URL to a persistent MySQL database before running in production.")
    if production and not database_url.startswith("mysql+pymysql://"):
        raise RuntimeError("Production DATABASE_URL must use a MySQL driver (mysql:// or mysql+pymysql://).")

    app.config.from_mapping(
        SECRET_KEY=os.getenv("SECRET_KEY", "local-development-key-change-before-deploying"),
        SQLALCHEMY_DATABASE_URI=database_url or f"sqlite:///{instance_path / 'hiremind.sqlite3'}",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS=engine_options(database_url, database_tls_required, os.environ),
        MAX_CONTENT_LENGTH=int(os.getenv("MAX_CONTENT_LENGTH", 10 * 1024 * 1024)),
        UPLOAD_FOLDER=str(uploads),
        DEBUG=os.getenv("FLASK_DEBUG", "0") == "1",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "0") == "1",
        SMTP_HOST=os.getenv("SMTP_HOST", ""),
        SMTP_PORT=int(os.getenv("SMTP_PORT", "587")),
        SMTP_USERNAME=os.getenv("SMTP_USERNAME", ""),
        SMTP_PASSWORD=os.getenv("SMTP_PASSWORD", ""),
        SMTP_FROM=os.getenv("SMTP_FROM", ""),
        SMTP_USE_TLS=os.getenv("SMTP_USE_TLS", "true").lower() == "true",
        SMTP_USE_SSL=os.getenv("SMTP_USE_SSL", "false").lower() == "true",
        SMTP_TIMEOUT=float(os.getenv("SMTP_TIMEOUT", "15")),
        EMAIL_TRANSPORT=os.getenv("EMAIL_TRANSPORT", "").strip().lower(),
        RESEND_API_KEY=os.getenv("RESEND_API_KEY", ""),
        RESEND_FROM=os.getenv("RESEND_FROM", ""),
        PUBLIC_BASE_URL=os.getenv("PUBLIC_BASE_URL", f"http://127.0.0.1:{os.getenv('PORT', '5000')}"),
        INTEGRITY_EVENT_RETENTION_DAYS=int(os.getenv("INTEGRITY_EVENT_RETENTION_DAYS", "180")),
        AUTO_CREATE_DB=os.getenv("AUTO_CREATE_DB", "0" if production else "1").lower() in {"1", "true", "yes"},
    )
    if test_config:
        app.config.update(test_config)
        if app.config.get("UPLOAD_FOLDER"):
            Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    if app.config["INTEGRITY_EVENT_RETENTION_DAYS"] < 1:
        raise RuntimeError("INTEGRITY_EVENT_RETENTION_DAYS must be a positive number.")
    if production and app.config["SECRET_KEY"] == "local-development-key-change-before-deploying":
        raise RuntimeError("Set a unique SECRET_KEY before running in production.")

    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "warning"
    csrf.init_app(app)

    from app.models import User

    @login_manager.user_loader
    def load_user(user_id):
        try:
            user_id_value, session_version_value = user_id.split(":", 1)
            user = db.session.get(User, int(user_id_value))
            session_version = int(session_version_value)
        except (TypeError, ValueError):
            return None
        if not user or user.session_version != session_version:
            return None
        return user

    from app.auth import bp as auth_bp
    from app.main import bp as main_bp
    from app.hr import bp as hr_bp
    from app.admin import bp as admin_bp
    from app.interviews import bp as interview_bp
    from app.chat import bp as chat_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(hr_bp, url_prefix="/hr")
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(interview_bp, url_prefix="/interviews")
    app.register_blueprint(chat_bp, url_prefix="/chat")

    @app.after_request
    def set_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        if request.endpoint == "auth.reset_password":
            response.headers["Cache-Control"] = "no-store"
        return response

    if app.config["AUTO_CREATE_DB"]:
        with app.app_context():
            db.create_all()
            from app.seed import seed_questions
            seed_questions()

    register_commands(app)
    return app


def register_commands(app):
    @app.cli.command("seed-demo")
    def seed_demo_command():
        """Create a separate, editable set of sample candidates, jobs and applications."""
        from app.seed import seed_demo
        seed_demo()
        click.echo("Demo data is ready. Candidate login: candidate1@example.com / DemoPass123!")
        click.echo("HR login: hr@example.com / DemoPass123!")

    @app.cli.command("reset-demo")
    def reset_demo_command():
        """Delete demo accounts and their dependent demo records only."""
        from app.seed import reset_demo
        reset_demo()
        click.echo("Demo records have been removed.")

    @app.cli.command("seed-questions")
    def seed_questions_command():
        """Insert the built-in interview questions if they are missing."""
        from app.seed import seed_questions
        seed_questions()
        click.echo("Interview question bank is ready.")

    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.option("--name", prompt=True)
    def create_admin_command(email, name):
        """Create an administrator account without permitting public admin registration."""
        from app.models import User
        from werkzeug.security import generate_password_hash

        email = email.strip().lower()
        if User.query.filter_by(email=email).first():
            raise click.ClickException("An account already uses that email.")
        password = click.prompt("Password", hide_input=True, confirmation_prompt=True)
        if len(password) < 12:
            raise click.ClickException("Admin passwords must contain at least 12 characters.")
        user = User(name=name.strip(), email=email, role="admin", password_hash=generate_password_hash(password))
        db.session.add(user)
        db.session.commit()
        click.echo("Administrator account created.")

    @app.cli.command("cleanup-interview-integrity-events")
    @click.option("--dry-run", is_flag=True, help="Report eligible events without deleting them.")
    def cleanup_interview_integrity_events_command(dry_run):
        """Remove structured interview review events older than the configured retention period."""
        from app.models import InterviewIntegrityEvent, utcnow

        cutoff = utcnow() - timedelta(days=app.config["INTEGRITY_EVENT_RETENTION_DAYS"])
        eligible = InterviewIntegrityEvent.query.filter(InterviewIntegrityEvent.occurred_at < cutoff)
        count = eligible.count()
        if not dry_run:
            eligible.delete(synchronize_session=False)
            db.session.commit()
        click.echo(
            f"{count} integrity event(s) {'would be removed' if dry_run else 'removed'} "
            f"using a {app.config['INTEGRITY_EVENT_RETENTION_DAYS']}-day retention period."
        )

    @app.cli.command("send-interview-reminders")
    @click.option("--hours", default=24, type=click.IntRange(1, 168), show_default=True)
    def send_interview_reminders_command(hours):
        """Queue one reminder for each scheduled interview in the next N hours."""
        from app.models import EmailLog, Interview
        from app.services.emailer import deliver_queued_email, notify_user

        now = datetime.now(timezone.utc)
        deadline = now + timedelta(hours=hours)
        due_interviews = Interview.query.filter_by(schedule_status="Scheduled", submitted=False).all()
        attempted = 0
        skipped = 0
        email_log_ids = []
        for interview in due_interviews:
            scheduled_at = interview.scheduled_at
            if not scheduled_at:
                continue
            if scheduled_at.tzinfo is None:
                scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
            if not now <= scheduled_at <= deadline:
                continue
            application = interview.application
            dedupe_key = f"interview-reminder-{interview.id}-{scheduled_at.isoformat()}"
            if EmailLog.query.filter_by(dedupe_key=dedupe_key).first():
                skipped += 1
                continue
            email_log = notify_user(
                application.candidate,
                f"Reminder: Round {interview.round_number} interview",
                f"Hello {application.candidate.name},\n\nThis is a reminder that your Round "
                f"{interview.round_number} interview for {application.job.title} is scheduled for "
                f"{scheduled_at.astimezone().strftime('%A, %B %d, %Y at %I:%M %p %Z')}.\n\n"
                f"Open your upcoming interviews: {app.config['PUBLIC_BASE_URL'].rstrip('/')}/interviews/?view=upcoming",
                dedupe_key=dedupe_key,
                email_type="interview_reminder",
                owner_id=application.job.hr_id,
            )
            email_log_ids.append(email_log.id)
            attempted += 1
        db.session.commit()
        results = [deliver_queued_email(log_id) for log_id in email_log_ids]
        sent = sum(log.status == "sent" for log in results)
        pending = sum(log.status == "pending" for log in results)
        failed = sum(log.status == "failed" for log in results)
        click.echo(
            f"Reminders queued: {attempted}; sent: {sent}; pending: {pending}; failed: {failed}; "
            f"duplicates skipped: {skipped}."
        )

    @app.cli.command("process-pending-emails")
    @click.option("--limit", default=50, type=click.IntRange(1, 500), show_default=True)
    def process_pending_emails_command(limit):
        """Attempt delivery of due, encrypted email outbox messages."""
        from app.services.emailer import process_pending_emails

        logs = process_pending_emails(limit=limit)
        sent = sum(log.status == "sent" for log in logs)
        pending = sum(log.status == "pending" for log in logs)
        failed = sum(log.status == "failed" for log in logs)
        click.echo(f"Processed: {len(logs)}; sent: {sent}; pending: {pending}; failed: {failed}.")

    @app.cli.command("check-email")
    def check_email_command():
        """Report the active mail transport and whether its settings are complete."""
        from app.services.emailer import mail_transport_name, smtp_configuration_status
        from app.services.smtp_client import uses_implicit_tls

        transport = mail_transport_name(app.config)
        click.echo(f"Mail transport: {transport}")
        if transport != "smtp":
            configured = bool(str(app.config.get("RESEND_API_KEY", "")).strip())
            click.echo(f"API key configured: {configured}")
            if not configured:
                raise click.ClickException("Set RESEND_API_KEY or switch EMAIL_TRANSPORT back to smtp.")
            return
        status = smtp_configuration_status(app.config)
        mode = "implicit TLS" if uses_implicit_tls(app.config) else ("STARTTLS" if status["tls"] else "plaintext")
        click.echo(f"Server: {status['host']}:{status['port']} ({mode})")
        click.echo(f"Username set: {status['username_configured']}; password set: {status['password_configured']}")
        click.echo(
            f"Sender configured: {status['sender_configured']}; "
            f"matches username: {status['sender_matches_username']}"
        )
        if not status["ready"]:
            raise click.ClickException("SMTP settings are incomplete; fix .env before sending mail.")

    @app.cli.command("db-check")
    def db_check_command():
        """Print the active database target, migration state and row counts without secrets."""
        from alembic.config import Config
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory
        from sqlalchemy import inspect, text

        url = db.engine.url
        click.echo(f"Driver: {url.drivername}")
        click.echo(f"Host: {url.host or 'local file'}:{url.port or '-'}")
        click.echo(f"Database: {url.database}")
        encrypted = bool(app.config["SQLALCHEMY_ENGINE_OPTIONS"].get("connect_args"))
        click.echo(f"SSL: {'enabled' if encrypted else 'not configured'}")

        migrations_dir = Path(app.root_path).parent / "migrations"
        script_config = Config(str(migrations_dir / "alembic.ini"))
        script_config.set_main_option("script_location", str(migrations_dir))
        heads = set(ScriptDirectory.from_config(script_config).get_heads())
        with db.engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
            inspector = inspect(connection)
            click.echo(f"Migration head: {', '.join(sorted(heads)) or 'none'}")
            click.echo(f"Applied revision: {current or 'none (database not migrated)'}")
            if current not in heads:
                raise click.ClickException("Run 'flask --app run.py db upgrade' before serving traffic.")
            tables = [name for name in inspector.get_table_names() if name != "alembic_version"]
            click.echo(f"Tables: {len(tables)}")
            for table in ("user", "job", "question", "application", "email_log"):
                if table in tables:
                    count = connection.execute(text(f"SELECT COUNT(*) FROM `{table}`")).scalar()
                    click.echo(f"  {table}: {count} row(s)")

    @app.cli.command("send-test-email")
    @click.option("--to", "recipient", prompt="Recipient email address")
    def send_test_email_command(recipient):
        """Send one real test message and print the provider's actual response."""
        from app.services.emailer import deliver_email

        status, detail = deliver_email(
            recipient,
            "HireMind AI email test",
            "This is a HireMind AI delivery test.\n\nIf you can read this, email delivery is configured correctly.",
        )
        click.echo(f"Result: {status}")
        click.echo(f"Detail: {detail}")
        if status != "sent":
            raise click.ClickException("The message was not delivered; see the detail above.")
