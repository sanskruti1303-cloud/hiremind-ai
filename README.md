# HireMind AI

A Flask recruitment and career-assistance application with candidate and HR accounts, resume parsing, explainable local job matching, applications, interview practice, application notifications, a question bank, and a LangGraph-orchestrated local assistant.

## Run on macOS with VS Code

1. Install Python 3.11 or newer. In VS Code, open this folder and select the virtual environment created below.
2. In the VS Code terminal:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   cp .env.example .env
   ```

3. Generate a private Flask secret and put it in `.env`:

   ```bash
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

   SQLite is used by default; the database file is created under `instance/`. This Mac currently uses the separate HireMind MySQL database at `127.0.0.1:3307` (`hiremind`). The requested MySQL instance at `127.0.0.1:3306` is separate and must first grant `hiremind_app` access to `hirmind`; do not only change the port or apply migrations to an unverified database. Keep credentials in the private `.env`; do not commit or share them. The SQLAlchemy URL format is:

   ```text
   DATABASE_URL=mysql+pymysql://hiremind_app:your-password@127.0.0.1:3307/hiremind
   AUTO_CREATE_DB=0
   ```

4. Start the server:

   ```bash
   # Start the existing, project-local MySQL data directory (from the project root).
   "$(brew --prefix mysql)/bin/mysqld" --no-defaults \
     --basedir="$(brew --prefix mysql)" \
     --datadir="$PWD/instance/mysql-data" \
     --socket="$PWD/instance/mysql.sock" \
     --pid-file="$PWD/instance/mysql.pid" \
     --log-error="$PWD/instance/mysql-error.log" \
     --port=3307 --bind-address=127.0.0.1 --mysqlx=0 --daemonize

   # Then start Flask.
   python run.py
   ```

   Open `http://127.0.0.1:5001` on this Mac because macOS Control Center already uses port 5000. The optional `PORT` setting in `.env` overrides the Flask port. With `AUTO_CREATE_DB=0`, Flask uses the existing schema and does not create or reset tables.

   For a migration-managed local database, set `AUTO_CREATE_DB=0` in `.env`, then run:

   ```bash
   flask --app run.py db upgrade
   flask --app run.py seed-questions
   python run.py
   ```

   The initial schema is versioned in `migrations/`. Back up existing databases before applying migrations.
   To create a later schema change, run `flask --app run.py db migrate -m "describe change"` and review the generated migration before applying it with `flask --app run.py db upgrade`.

   Or open **Run and Debug** in VS Code and select **HireMind AI (Flask)**.

5. To load clearly labeled sample records:

   ```bash
   flask --app run.py seed-demo
   ```

   Candidate: `candidate1@example.com` / `DemoPass123!`  
   HR: `hr@example.com` / `DemoPass123!`

   Reset only those sample accounts, applications, and jobs with `flask --app run.py reset-demo`. Do not use the published demo password for real accounts.

6. To provision a non-public administrator login, run `flask --app run.py create-admin` and follow the prompts.

7. Password recovery links require SMTP configuration and the correct `PUBLIC_BASE_URL` in `.env`. Reset tokens are cryptographically random, stored as hashes, expire after one hour, and are single-use.

8. For schema updates, back up the target database and run `flask --app run.py db upgrade` after verifying that `DATABASE_URL` points to the intended MySQL database. The additive migrations add interview scheduling, email idempotency, reset-token storage, session versions, saved roadmap task progress, interview consent, review events, and HR notes without dropping existing tables or records.

## Main workflows

- Authenticated users get a role-specific responsive sidebar and a shared dark navy/charcoal/violet theme across public pages, forms, dashboards, tables, reports, and interviews. Candidates can open resume analysis, job search, skill-gap analysis, career roadmaps, the assistant, and interview schedules/results; HR can manage schedules, evaluations, integrity reports, recruitment, analytics, candidates, and the question bank; admins have a separate dashboard.
- Register as candidate or HR; administrator accounts are provisioned with the CLI.
- Candidates can edit their profile, upload text-based PDF/DOCX resumes, inspect extracted fields, browse/search/filter roles, review a job-specific resume analysis, inspect skill gaps, save/apply, and track notifications.
- HR can publish/edit roles, review applications and profile/resume data, update candidate status, compare applicants for an opening, schedule/reschedule/cancel interviews, review interview responses and integrity indicators, see database-backed charts, and manage interview questions.
- Career roadmaps use the candidate's saved goal and profile/resume skills, show a six-stage weekly plan with role-specific official or established learning links, project ideas, interview topics, and task progress saved in MySQL.
- Candidates can start randomized interview rounds only after HR schedules them and the scheduled time arrives. Answers are marked as awaiting HR review; only an HR decision can pass/fail a round or unlock Round 2, and an override of the local rubric suggestion requires recorded remarks. Round 2 excludes Round 1 question IDs. Camera and microphone permissions are requested only after explicit clicks. Monitoring is separately consent-based; browser/device events are review indicators, never proof or automatic decisions. Screen sharing is local-only, and media is not recorded or uploaded.
- The candidate assistant keeps per-account chat history, responds naturally to greetings, and grounds HireMind answers in the signed-in user's authorized data. OpenAI or Gemini credentials are required for general-knowledge and open-ended AI responses; without a key, the app provides local account-grounded help and does not pretend to answer general questions.
- Candidate and HR profile settings support email/password changes, logout, and password-confirmed account anonymization. Shared applications, interview scores, and audit history are retained with personal details scrubbed so foreign-key integrity is preserved.

