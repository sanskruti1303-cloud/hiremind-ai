import base64
import hashlib
import html
import json
import re
import smtplib
import ssl
import time
from datetime import timedelta
from email.message import EmailMessage

from cryptography.fernet import Fernet, InvalidToken
from email_validator import EmailNotValidError, validate_email
from flask import current_app
from sqlalchemy import or_

from app import db
from app.models import EmailLog, EmailOutbox, Notification, PasswordResetToken, utcnow
from app.services.api_mailer import send_via_resend
from app.services.smtp_client import (
    SMTPConfigError,
    auth_error_detail,
    authenticate,
    is_gmail,
    open_connection,
    smtp_port,
    uses_implicit_tls,
)


def _render_html(body):
    paragraphs = []
    for paragraph in body.split("\n\n"):
        rendered = []
        cursor = 0
        for match in re.finditer(r"https?://[^\s<>]+", paragraph):
            url = match.group(0)
            suffix = ""
            while url and url[-1] in ".,)":
                suffix = url[-1] + suffix
                url = url[:-1]
            rendered.append(html.escape(paragraph[cursor:match.start()]).replace("\n", "<br>"))
            if url:
                escaped_url = html.escape(url, quote=True)
                rendered.append(f'<a href="{escaped_url}">{html.escape(url)}</a>')
            rendered.append(html.escape(suffix))
            cursor = match.end()
        rendered.append(html.escape(paragraph[cursor:]).replace("\n", "<br>"))
        paragraphs.append(f'<p style="margin:0 0 16px;line-height:1.6">{"".join(rendered)}</p>')
    content = "".join(paragraphs)
    return (
        '<!doctype html><html><body style="margin:0;background:#0c101b;color:#e8eaf2;'
        'font-family:Arial,sans-serif"><table role="presentation" width="100%" cellspacing="0" '
        'cellpadding="0"><tr><td align="center" style="padding:32px 16px"><table role="presentation" '
        'width="600" cellspacing="0" cellpadding="0" style="max-width:600px;background:#151a29;'
        'border:1px solid #2a3045;border-radius:12px"><tr><td style="padding:28px">'
        '<div style="font-size:20px;font-weight:bold;color:#a89aff;margin-bottom:24px">HireMind AI</div>'
        f'<div style="font-size:15px">{content}</div>'
        '<div style="border-top:1px solid #2a3045;margin-top:24px;padding-top:16px;'
        'font-size:12px;color:#a4a9c2">Automated message from HireMind AI.</div>'
        '</td></tr></table></td></tr></table></body></html>'
    )


def _cipher():
    secret = current_app.config.get("SECRET_KEY")
    if not secret:
        raise RuntimeError("SECRET_KEY must be configured to encrypt queued email.")
    key = base64.urlsafe_b64encode(hashlib.sha256(str(secret).encode("utf-8")).digest())
    return Fernet(key)


def _validated_recipient(recipient):
    return validate_email(str(recipient or ""), check_deliverability=False).normalized


def _as_utc(value):
    if value and value.tzinfo is None:
        return value.replace(tzinfo=utcnow().tzinfo)
    return value


def _redact(detail):
    text = str(detail)[:450]
    for key in ("SMTP_PASSWORD", "SMTP_USERNAME"):
        value = current_app.config.get(key)
        if value:
            text = text.replace(value, "[redacted]")
            if key == "SMTP_PASSWORD":
                text = text.replace("".join(value.split()), "[redacted]")
    return text


def _build_message(sender, recipient, subject, body, html_body=None, message_id=None):
    message = EmailMessage()
    message["Subject"] = " ".join(str(subject).split())[:250]
    message["From"] = sender
    message["To"] = recipient
    if message_id:
        sender_domain = sender.rsplit("@", 1)[-1] if "@" in sender else "hiremind.local"
        message["Message-ID"] = f"<hiremind-{message_id}@{sender_domain}>"
    message.set_content(body)
    message.add_alternative(html_body or _render_html(body), subtype="html")
    return message


