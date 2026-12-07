import os
import smtplib
import tempfile
import unittest
import urllib.error
from io import BytesIO
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit
from urllib.error import URLError

from docx import Document
import pymupdf
from app import create_app, db
from app.models import (
    ActivityLog, Application, CareerRoadmapTask, ChatMessage, EmailLog, EmailOutbox, Interview,
    InterviewAnswer, InterviewConsent, InterviewIntegrityEvent, Job, Notification,
    PasswordResetToken, Question, SavedJob, User,
)
from app.seed import reset_demo, seed_demo
from app.services.emailer import (
    deliver_email,
    deliver_queued_email,
    notify_user,
    process_pending_emails,
    queue_email,
)
from app.services.matching import compare_profile_to_job


class HireMindWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.provider_env_patch = patch.dict(os.environ, {"OPENAI_API_KEY": "", "GEMINI_API_KEY": ""})
        self.provider_env_patch.start()
        self.addCleanup(self.provider_env_patch.stop)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": os.path.join(self.temp_dir.name, "uploads"),
            "SECRET_KEY": "test-key",
            "SMTP_HOST": "",
            "SMTP_USERNAME": "",
            "SMTP_PASSWORD": "",
            "SMTP_FROM": "",
        })
        self.context = self.app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()
        from app.seed import seed_questions
        seed_questions()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        self.context.pop()
        self.temp_dir.cleanup()

    def register(self, email, role, name):
        return self.client.post("/register", data={
            "name": name, "email": email, "password": "StrongPass123!", "role": role,
        }, follow_redirects=True)

    def test_candidate_cannot_open_hr_dashboard(self):
        self.register("candidate@example.com", "candidate", "Candidate Person")
        response = self.client.get("/hr/")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get("/admin/").status_code, 403)

    def test_registration_confirmation_is_queued_after_account_commit(self):
        def verify_committed_account(log_id):
            user = User.query.filter_by(email="confirm@example.com").one()
            log = db.session.get(EmailLog, log_id)
            self.assertEqual(log.email_type, "registration_confirmation")
            return log

        with patch("app.auth.deliver_queued_email", side_effect=verify_committed_account) as dispatch:
            response = self.register("confirm@example.com", "candidate", "Confirm Candidate")
        self.assertEqual(response.status_code, 200)
        dispatch.assert_called_once()
        self.assertEqual(EmailLog.query.filter_by(recipient="confirm@example.com").count(), 1)

    def test_password_reset_link_is_hashed_expires_and_is_single_use(self):
        self.register("reset@example.com", "candidate", "Reset Candidate")
        self.client.post("/logout")
        with patch("app.services.emailer._send_email", return_value=("sent", "test delivery", False)) as deliver:
            response = self.client.post("/forgot-password", data={"email": "reset@example.com"}, follow_redirects=True)
            self.assertIn(b"If an account exists", response.data)
            self.client.post("/forgot-password", data={"email": "reset@example.com"})
            deliver.assert_called_once()
            reset_url = deliver.call_args.args[2].splitlines()[4]
        token = urlsplit(reset_url).path.rsplit("/", 1)[-1]
        reset_record = PasswordResetToken.query.one()
        self.assertNotEqual(reset_record.token_hash, token)
        self.assertIsNone(reset_record.used_at)
        self.assertFalse(any(token in notification.message for notification in Notification.query.all()))
        self.assertEqual(self.client.get(f"/reset-password/{token}").status_code, 200)
        response = self.client.post(f"/reset-password/{token}", data={
            "password": "NewStrongPass123!", "confirmation": "NewStrongPass123!",
        }, follow_redirects=True)
        self.assertIn(b"Your password was reset", response.data)
        self.assertTrue(User.query.filter_by(email="reset@example.com").one().check_password("NewStrongPass123!"))
        db.session.refresh(reset_record)
        self.assertIsNotNone(reset_record.used_at)
        self.assertEqual(self.client.get(f"/reset-password/{token}").status_code, 302)

    def test_expired_password_reset_token_is_rejected(self):
        self.register("expired@example.com", "candidate", "Expired Candidate")
        self.client.post("/logout")
        with patch("app.services.emailer._send_email", return_value=("sent", "accepted", False)) as deliver:
            self.client.post("/forgot-password", data={"email": "expired@example.com"})
        token = urlsplit(deliver.call_args.args[2].splitlines()[4]).path.rsplit("/", 1)[-1]
        reset = PasswordResetToken.query.one()
        reset.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.session.commit()
        response = self.client.get(f"/reset-password/{token}", follow_redirects=True)
        self.assertIn(b"invalid, expired, or already used", response.data)

    def test_logout_clears_session_and_protected_pages_are_not_cached(self):
        self.register("logout@example.com", "candidate", "Logout Candidate")
        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.headers["Cache-Control"], "no-store")
        response = self.client.post("/logout")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith("/login"))
        self.assertEqual(self.client.get("/dashboard").status_code, 302)

    def test_candidate_account_deletion_anonymizes_and_revokes_other_sessions(self):
        self.register("delete-candidate@example.com", "candidate", "Candidate To Delete")
        candidate = User.query.filter_by(email="delete-candidate@example.com").one()
        hr = User(name="Recruiter", email="delete-hr@example.com", role="hr")
        hr.set_password("StrongPass123!")
        db.session.add(hr)
        db.session.flush()
        job = Job(
            hr_id=hr.id, title="Engineer", company="Example",
            description="Build software", required_skills="Python",
        )
        db.session.add(job)
        db.session.flush()
        application = Application(candidate_id=candidate.id, job_id=job.id, status="Applied")
        db.session.add(application)
        db.session.flush()
        question = Question.query.first()
        interview = Interview(
            application_id=application.id, round_number=1, question_ids=[question.id],
            submitted=True, score=75, feedback="Practice rubric feedback.",
        )
        db.session.add(interview)
        db.session.flush()
        db.session.add(InterviewAnswer(
            interview_id=interview.id, question_id=question.id,
            answer_text="My personal story", score=75, feedback="Good detail.",
        ))
        db.session.add(SavedJob(candidate_id=candidate.id, job_id=job.id))
        db.session.add(CareerRoadmapTask(
            candidate_id=candidate.id, roadmap_key="delete-account-test",
            task_key="task-to-remove", completed_at=datetime.now(timezone.utc),
        ))
        db.session.add(ChatMessage(user_id=candidate.id, role="user", content="My private message"))
        db.session.add(EmailLog(recipient=candidate.email, subject="Notice", status="sent"))
        resume_path = os.path.join(self.temp_dir.name, "candidate-resume.pdf")
        with open(resume_path, "wb") as resume_file:
            resume_file.write(b"private resume")
        candidate.profile.resume_path = resume_path
        db.session.commit()
        second_session = self.app.test_client()
        second_session.post("/login", data={"email": candidate.email, "password": "StrongPass123!"})

        response = self.client.post("/account/delete", data={
            "password": "StrongPass123!", "confirmation": "DELETE",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith("/register"))
        db.session.refresh(candidate)
        self.assertEqual(candidate.role, "deleted")
        self.assertEqual(candidate.name, "Deleted account")
        self.assertTrue(candidate.email.endswith("@invalid.local"))
        self.assertEqual(candidate.profile.skills, "")
        self.assertIsNotNone(db.session.get(Application, application.id))
        self.assertFalse(os.path.exists(resume_path))
        self.assertEqual(SavedJob.query.filter_by(candidate_id=candidate.id).count(), 0)
        self.assertEqual(CareerRoadmapTask.query.filter_by(candidate_id=candidate.id).count(), 0)
        saved_answer = InterviewAnswer.query.filter_by(interview_id=interview.id).one()
        self.assertEqual(saved_answer.answer_text, "[Removed during account anonymization]")
        self.assertEqual(ChatMessage.query.filter_by(user_id=candidate.id).count(), 0)
        self.assertTrue(EmailLog.query.filter_by(recipient=candidate.email).first())
        self.assertTrue(ActivityLog.query.filter_by(actor_id=candidate.id, action="Account anonymized").first())
        self.assertEqual(second_session.get("/dashboard").status_code, 302)
        denied = self.client.post("/login", data={
            "email": "delete-candidate@example.com", "password": "StrongPass123!",
        })
        self.assertEqual(denied.status_code, 200)
        self.assertIn(b"Email or password is incorrect", denied.data)

    def test_hr_account_deletion_preserves_shared_job_and_application_records(self):
        self.register("delete-hr@example.com", "hr", "HR To Delete")
        self.client.post("/hr/jobs/new", data={
            "title": "Engineer", "company": "Example", "required_skills": "Python",
            "description": "Build software",
        })
        job = Job.query.one()
        self.client.post("/logout")
        self.register("delete-candidate@example.com", "candidate", "Candidate")
        self.client.post(f"/jobs/{job.id}/apply")
        application = Application.query.one()
        self.client.post("/logout")
        self.client.post("/login", data={"email": "delete-hr@example.com", "password": "StrongPass123!"})
        hr = User.query.filter_by(email="delete-hr@example.com").one()
        response = self.client.post("/account/delete", data={
            "password": "StrongPass123!", "confirmation": "DELETE",
        })
        self.assertEqual(response.status_code, 302)
        db.session.refresh(hr)
        self.assertEqual(hr.role, "deleted")
        self.assertIsNotNone(db.session.get(Job, job.id))
        self.assertIsNotNone(db.session.get(Application, application.id))
        self.assertEqual(self.client.get("/hr/").status_code, 302)

    def test_settings_requires_current_password_for_email_and_password_changes(self):
        self.register("settings@example.com", "candidate", "Settings Candidate")
        user = User.query.filter_by(email="settings@example.com").one()
        old_session_id = user.get_id()
        response = self.client.post("/settings", data={
            "name": "Settings Candidate", "email": "new-settings@example.com",
            "current_password": "wrong", "new_password": "", "confirm_password": "",
        }, follow_redirects=True)
        self.assertIn(b"Enter your current password", response.data)
        user = User.query.filter_by(email="settings@example.com").one()
        self.assertEqual(user.email, "settings@example.com")
        response = self.client.post("/settings", data={
            "name": "Settings Candidate", "email": "new-settings@example.com",
            "current_password": "StrongPass123!", "new_password": "NewStrongPass123!",
            "confirm_password": "NewStrongPass123!",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/dashboard").status_code, 200)
        user = User.query.filter_by(email="new-settings@example.com").one()
        self.assertTrue(user.check_password("NewStrongPass123!"))
        self.assertNotEqual(old_session_id, user.get_id())
        self.assertIsNone(self.app.login_manager._user_callback(old_session_id))

    def test_chat_greeting_and_general_conversation_fallback_are_natural_and_private(self):
        self.register("greeting@example.com", "candidate", "Greeting Candidate")
        with patch("app.services.agents._provider_config", return_value=None):
            greeting = self.client.post("/chat/", data={"message": "Hello!"})
            self.assertEqual(greeting.status_code, 200)
            self.assertIn("Hi!", greeting.json["reply"])
            general = self.client.post("/chat/", data={"message": "What is photosynthesis?"})
            self.assertIn("connect an OpenAI or Gemini provider", general.json["reply"])
            self.assertNotIn("api_key", general.json["reply"].lower())

    def test_gemini_provider_uses_supported_default_model(self):
        from app.services.agents import _provider_config

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=True):
            self.assertEqual(
                _provider_config(),
                ("gemini", "test-key", "gemini-3.5-flash-lite"),
            )

    def test_email_uses_html_alternative_and_reports_smtp_failures(self):
        self.app.config.update(
            SMTP_HOST="mail.example.test",
            SMTP_FROM="noreply@example.com",
            SMTP_USERNAME="",
            SMTP_PASSWORD="",
            SMTP_USE_TLS=True,
            SMTP_USE_SSL=False,
        )
        with patch("app.services.smtp_client.smtplib.SMTP") as smtp_factory:
            smtp = smtp_factory.return_value.__enter__.return_value
            smtp.send_message.return_value = {}
            status, _ = deliver_email("candidate@example.com", "Interview", "Hello candidate.\n\nhttps://example.com/interview")
            self.assertEqual(status, "sent")
            message = smtp.send_message.call_args.args[0]
            self.assertTrue(message.is_multipart())
            self.assertIn("text/html", [part.get_content_type() for part in message.walk()])
        self.app.config.update(
            SMTP_HOST="smtp.gmail.com",
            SMTP_USERNAME="sender@gmail.com",
            SMTP_PASSWORD="abcd efgh ijkl mnop",
            SMTP_FROM="sender@gmail.com",
        )
        with patch("app.services.smtp_client.smtplib.SMTP") as smtp_factory:
            smtp = smtp_factory.return_value.__enter__.return_value
            smtp.esmtp_features = {"auth": "PLAIN LOGIN"}
            smtp.send_message.return_value = {}
            status, _ = deliver_email("candidate@example.com", "Interview", "Hello candidate.")
            self.assertEqual(status, "sent")
            self.assertEqual(smtp.auth.call_args.args[0], "PLAIN")
        with patch("app.services.smtp_client.smtplib.SMTP", side_effect=OSError("offline")):
            status, _ = deliver_email("candidate@example.com", "Interview", "Hello candidate.")
            self.assertEqual(status, "failed")

    def test_rejected_gmail_app_password_reports_actionable_guidance(self):
        self.app.config.update(
            SMTP_HOST="smtp.gmail.com",
            SMTP_PORT=587,
            SMTP_USERNAME="sender@gmail.com",
            SMTP_PASSWORD="abcd efgh ijkl mnop",
            SMTP_FROM="sender@gmail.com",
            SMTP_USE_TLS=True,
            EMAIL_TRANSPORT="smtp",
            RESEND_API_KEY="",
        )
        rejection = smtplib.SMTPAuthenticationError(
            535, b"5.7.8 Username and Password not accepted. Learn more at 5.7.8 https://support.google.com/mail/?p=BadCredentials"
        )
        with patch("app.services.smtp_client.smtplib.SMTP") as smtp_factory:
            smtp = smtp_factory.return_value.__enter__.return_value
            smtp.esmtp_features = {"auth": "PLAIN LOGIN"}
            smtp.auth.side_effect = rejection
            status, detail = deliver_email("candidate@example.com", "Interview", "Hello candidate.")
        self.assertEqual(status, "failed")
        self.assertIn("535", detail)
        self.assertIn("App Password", detail)
        self.assertIn("myaccount.google.com/apppasswords", detail)
        self.assertNotIn("ab cdef", detail)
        self.assertNotIn("abcdefghijklmnop", detail)

    def test_api_transport_reports_provider_rejection_and_success(self):
        self.app.config.update(
            EMAIL_TRANSPORT="resend",
            RESEND_API_KEY="test-api-key",
            RESEND_FROM="HireMind <notifications@hiremind.example>",
        )
        sent_response = MagicMock()
        sent_response.read.return_value = b'{"id": "abc123"}'
        sent_response.__enter__.return_value = sent_response
        with patch("app.services.api_mailer.urllib.request.urlopen", return_value=sent_response) as urlopen:
            status, detail = deliver_email("candidate@example.com", "Interview", "Hello candidate.")
        self.assertEqual(status, "sent", detail)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.resend.com/emails")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-api-key")

        rejected = urllib.error.HTTPError(
            "https://api.resend.com/emails", 401, "Unauthorized", {}, BytesIO(b'{"message": "Invalid API key"}')
        )
        with patch("app.services.api_mailer.urllib.request.urlopen", side_effect=rejected):
            status, detail = deliver_email("candidate@example.com", "Interview", "Hello candidate.")
        self.assertEqual(status, "failed")
        self.assertIn("RESEND_API_KEY", detail)
        self.assertIn("Invalid API key", detail)
        self.assertNotIn("test-api-key", detail)

    def test_email_outbox_is_encrypted_deduplicated_and_retryable(self):
        log = queue_email(
            "retry@example.com",
            "Confidential report",
            "Candidate-specific confidential report body.",
            dedupe_key="test-encrypted-report",
            email_type="interview_evaluation_report",
        )
        duplicate = queue_email(
            "retry@example.com",
            "Confidential report",
            "Candidate-specific confidential report body.",
            dedupe_key="test-encrypted-report",
            email_type="interview_evaluation_report",
        )
        self.assertEqual(log.id, duplicate.id)
        db.session.commit()

        outbox = db.session.get(EmailOutbox, log.id)
        self.assertIsNotNone(outbox)
        self.assertNotIn("Candidate-specific", outbox.encrypted_payload)
        with patch(
            "app.services.emailer._send_email",
            return_value=("failed", "SMTPServerDisconnected", True),
        ):
            log = deliver_queued_email(log.id)
        self.assertEqual(log.status, "pending")
        self.assertEqual(log.attempt_count, 2)
        self.assertIsNotNone(log.next_attempt_at)
        self.assertIsNotNone(db.session.get(EmailOutbox, log.id))

        log.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.session.commit()
        with patch(
            "app.services.emailer._send_email",
            return_value=("sent", "SMTP server accepted the message.", False),
        ) as send:
            results = process_pending_emails()
        send.assert_called_once()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, "sent")
        self.assertIsNotNone(results[0].sent_at)
        self.assertIsNone(db.session.get(EmailOutbox, log.id))

    def test_hr_email_center_sends_once_and_is_role_protected(self):
        self.register("email-hr@example.com", "hr", "Email HR")
        page = self.client.get("/hr/email")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Mail configuration", page.data)
        self.assertIn(b"Transport", page.data)
        with self.client.session_transaction() as browser_session:
            nonce = browser_session["email_test_nonce"]
        response = self.client.post("/hr/email/test", data={
            "recipient": "recipient@example.com",
            "test_nonce": nonce,
        }, follow_redirects=True)
        self.assertIn(b"Test email failed", response.data)
        email_log = EmailLog.query.filter_by(email_type="configuration_test").one()
        self.assertEqual(email_log.status, "failed")
        attempt_count = email_log.attempt_count
        self.client.post("/hr/email/test", data={
            "recipient": "recipient@example.com",
            "test_nonce": nonce,
        })
        self.assertEqual(EmailLog.query.filter_by(email_type="configuration_test").count(), 1)
        db.session.refresh(email_log)
        self.assertEqual(email_log.attempt_count, attempt_count)

        self.client.post("/logout")
        candidate_client = self.app.test_client()
        candidate_client.post("/register", data={
            "name": "Email Candidate",
            "email": "email-candidate@example.com",
            "password": "StrongPass123!",
            "role": "candidate",
        })
        self.assertEqual(candidate_client.get("/hr/email").status_code, 403)

    def test_interview_reminder_command_is_idempotent_and_logs_unconfigured_email(self):
        hr = User(name="Recruiter", email="reminder-hr@example.com", role="hr")
        hr.set_password("StrongPass123!")
        candidate = User(name="Reminder Candidate", email="reminder-candidate@example.com", role="candidate")
        candidate.set_password("StrongPass123!")
        db.session.add_all([hr, candidate])
        db.session.flush()
        job = Job(hr_id=hr.id, title="Engineer", company="Example", description="Build", required_skills="Python")
        db.session.add(job)
        db.session.flush()
        application = Application(candidate_id=candidate.id, job_id=job.id, status="Applied")
        db.session.add(application)
        db.session.flush()
        interview = Interview(
            application_id=application.id,
            round_number=1,
            question_ids=[],
            schedule_status="Scheduled",
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        db.session.add(interview)
        db.session.commit()

        runner = self.app.test_cli_runner()
        first = runner.invoke(args=["send-interview-reminders", "--hours", "24"])
        self.assertEqual(first.exit_code, 0, first.output)
        self.assertIn("Reminders queued: 1", first.output)
        self.assertEqual(EmailLog.query.filter(EmailLog.dedupe_key.like(f"interview-reminder-{interview.id}-%")).count(), 1)
        self.assertEqual(EmailLog.query.filter_by(status="failed").count(), 1)
        second = runner.invoke(args=["send-interview-reminders", "--hours", "24"])
        self.assertEqual(second.exit_code, 0, second.output)
        self.assertIn("duplicates skipped: 1", second.output)
        self.assertEqual(EmailLog.query.count(), 1)

    def test_career_roadmap_is_profile_based_and_task_progress_persists(self):
        self.register("roadmap@example.com", "candidate", "Roadmap Candidate")
        self.client.post("/profile", data={"skills": "Python, SQL", "projects": "A data report"})
        response = self.client.post(
            "/career-guidance",
            data={"career_goal": "Data Analyst"},
            follow_redirects=True,
        )
        self.assertIn(b"Data Analyst", response.data)
        self.assertIn(b"Skills already in your profile", response.data)
        self.assertIn(b"Python tutorial", response.data)
        self.assertIn(b"Interview preparation", response.data)

        from app.services.career_guidance import build_career_plan
        profile = User.query.filter_by(email="roadmap@example.com").one().profile
        plan = build_career_plan(profile, [])
        self.assertIn("SQL", plan["matched"])
        self.assertIn("Spreadsheets", plan["missing"])
        self.assertEqual(len(plan["stages"]), 6)
        task_id = plan["tasks"][0]["id"]
        for goal, expected_title in (
            ("Frontend Developer", "Frontend Developer"),
            ("Python Developer", "Python Developer"),
            ("AI Engineer", "AI Engineer"),
        ):
            profile.career_goal = goal
            alternative = build_career_plan(profile, [])
            self.assertEqual(alternative["target"], expected_title)
            self.assertTrue(all(resource["url"].startswith("https://") for resource in alternative["resources"]))
            self.assertEqual(len(alternative["stages"]), 6)
        profile.career_goal = "Data Analyst"
        response = self.client.post(
            f"/career-guidance/tasks/{task_id}",
            data={"action": "complete"},
            follow_redirects=True,
        )
        self.assertIn(b"1 of 12 tasks complete", response.data)
        saved = CareerRoadmapTask.query.one()
        self.assertEqual(saved.task_key, task_id)
        self.assertIsNotNone(saved.completed_at)

        response = self.client.post(
            f"/career-guidance/tasks/{task_id}",
            data={"action": "pending"},
            follow_redirects=True,
        )
        self.assertIn(b"0 of 12 tasks complete", response.data)
        self.assertEqual(CareerRoadmapTask.query.count(), 0)

        self.client.post("/logout")
        self.register("roadmap-hr@example.com", "hr", "Roadmap HR")
        self.assertEqual(self.client.post(
            f"/career-guidance/tasks/{task_id}", data={"action": "complete"}
        ).status_code, 403)

    def test_interview_consent_scopes_events_and_hr_review_notes(self):
        hr = User(name="Consent HR", email="consent-hr@example.com", role="hr")
        hr.set_password("StrongPass123!")
        candidate = User(name="Consent Candidate", email="consent-candidate@example.com", role="candidate")
        candidate.set_password("StrongPass123!")
        db.session.add_all([hr, candidate])
        db.session.flush()
        job = Job(
            hr_id=hr.id, title="Engineer", company="Example",
            description="Build software", required_skills="Python",
        )
        db.session.add(job)
        db.session.flush()
        application = Application(candidate_id=candidate.id, job_id=job.id, status="Applied")
        db.session.add(application)
        db.session.flush()
        interview = Interview(
            application_id=application.id,
            round_number=1,
            schedule_status="Scheduled",
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
        db.session.add(interview)
        db.session.commit()

        self.client.post("/login", data={
            "email": candidate.email, "password": "StrongPass123!",
        })
        consent_page = self.client.get(f"/interviews/{application.id}/1")
        self.assertIn(b"Your privacy and consent", consent_page.data)
        self.assertIn(b"No face detection", consent_page.data)
        self.client.post(f"/interviews/{interview.id}/consent", data={"consent_submitted": "1"})
        consent = InterviewConsent.query.one()
        self.assertFalse(consent.browser_monitoring)
        self.assertFalse(consent.device_status_monitoring)
        self.assertEqual(self.client.post("/interviews/events", data={
            "interview_id": interview.id, "event": "tab-hidden",
        }).status_code, 403)
        self.assertEqual(InterviewIntegrityEvent.query.count(), 0)

        self.client.post(f"/interviews/{interview.id}/consent", data={
            "consent_submitted": "1",
            "browser_monitoring": "yes",
            "device_status_monitoring": "yes",
        })
        browser_event = self.client.post("/interviews/events", data={
            "interview_id": interview.id, "event": "tab-hidden", "duration_ms": "0",
        })
        self.assertEqual(browser_event.status_code, 201)
        technical_event = self.client.post("/interviews/events", data={
            "interview_id": interview.id, "event": "camera-ended", "duration_ms": "1200",
        })
        self.assertEqual(technical_event.status_code, 201)
        saved_events = InterviewIntegrityEvent.query.order_by(InterviewIntegrityEvent.id).all()
        self.assertEqual([event.category for event in saved_events], ["browser", "technical"])
        self.assertTrue(all(event.candidate_id == candidate.id for event in saved_events))
        self.assertEqual(saved_events[1].duration_ms, 1200)
        self.assertEqual(self.client.post("/interviews/events", data={
            "interview_id": interview.id, "event": "arbitrary-event",
        }).status_code, 400)
        self.assertEqual(self.client.post("/interviews/events", data={
            "interview_id": interview.id, "event": "copy", "duration_ms": "3600001",
        }).status_code, 400)

        other = User(name="Other Candidate", email="other@example.com", role="candidate")
        other.set_password("StrongPass123!")
        db.session.add(other)
        db.session.commit()
        self.client.post("/logout")
        self.client.post("/login", data={"email": other.email, "password": "StrongPass123!"})
        self.assertEqual(self.client.post("/interviews/events", data={
            "interview_id": interview.id, "event": "tab-hidden",
        }).status_code, 403)

        self.client.post("/logout")
        self.client.post("/login", data={"email": hr.email, "password": "StrongPass123!"})
        self.assertIn(candidate.name.encode(), self.client.get("/hr/interviews?view=integrity").data)
        notes = "Review the connection interruption with the candidate."
        response = self.client.post(
            f"/hr/interviews/{interview.id}/review-notes",
            data={"review_notes": notes},
            follow_redirects=True,
        )
        self.assertIn(b"HR interview review notes saved", response.data)
        self.assertIn(b"Tab Hidden", response.data)
        self.assertIn(notes.encode(), response.data)
        db.session.refresh(interview)
        self.assertEqual(interview.review_notes, notes)

        other_hr = User(name="Other HR", email="other-hr@example.com", role="hr")
        other_hr.set_password("StrongPass123!")
        db.session.add(other_hr)
        db.session.commit()
        self.client.post("/logout")
        self.client.post("/login", data={"email": other_hr.email, "password": "StrongPass123!"})
        self.assertEqual(self.client.post(
            f"/hr/interviews/{interview.id}/review-notes", data={"review_notes": "No access"}
        ).status_code, 403)

    def test_integrity_retention_cleanup_is_explicit_and_preserves_recent_events(self):
        hr = User(name="Retention HR", email="retention-hr@example.com", role="hr")
        candidate = User(name="Retention Candidate", email="retention@example.com", role="candidate")
        hr.set_password("StrongPass123!")
        candidate.set_password("StrongPass123!")
        db.session.add_all([hr, candidate])
        db.session.flush()
        job = Job(hr_id=hr.id, title="Engineer", company="Example", description="Build", required_skills="Python")
        db.session.add(job)
        db.session.flush()
        application = Application(candidate_id=candidate.id, job_id=job.id)
        db.session.add(application)
        db.session.flush()
        interview = Interview(application_id=application.id, round_number=1)
        db.session.add(interview)
        db.session.flush()
        now = datetime.now(timezone.utc)
        db.session.add_all([
            InterviewIntegrityEvent(
                interview_id=interview.id, candidate_id=candidate.id,
                event_type="tab-hidden", category="browser",
                occurred_at=now - timedelta(days=181),
            ),
            InterviewIntegrityEvent(
                interview_id=interview.id, candidate_id=candidate.id,
                event_type="window-blur", category="browser", occurred_at=now,
            ),
        ])
        db.session.commit()
        runner = self.app.test_cli_runner()
        dry_run = runner.invoke(args=["cleanup-interview-integrity-events", "--dry-run"])
        self.assertEqual(dry_run.exit_code, 0, dry_run.output)
        self.assertIn("1 integrity event(s) would be removed", dry_run.output)
        self.assertEqual(InterviewIntegrityEvent.query.count(), 2)
        cleanup = runner.invoke(args=["cleanup-interview-integrity-events"])
        self.assertEqual(cleanup.exit_code, 0, cleanup.output)
        self.assertEqual(InterviewIntegrityEvent.query.count(), 1)
        self.assertEqual(InterviewIntegrityEvent.query.one().event_type, "window-blur")

    def test_admin_has_separate_dashboard_but_candidate_does_not(self):
        self.register("candidate@example.com", "candidate", "Candidate Person")
        self.assertEqual(self.client.get("/admin/").status_code, 403)
        self.client.post("/logout")
        admin = User(name="Platform Admin", email="admin@example.com", role="admin")
        admin.set_password("StrongAdminPass123!")
        db.session.add(admin)
        db.session.commit()
        self.client.post("/login", data={"email": admin.email, "password": "StrongAdminPass123!"})
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Administrator dashboard", response.data)

    def test_job_application_interview_and_round_two_workflow(self):
        self.register("hr@example.com", "hr", "Recruiter")
        self.client.post("/hr/jobs/new", data={
            "title": "Software Engineer", "company": "Example Co", "location": "Remote",
            "required_skills": "Python, Flask, SQL",
            "description": "Build and test Python web applications.",
        }, follow_redirects=True)
        self.client.post("/logout")
        self.register("candidate@example.com", "candidate", "Candidate Person")
        self.client.post("/profile", data={"skills": "Python, Flask, SQL", "projects": "Built a Flask API"})
        response = self.client.post("/jobs/1/apply", follow_redirects=True)
        self.assertIn(b"Application submitted", response.data)
        self.assertIn(b"Good to see you", self.client.get("/dashboard").data)
        self.assertEqual(self.client.get("/jobs?q=Software").status_code, 200)
        self.assertIn(b"ROLE-SPECIFIC REPORT", self.client.get("/resume-analysis?job_id=1").data)
        self.assertIn(b"Skill gap analysis", self.client.get("/skill-gap?job_id=1").data)
        career = self.client.post("/career-guidance", data={"career_goal": "Software Engineer"}, follow_redirects=True)
        self.assertIn(b"Career roadmap", career.data)
        self.assertIn(b"PORTFOLIO", career.data)
        chat = self.client.post("/chat/", data={"message": "recommend a job"})
        self.assertEqual(chat.status_code, 200)
        self.assertEqual(chat.json["agent"], "Job Recommendation Agent")
        self.assertEqual(self.client.get("/interviews/").status_code, 200)
        application = Application.query.one()
        self.assertGreater(application.match_score, 0)

        response = self.client.get(f"/interviews/{application.id}/1")
        self.assertEqual(response.status_code, 302)
        self.client.post("/logout")
        self.client.post("/login", data={"email": "hr@example.com", "password": "StrongPass123!"})
        scheduled_at = (datetime.now().astimezone() + timedelta(days=1)).replace(microsecond=0).isoformat()
        self.client.post(f"/hr/applications/{application.id}/interviews/1/schedule", data={
            "scheduled_at": scheduled_at,
        })
        self.assertEqual(self.client.get("/hr/interviews").status_code, 200)
        self.assertIn(b"Software Engineer", self.client.get("/hr/interviews?view=upcoming").data)
        first = Interview.query.filter_by(application_id=application.id, round_number=1).one()
        self.client.post("/logout")
        self.client.post("/login", data={"email": "candidate@example.com", "password": "StrongPass123!"})
        self.assertEqual(self.client.get(f"/interviews/{application.id}/1").status_code, 302)
        self.client.post("/logout")
        self.client.post("/login", data={"email": "hr@example.com", "password": "StrongPass123!"})
        first.scheduled_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()
        self.client.post("/logout")
        self.client.post("/login", data={"email": "candidate@example.com", "password": "StrongPass123!"})
        self.assertIn(b"Your privacy and consent", self.client.get(f"/interviews/{application.id}/1").data)
        self.client.post(f"/interviews/{first.id}/consent", data={
            "consent_submitted": "1", "browser_monitoring": "yes", "device_status_monitoring": "yes",
        })
        response = self.client.get(f"/interviews/{application.id}/1")
        self.assertEqual(response.status_code, 200)
        detailed_answer = (
            "First I clarify the requirements because the trade-off affects correctness. "
            "For example, then I implement a small solution, test normal and boundary cases, "
            "and therefore explain how I would monitor and improve the result."
        )
        self.client.post(f"/interviews/{application.id}/1", data={
            f"answer_{question_id}": detailed_answer for question_id in first.question_ids
        }, follow_redirects=True)
        db.session.refresh(application)
        self.assertTrue(first.submitted)
        self.assertEqual(len(first.answers), len(first.question_ids))
        self.assertEqual(application.status, "Interview Round 1")
        self.assertEqual(
            self.client.get(f"/interviews/{application.id}/2", follow_redirects=False).status_code,
            302,
        )

        self.client.post("/logout")
        self.client.post("/login", data={"email": "hr@example.com", "password": "StrongPass123!"})
        override = "fail" if (first.score or 0) >= 60 else "pass"
        self.client.post(f"/hr/applications/{application.id}/interview-decision", data={
            "round_number": "1", "decision": override,
        }, follow_redirects=True)
        db.session.refresh(application)
        self.assertEqual(application.status, "Interview Round 1")
        self.client.post(f"/hr/applications/{application.id}/interview-decision", data={
            "round_number": "1", "decision": "pass", "remarks": "Strong example and clear testing approach.",
        }, follow_redirects=True)
        db.session.refresh(application)
        self.assertEqual(application.status, "Round 2 eligible")
        self.client.post(f"/hr/applications/{application.id}/interviews/2/schedule", data={
            "scheduled_at": (datetime.now().astimezone() + timedelta(days=2)).replace(microsecond=0).isoformat(),
        })
        second = Interview.query.filter_by(application_id=application.id, round_number=2).one()
        second.scheduled_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()
        self.client.post("/logout")
        self.client.post("/login", data={"email": "candidate@example.com", "password": "StrongPass123!"})
        self.assertIn(b"Your privacy and consent", self.client.get(f"/interviews/{application.id}/2").data)
        self.client.post(f"/interviews/{second.id}/consent", data={
            "consent_submitted": "1", "browser_monitoring": "yes", "device_status_monitoring": "yes",
        })

        response = self.client.get(f"/interviews/{application.id}/2")
        self.assertEqual(response.status_code, 200)
        second = Interview.query.filter_by(application_id=application.id, round_number=2).one()
        self.assertTrue(set(first.question_ids).isdisjoint(second.question_ids))
        self.client.post(f"/interviews/{application.id}/2", data={
            f"answer_{question_id}": detailed_answer for question_id in second.question_ids
        }, follow_redirects=True)
        self.assertEqual(InterviewAnswer.query.count(), len(first.question_ids) + len(second.question_ids))
        db.session.refresh(application)
        self.assertEqual(application.status, "Interview Round 2")
        self.client.post("/logout")
        self.client.post("/login", data={"email": "hr@example.com", "password": "StrongPass123!"})
        self.client.post(f"/hr/applications/{application.id}/interview-decision", data={
            "round_number": "2", "decision": "pass", "remarks": "Completed the advanced round satisfactorily.",
        }, follow_redirects=True)
        db.session.refresh(application)
        self.assertEqual(application.status, "Interview 2 completed")
        self.client.post("/logout")
        self.client.post("/login", data={"email": "candidate@example.com", "password": "StrongPass123!"})
        self.assertIn(b"Practice report", self.client.get(f"/interviews/{application.id}/2").data)
        self.assertEqual(self.client.get("/interviews/?view=completed").status_code, 200)
        self.assertGreaterEqual(EmailLog.query.filter_by(status="failed").count(), 12)
        self.assertEqual(Notification.query.filter_by(user_id=application.candidate_id).count(), 8)

        self.client.post("/logout")
        self.client.post("/login", data={"email": "hr@example.com", "password": "StrongPass123!"})
        self.assertIn(b"Hiring overview", self.client.get("/hr/").data)
        self.assertIn(b"Recruitment analytics", self.client.get("/hr/analytics").data)
        self.assertIn(b"Compare candidates", self.client.get("/hr/compare?job_id=1").data)
        self.assertIn(b"CANDIDATE REVIEW", self.client.get(f"/hr/applications/{application.id}").data)
        self.assertEqual(self.client.get("/hr/questions").status_code, 200)

    def test_docx_resume_upload_extracts_profile_for_candidate_review(self):
        self.register("resume@example.com", "candidate", "Existing Candidate")
        document = Document()
        document.add_paragraph("Avery Candidate")
        document.add_paragraph("avery@example.com")
        document.add_paragraph("Skills")
        document.add_paragraph("Python, Flask, SQL")
        document.add_paragraph("Education")
        document.add_paragraph("Bachelor of Computer Science")
        content = BytesIO()
        document.save(content)
        content.seek(0)
        response = self.client.post("/resume", data={"resume": (content, "resume.docx")}, content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"Resume parsed", response.data)
        candidate = User.query.filter_by(email="resume@example.com").one()
        self.assertEqual(candidate.name, "Avery Candidate")
        self.assertIn("python", candidate.profile.skills.lower())
        self.assertIn("Bachelor", candidate.profile.education)
        self.assertTrue(os.path.isfile(candidate.profile.resume_path))

    def test_invalid_upload_extension_is_rejected(self):
        self.register("upload@example.com", "candidate", "Upload Candidate")
        response = self.client.post("/resume", data={"resume": (BytesIO(b"not a resume"), "resume.txt")}, content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"Only PDF and DOCX resumes are accepted", response.data)
        self.assertIsNone(User.query.filter_by(email="upload@example.com").one().profile.resume_path)

    def test_pdf_resume_upload_extracts_text(self):
        self.register("pdf@example.com", "candidate", "PDF Candidate")
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.insert_text((72, 72), "PDF Candidate\nSkills\nPython Flask SQL\nEducation\nComputer Science")
        stream = BytesIO(pdf.tobytes())
        pdf.close()
        response = self.client.post("/resume", data={"resume": (stream, "resume.pdf")}, content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"Resume parsed", response.data)
        profile = User.query.filter_by(email="pdf@example.com").one().profile
        self.assertIn("python", profile.skills.lower())
        self.assertIn("PDF Candidate", profile.resume_text)

    def test_match_score_is_bounded_and_finds_missing_skills(self):
        from app.models import CandidateProfile
        profile = CandidateProfile(skills="Python, SQL", resume_text="Built Python projects")
        job = Job(title="Data Role", required_skills="Python, SQL, Docker", description="Data pipelines")
        result = compare_profile_to_job(profile, job)
        self.assertGreaterEqual(result["score"], 0)
        self.assertLessEqual(result["score"], 100)
        self.assertIn("docker", result["missing_skills"])

    def test_chat_answers_with_account_scoped_application_records_and_followup_context(self):
        self.register("hr@example.com", "hr", "Recruiter")
        self.client.post("/hr/jobs/new", data={
            "title": "Data Analyst", "company": "Northstar", "location": "Remote",
            "required_skills": "SQL, Python", "description": "Analyze product data.",
        })
        self.client.post("/logout")
        self.register("first@example.com", "candidate", "First Candidate")
        self.client.post("/jobs/1/apply")
        self.client.post("/logout")
        self.register("second@example.com", "candidate", "Second Candidate")

        with patch("app.services.agents._provider_config", return_value=None):
            other_account = self.client.post("/chat/", data={"message": "What is my application status?"})
            self.assertEqual(other_account.json["mode"], "local")
            self.assertIn("no applications attached to your account", other_account.json["reply"])
            self.assertNotIn("First Candidate", other_account.json["reply"])

            self.client.post("/logout")
            self.client.post("/login", data={"email": "first@example.com", "password": "StrongPass123!"})
            status = self.client.post("/chat/", data={"message": "What is my application status?"})
            self.assertIn("Data Analyst at Northstar: Applied", status.json["reply"])
            follow_up = self.client.post("/chat/", data={"message": "Why is that?"})
            self.assertIn("Data Analyst at Northstar: Applied", follow_up.json["reply"])

    def test_chat_uses_recent_turns_with_llm_and_discloses_local_fallback(self):
        self.register("assistant@example.com", "candidate", "Assistant Candidate")
        from app.services import agents

        with patch.object(agents, "_provider_config", return_value=("openai", "test-key", "test-model")), \
             patch.object(agents, "_llm_response", return_value="A contextual answer.") as llm:
            first = self.client.post("/chat/", data={"message": "Recommend a job"})
            self.assertEqual(first.json["mode"], "openai")
            self.client.post("/chat/", data={"message": "Why that one?"})
            history = llm.call_args.args[2]
            self.assertTrue(any(item["content"] == "Recommend a job" for item in history))
            self.assertTrue(any(item["content"] == "A contextual answer." for item in history))

        with patch.object(agents, "_provider_config", return_value=("openai", "test-key", "test-model")), \
             patch.object(agents, "_llm_response", side_effect=URLError("offline")):
            fallback = self.client.post("/chat/", data={"message": "Recommend a job"})
        self.assertEqual(fallback.json["mode"], "local")
        self.assertIn("temporarily unavailable", fallback.json["warning"])
        self.assertNotIn("URLError", fallback.json["warning"])
        self.assertIn("no open job records", fallback.json["reply"])

    def test_demo_records_can_be_seeded_and_reset_without_touching_real_user(self):
        real_user = User(name="Real Person", email="real@example.com", role="candidate")
        real_user.set_password("StrongPass123!")
        db.session.add(real_user)
        db.session.commit()
        seed_demo()
        self.assertEqual(User.query.filter_by(is_demo=True, role="candidate").count(), 12)
        self.assertEqual(Job.query.filter_by(is_demo=True).count(), 6)
        self.assertEqual(Interview.query.join(Application).join(Job).filter(Job.is_demo.is_(True)).count(), 12)
        self.assertEqual(EmailLog.query.filter_by(is_demo=True).count(), 3)
        resume_path = User.query.filter_by(email="candidate1@example.com").one().profile.resume_path
        self.assertTrue(os.path.isfile(resume_path))
        reset_demo()
        self.assertIsNotNone(User.query.filter_by(email="real@example.com").first())
        self.assertEqual(User.query.filter_by(is_demo=True).count(), 0)
        self.assertEqual(Interview.query.count(), 0)
        self.assertEqual(EmailLog.query.filter_by(is_demo=True).count(), 0)
        self.assertFalse(os.path.exists(resume_path))


if __name__ == "__main__":
    unittest.main()