## Configuration and limitations

- MySQL is supported through `DATABASE_URL`; local development defaults to SQLite so the project starts without a database server.
- SMTP sends professional HTML and plain-text email through Gmail on port 587 with STARTTLS. Set `SMTP_USERNAME`, `SMTP_PASSWORD` (a Gmail App Password), and matching `SMTP_FROM` in the private `.env`; never commit credentials. Business notifications are queued in the same transaction as their triggering database changes, then delivered after commit. The retryable outbox payload is encrypted with a key derived from the stable `SECRET_KEY`; preserve that key or queued messages cannot be decrypted. `sent` means the SMTP server accepted the message, `pending` means a temporary failure will be retried, and `failed` means delivery was rejected or configuration is invalid. HR/Admin can inspect real errors, send a test email, and retry eligible failures at `/hr/email`. Schedule `flask --app run.py process-pending-emails` (for example every five minutes with `launchd` or cron) for automatic retries. To issue due interview reminders, run and schedule `flask --app run.py send-interview-reminders`. Password-reset message payloads are encrypted, tied to the reset token, and removed after delivery, expiry, or account anonymization.
- To enable the conversational assistant, put either `OPENAI_API_KEY` (optionally `OPENAI_MODEL`) or `GEMINI_API_KEY` (optionally `GEMINI_MODEL`) in your private `.env`. Never commit `.env`. With a provider configured, the current question, up to 10 recent chat messages, and relevant local context are sent to the provider. Provider failures produce a candidate-safe warning and use account-scoped local information when available. Gemini defaults to `gemini-3.5-flash-lite`.
- Matching uses scikit-learn TF-IDF/cosine similarity plus a transparent keyword overlap component. Interview scoring is a basic local response-development rubric, not a validated assessment; outcomes remain pending until an authorized HR user records a decision.
- Reset tokens and interview schedule data require applying the additive migration before running the updated application against an existing database.
- Resume parsing extracts text from text-based PDF and DOCX files; OCR for scanned resumes is not included. Candidate and HR users must review extracted fields and scores.
- Interview audio/video, transcripts, and screen contents are not recorded or uploaded by this app. Browser speech-recognition implementations may process audio through the browser/provider; camera/microphone permissions are explicit. No face detection is enabled. Tab, focus, copy/paste occurrence, and device status events are saved only with the candidate's separate consent; the copied/pasted text is never collected. These events are review indicators only, not proof of misconduct.
- Structured interview review events default to a 180-day retention period (`INTEGRITY_EVENT_RETENTION_DAYS`). The app does not silently delete them: schedule `flask --app run.py cleanup-interview-integrity-events` with the host's task scheduler. Run the command with `--dry-run` first. The cleanup command does not remove legacy activity logs, decisions, or interview records.
- LLM credentials are optional. Local matching and assistant responses work without an external service. SMTP delivery still requires provider credentials; the app does not record interview audio/video or perform face detection.
- Before public deployment, configure a strong `SECRET_KEY`, MySQL, SMTP if needed, HTTPS/reverse proxy and secure cookies, upload storage/backups, and an appropriate privacy notice. Bootstrap and Chart.js currently load from CDNs.

## Render deployment

`render.yaml` configures a **free demo** Render web service, HTTPS-only cookies, health check, and generated Flask secret. Create the service from the GitHub repository using Render Blueprint. Render does not provide managed MySQL in this blueprint, so first create/choose an external MySQL-compatible database and set `DATABASE_URL` in the Render dashboard; configure its TLS mode and CA as provided by the database host. The production database starts empty; the local database and candidate records are not copied. The free Render filesystem is ephemeral: uploaded resumes can disappear when the service sleeps or redeploys. The free service also sleeps when idle, and this blueprint does not include a scheduled cron worker, so automated reminders and background email retries are not enabled. Configure a different paid plan and persistent file storage before using it for real candidate records. Set `PUBLIC_BASE_URL` to the deployed HTTPS origin. The blueprint selects Resend over HTTPS because the configured local Gmail SMTP login was rejected by Google with SMTP 535. Set `RESEND_API_KEY` and a verified `RESEND_FROM` sender in Render; without them, email delivery will fail visibly and will not be reported as sent. Retry pending mail manually with `flask --app run.py process-pending-emails`; trigger reminders with `flask --app run.py send-interview-reminders`. Keep credentials in Render environment settings, never in GitHub or this workspace. The web start command applies additive schema migrations and seeds interview questions before launching Gunicorn.

GitHub Actions runs the workflow tests for Python 3.11–3.13. Keep the GitHub repository private until you have removed demo credentials/data, reviewed the privacy and security requirements, and decided it is safe to publish.

## Tests

```bash
python -m unittest discover -s tests -v
```

The test suite uses an isolated in-memory SQLite database and exercises account permissions, email fallback/statuses, password reset tokens, interview scheduling/results, matching, anonymization, and demo data.