def _preflight(settings):
    """Validate the configured sender/credentials before touching the network."""
    host = str(settings.get("SMTP_HOST", "")).strip()
    sender = str(settings.get("SMTP_FROM", "")).strip()
    username = str(settings.get("SMTP_USERNAME", "")).strip()
    password = str(settings.get("SMTP_PASSWORD", ""))
    gmail = is_gmail(settings)
    if not host or not sender:
        return None, "SMTP host and sender must be configured."
    if username and not password:
        return None, "SMTP authentication is incomplete; configure SMTP_PASSWORD."
    if gmail and (not username or not password):
        return None, "Gmail SMTP requires SMTP_USERNAME and SMTP_PASSWORD."
    if gmail and not (settings.get("SMTP_USE_TLS") or uses_implicit_tls(settings)):
        return None, "Gmail SMTP requires STARTTLS (port 587) or implicit TLS (port 465)."
    try:
        sender = _validated_recipient(sender)
    except EmailNotValidError:
        return None, "SMTP_FROM must be a valid email address."
    if gmail and sender.casefold() != username.casefold():
        return None, "For Gmail, SMTP_FROM must match SMTP_USERNAME."
    return sender, None


SUPPORTED_TRANSPORTS = ("smtp", "resend")


def mail_transport_name(settings):
    """Pick the delivery transport: an explicit EMAIL_TRANSPORT, else Resend when its key exists."""
    configured = str(settings.get("EMAIL_TRANSPORT", "") or "").strip().casefold()
    if configured in SUPPORTED_TRANSPORTS:
        return configured
    if str(settings.get("RESEND_API_KEY", "") or "").strip():
        return "resend"
    return "smtp"


def _send_via_api(settings, recipient, subject, body, html_body):
    try:
        recipient = _validated_recipient(recipient)
    except EmailNotValidError:
        return "failed", "Invalid recipient email address.", False
    status, detail, retryable = send_via_resend(
        settings,
        recipient,
        subject,
        body,
        html_body or _render_html(body),
    )
    return status, _redact(detail), retryable


def _send_email(recipient, subject, body, html_body=None, message_id=None):
    settings = current_app.config
    if mail_transport_name(settings) == "resend":
        return _send_via_api(settings, recipient, subject, body, html_body)
    sender, problem = _preflight(settings)
    if problem:
        return "failed", problem, False
    try:
        recipient = _validated_recipient(recipient)
    except EmailNotValidError:
        return "failed", "Invalid recipient email address.", False

    try:
        message = _build_message(sender, recipient, subject, body, html_body, message_id)
        with open_connection(settings) as connection:
            authenticate(connection, settings)
            refused = connection.send_message(message)
            if refused:
                return "failed", "The SMTP server refused the recipient.", False
        return "sent", "SMTP server accepted the message.", False
    except SMTPConfigError as exc:
        return "failed", _redact(str(exc)), False
    except smtplib.SMTPAuthenticationError as exc:
        return "failed", _redact(auth_error_detail(exc, settings)), 400 <= exc.smtp_code < 500
    except smtplib.SMTPRecipientsRefused as exc:
        return "failed", _redact(f"The SMTP server rejected the recipient: {exc.recipients}"), False
    except smtplib.SMTPResponseException as exc:
        detail = f"SMTP server response ({exc.smtp_code}): {exc.smtp_error!r}"
        return "failed", _redact(detail), 400 <= exc.smtp_code < 500
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError) as exc:
        return "failed", _redact(f"{type(exc).__name__}: {exc}"), True
    except (OSError, ssl.SSLError, smtplib.SMTPException) as exc:
        return "failed", _redact(f"{type(exc).__name__}: {exc}"), isinstance(exc, OSError)


def deliver_email(recipient, subject, body, html_body=None):
    """Deliver one message immediately; returns an accurate SMTP status and detail."""
    status, detail, _ = _send_email(recipient, subject, body, html_body)
    return status, detail


