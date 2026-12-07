"""Low-level SMTP transport: connection setup, explicit authentication, actionable errors."""
import smtplib
import socket
import ssl
from urllib.parse import urlsplit

GMAIL_HOST = "smtp.gmail.com"
IMPLICIT_TLS_PORTS = {465, 8465}
APP_PASSWORD_URL = "https://myaccount.google.com/apppasswords"
MAX_DETAIL_LENGTH = 220
AUTH_MECHANISMS = ("PLAIN", "LOGIN")


class SMTPConfigError(RuntimeError):
    """The SMTP settings cannot produce a usable authenticated connection."""


def as_flag(value):
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def is_gmail(settings):
    return str(settings.get("SMTP_HOST", "")).strip().casefold() == GMAIL_HOST


def smtp_port(settings):
    try:
        return int(settings.get("SMTP_PORT", 587))
    except (TypeError, ValueError):
        return 587


def uses_implicit_tls(settings):
    return as_flag(settings.get("SMTP_USE_SSL")) or smtp_port(settings) in IMPLICIT_TLS_PORTS


def smtp_password(settings):
    password = str(settings.get("SMTP_PASSWORD", ""))
    # Google displays App Passwords in groups of four; the spaces are not part of the secret.
    return "".join(password.split()) if is_gmail(settings) else password


def ehlo_hostname(settings):
    """Use the public host name when it is a real DNS name so receiving filters see a valid EHLO."""
    base = str(settings.get("PUBLIC_BASE_URL", "")).strip()
    host = urlsplit(base).hostname if base else ""
    if host and "." in host and not host.replace(".", "").isdigit() and host.casefold() != "localhost":
        return host
    fqdn = socket.getfqdn()
    return fqdn if "." in fqdn else "localhost.localdomain"


def open_connection(settings):
    """Open, EHLO and (when configured) STARTTLS an SMTP connection."""
    host = str(settings.get("SMTP_HOST", "")).strip()
    timeout = float(settings.get("SMTP_TIMEOUT", 15))
    context = ssl.create_default_context()
    local_hostname = ehlo_hostname(settings)
    if uses_implicit_tls(settings):
        return smtplib.SMTP_SSL(
            host,
            smtp_port(settings),
            timeout=timeout,
            context=context,
            local_hostname=local_hostname,
        )
    connection = smtplib.SMTP(host, smtp_port(settings), timeout=timeout, local_hostname=local_hostname)
    try:
        connection.ehlo()
        if as_flag(settings.get("SMTP_USE_TLS")):
            if not connection.has_extn("starttls"):
                raise SMTPConfigError(
                    "The SMTP server does not advertise STARTTLS; set SMTP_USE_TLS=false or use "
                    "SMTP_PORT=465 with SMTP_USE_SSL=true."
                )
            connection.starttls(context=context)
            connection.ehlo()
    except Exception:
        connection.close()
        raise
    return connection


def _advertised_mechanisms(connection):
    advertised = connection.esmtp_features.get("auth", "")
    if not isinstance(advertised, str):
        return []
    return advertised.upper().split()


def authenticate(connection, settings):
    """Authenticate with exactly one AUTH mechanism so a rejection is reported, not retried silently."""
    username = str(settings.get("SMTP_USERNAME", "")).strip()
    if not username:
        return
    advertised = _advertised_mechanisms(connection)
    candidates = [name for name in AUTH_MECHANISMS if name in advertised] or ["PLAIN"]
    password = smtp_password(settings)
    # smtplib's auth_plain/auth_login read these attributes; only login() normally sets them.
    connection.user = username
    connection.password = password
    for mechanism in candidates:
        auth_method = getattr(connection, "auth_" + mechanism.lower())
        try:
            connection.auth(mechanism, auth_method)
            return
        except smtplib.SMTPAuthenticationError:
            raise
        except smtplib.SMTPNotSupportedError as exc:
            raise SMTPConfigError(
                f"The SMTP server rejected the {mechanism} AUTH mechanism; it advertises "
                f"{', '.join(advertised) or 'none'}."
            ) from exc


def _server_text(value):
    text = " ".join(str(value).replace("\n", " ").split())
    return text[:MAX_DETAIL_LENGTH]


def auth_error_detail(error, settings):
    """Explain an authentication rejection in terms of the settings that must be replaced."""
    code = getattr(error, "smtp_code", "")
    server_text = _server_text(getattr(error, "smtp_error", error))
    prefix = f"SMTP authentication rejected ({code}): {server_text}"
    if is_gmail(settings):
        if str(code).startswith("534") or "application-specific password" in server_text.casefold():
            return (
                f"{prefix}. Gmail requires a 16-character App Password: enable 2-Step Verification, "
                f"create one at {APP_PASSWORD_URL}, and set it as SMTP_PASSWORD."
            )
        return (
            f"{prefix}. Google no longer accepts account passwords here: enable 2-Step Verification, "
            f"create a fresh App Password at {APP_PASSWORD_URL}, replace SMTP_PASSWORD, then resend the test email."
        )
    return f"{prefix}. Check SMTP_USERNAME and SMTP_PASSWORD with the mail provider."
