"""Deliver mail through an HTTPS API (Resend) for hosts that block outbound SMTP."""
import json
import socket
import urllib.error
import urllib.request

RESEND_ENDPOINT = "https://api.resend.com/emails"
MAX_DETAIL_LENGTH = 400
RETRYABLE_STATUS_CODES = {408, 425, 429, 500, 502, 503, 504}


def _configured(settings, key):
    return str(settings.get(key, "") or "").strip()


def _error_message(error):
    """Return the provider's own message so the operator sees the real reason."""
    try:
        raw = error.read()
    except Exception:  # noqa: BLE001 - the body may already be consumed
        raw = b""
    text = ""
    if raw:
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            text = str(payload.get("message") or payload.get("error") or "")
        if not text:
            text = raw.decode("utf-8", "replace")
    text = " ".join(text.split())[:MAX_DETAIL_LENGTH]
    return text or str(getattr(error, "reason", "") or "no response body")


def _guidance(status_code, message):
    lowered = message.casefold()
    if status_code in (401, 403):
        return "The email API rejected the API key; check RESEND_API_KEY."
    if "domain" in lowered and ("not verified" in lowered or "verify" in lowered):
        return "Verify the sender domain in the email API dashboard and use an address on it."
    if status_code == 422:
        return "Check that RESEND_FROM is a verified sender and the recipient address is valid."
    if status_code == 429:
        return "The email API rate limit was hit; the message will be retried."
    return ""


def send_via_resend(settings, recipient, subject, body, html_body=None):
    """POST one message to the Resend API; returns ``(status, detail, retryable)``."""
    api_key = _configured(settings, "RESEND_API_KEY")
    sender = _configured(settings, "RESEND_FROM") or _configured(settings, "SMTP_FROM")
    if not api_key:
        return "failed", "RESEND_API_KEY must be configured for the API mail transport.", False
    if not sender:
        return "failed", "RESEND_FROM (or SMTP_FROM) must be configured for the API mail transport.", False

    payload = {
        "from": sender,
        "to": [recipient],
        "subject": " ".join(str(subject).split())[:250],
        "text": str(body),
    }
    if html_body:
        payload["html"] = html_body
    request = urllib.request.Request(
        RESEND_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "HireMindAI/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=float(settings.get("SMTP_TIMEOUT", 15))) as response:
            response.read()
        return "sent", "The email API accepted the message.", False
    except urllib.error.HTTPError as error:
        message = _error_message(error)
        detail = f"Email API rejected the message ({error.code}): {message}"
        hint = _guidance(error.code, message)
        if hint:
            detail = f"{detail}. {hint}"
        return "failed", detail, error.code in RETRYABLE_STATUS_CODES
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        return "failed", f"Email API connection failed: {reason}", True