def queue_email(
    recipient,
    subject,
    body,
    html_body=None,
    *,
    email_type="general",
    dedupe_key=None,
    owner_id=None,
    reset_token_id=None,
):
    if dedupe_key:
        previous = EmailLog.query.filter_by(dedupe_key=dedupe_key).first()
        if previous:
            return previous

    original_recipient = str(recipient or "").strip()[:254]
    try:
        normalized_recipient = _validated_recipient(original_recipient)
        initial_status, detail = "pending", "Queued for SMTP delivery."
    except EmailNotValidError:
        normalized_recipient = original_recipient or "invalid@invalid.local"
        initial_status, detail = "failed", "Invalid recipient email address."

    log = EmailLog(
        recipient=normalized_recipient,
        subject=" ".join(str(subject).split())[:250],
        status=initial_status,
        detail=detail,
        dedupe_key=dedupe_key,
        email_type=str(email_type)[:64],
        owner_id=owner_id,
        reset_token_id=reset_token_id,
    )
    db.session.add(log)
    db.session.flush()
    if initial_status == "pending":
        payload = json.dumps({
            "recipient": normalized_recipient,
            "subject": " ".join(str(subject).split())[:250],
            "body": str(body),
            "html_body": html_body,
        })
        encrypted = _cipher().encrypt(payload.encode("utf-8")).decode("ascii")
        db.session.add(EmailOutbox(log_id=log.id, encrypted_payload=encrypted))
    return log


def notify_user(
    user,
    subject,
    body,
    dedupe_key=None,
    *,
    email_type="general",
    owner_id=None,
    reset_token_id=None,
):
    if dedupe_key:
        previous = EmailLog.query.filter_by(dedupe_key=dedupe_key).first()
        if previous:
            return previous
    db.session.add(Notification(user_id=user.id, message=f"{subject}: {body[:350]}"))
    return queue_email(
        user.email,
        subject,
        body,
        email_type=email_type,
        dedupe_key=dedupe_key,
        owner_id=owner_id if owner_id is not None else user.id,
        reset_token_id=reset_token_id,
    )


def deliver_queued_email(log_id):
    log = EmailLog.query.filter_by(id=log_id).with_for_update().first()
    if not log:
        db.session.rollback()
        return None
    if log.status != "pending":
        db.session.commit()
        return log
    if log.next_attempt_at and _as_utc(log.next_attempt_at) > utcnow():
        db.session.commit()
        return log
    outbox = db.session.get(EmailOutbox, log.id)
    if not outbox:
        log.status = "failed"
        log.detail = "The encrypted retry payload is unavailable."
        log.next_attempt_at = None
        db.session.commit()
        return log

    if log.reset_token_id:
        reset = db.session.get(PasswordResetToken, log.reset_token_id)
        expires_at = reset.expires_at if reset else None
        if expires_at and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=utcnow().tzinfo)
        if not reset or reset.used_at or expires_at <= utcnow():
            log.status = "failed"
            log.detail = "Password reset link expired or was already used; request a new link."
            log.next_attempt_at = None
            db.session.delete(outbox)
            db.session.commit()
            return log

    try:
        payload = json.loads(_cipher().decrypt(outbox.encrypted_payload.encode("ascii")))
    except (InvalidToken, ValueError, UnicodeDecodeError):
        log.status = "failed"
        log.detail = "The queued email could not be decrypted; check the stable SECRET_KEY."
        log.next_attempt_at = None
        db.session.delete(outbox)
        db.session.commit()
        return log
    if not isinstance(payload, dict) or not all(
        isinstance(payload.get(key), str) for key in ("recipient", "subject", "body")
    ) or payload.get("html_body") is not None and not isinstance(payload["html_body"], str):
        log.status = "failed"
        log.detail = "The encrypted retry payload is incomplete or invalid."
        log.next_attempt_at = None
        db.session.delete(outbox)
        db.session.commit()
        return log

    for attempt in range(2):
        status, detail, retryable = _send_email(
            payload["recipient"],
            payload["subject"],
            payload["body"],
            payload.get("html_body"),
            message_id=log.id,
        )
        log.attempt_count += 1
        log.last_attempt_at = utcnow()
        log.detail = detail[:500]
        if status == "sent":
            log.status = "sent"
            log.sent_at = utcnow()
            log.next_attempt_at = None
            db.session.delete(outbox)
            break
        if not retryable:
            log.status = "failed"
            log.next_attempt_at = None
            break
        if attempt == 0:
            time.sleep(1)
        else:
            log.status = "pending"
            delay_minutes = min(60, 2 ** min(log.attempt_count, 6))
            log.next_attempt_at = utcnow() + timedelta(minutes=delay_minutes)
    db.session.commit()
    return log


def retry_failed_email(log):
    log = EmailLog.query.filter_by(id=log.id).with_for_update().first()
    if not log:
        db.session.rollback()
        return None, "Email log no longer exists."
    if log.status != "failed":
        db.session.commit()
        return log, "Only failed emails can be retried."
    if not db.session.get(EmailOutbox, log.id):
        db.session.commit()
        return log, "This email has no retryable encrypted payload."
    log.status = "pending"
    log.detail = "Manual retry queued."
    log.next_attempt_at = None
    return deliver_queued_email(log.id), None


def process_pending_emails(limit=50):
    now = utcnow()
    logs = EmailLog.query.filter(
        EmailLog.status == "pending",
        or_(EmailLog.next_attempt_at.is_(None), EmailLog.next_attempt_at <= now),
    ).order_by(EmailLog.created_at.asc()).limit(limit).all()
    return [deliver_queued_email(log.id) for log in logs]


def _api_configuration_status(settings):
    api_key = str(settings.get("RESEND_API_KEY", "") or "").strip()
    sender = str(settings.get("RESEND_FROM", "") or settings.get("SMTP_FROM", "")).strip()
    try:
        validated_sender = _validated_recipient(sender)
    except EmailNotValidError:
        validated_sender = ""
    return {
        "transport": "resend",
        "host": "api.resend.com (HTTPS)",
        "port": 443,
        "tls": True,
        "tls_mode": "HTTPS",
        "implicit_tls": False,
        "username_configured": bool(api_key),
        "password_configured": bool(api_key),
        "sender_configured": bool(validated_sender),
        "sender_matches_username": bool(validated_sender),
        "ready": bool(api_key and validated_sender),
    }


def smtp_configuration_status(settings):
    if mail_transport_name(settings) == "resend":
        return _api_configuration_status(settings)
    host = str(settings.get("SMTP_HOST", "")).strip()
    username = str(settings.get("SMTP_USERNAME", "")).strip()
    sender = str(settings.get("SMTP_FROM", "")).strip()
    gmail = is_gmail(settings)
    fields_present = bool(host and sender)
    auth_complete = bool(username and settings.get("SMTP_PASSWORD")) if gmail else (
        not username or bool(settings.get("SMTP_PASSWORD"))
    )
    try:
        validated_sender = _validated_recipient(sender)
    except EmailNotValidError:
        validated_sender = ""
    sender_valid = bool(validated_sender)
    sender_matches = sender_valid and (
        not gmail or bool(username and validated_sender.casefold() == username.casefold())
    )
    implicit_tls = uses_implicit_tls(settings)
    tls_ok = not gmail or bool(settings.get("SMTP_USE_TLS")) or implicit_tls
    return {
        "transport": "smtp",
        "host": host or "Not configured",
        "port": smtp_port(settings),
        "tls": bool(settings.get("SMTP_USE_TLS")) and not implicit_tls,
        "tls_mode": "Implicit TLS" if implicit_tls else ("STARTTLS" if settings.get("SMTP_USE_TLS") else "None"),
        "implicit_tls": implicit_tls,
        "username_configured": bool(username),
        "password_configured": bool(settings.get("SMTP_PASSWORD")),
        "sender_configured": bool(sender),
        "sender_matches_username": sender_matches,
        "ready": fields_present and auth_complete and sender_matches and tls_ok,
    }


def email_logs_for_user(user, limit=30):
    query = EmailLog.query
    if user.role != "admin":
        query = query.filter(or_(EmailLog.owner_id == user.id, EmailLog.recipient == user.email))
    return query.order_by(EmailLog.created_at.desc()).limit(limit).all()


def user_can_manage_email_log(user, log):
    return user.role == "admin" or log.owner_id == user.id or log.recipient.casefold() == user.email.casefold()
