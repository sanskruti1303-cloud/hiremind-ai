"""Normalize provider-supplied MySQL DSNs into a PyMySQL URL with TLS options."""
import ssl
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MYSQL_SCHEMES = ("mysql", "mysql+pymysql", "mariadb", "mariadb+pymysql")
DEFAULT_CHARSET = "utf8mb4"
POOL_RECYCLE_SECONDS = 280
_TRUE_VALUES = {"1", "true", "yes", "on", "required", "require"}
_TLS_QUERY_KEYS = {"ssl", "ssl-mode", "ssl_mode", "sslmode", "tls", "require_ssl", "encrypt"}


def is_mysql_url(url):
    scheme = str(url).split(":", 1)[0].lower() if url else ""
    return scheme in MYSQL_SCHEMES


def normalize_database_url(raw):
    """Return ``(sqlalchemy_url, needs_tls)`` for a provider DSN.

    Hosted MySQL services publish DSNs such as ``mysql://user:pass@host:port/db?ssl-mode=REQUIRED``.
    PyMySQL needs the ``mysql+pymysql`` driver and rejects ``ssl-mode`` as a connection argument,
    so the TLS requirement is extracted here and applied as an SSL context instead.
    """
    if not raw or not str(raw).strip():
        return raw, False
    text = str(raw).strip()
    for prefix in ("mariadb+pymysql://", "mariadb://"):
        if text.startswith(prefix):
            text = "mysql+pymysql://" + text[len(prefix):]
            break
    if text.startswith("mysql://"):
        text = "mysql+pymysql://" + text[len("mysql://"):]
    parts = urlsplit(text)
    if parts.scheme not in MYSQL_SCHEMES:
        return text, False
    kept, needs_tls = [], False
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key.lower() in _TLS_QUERY_KEYS:
            if value.strip().lower() in _TRUE_VALUES or key.lower() in {"ssl", "tls"}:
                needs_tls = value.strip().lower() not in {"0", "false", "no", "off", "disabled"}
            continue
        kept.append((key, value))
    if not any(key.lower() == "charset" for key, _ in kept):
        kept.append(("charset", DEFAULT_CHARSET))
    query = urlencode(kept)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment)), needs_tls


def ssl_context_from_env(env):
    """Build a PyMySQL SSL context from DATABASE_SSL / DATABASE_SSL_CA / DATABASE_SSL_MODE."""
    mode = str(env.get("DATABASE_SSL_MODE") or env.get("DATABASE_SSL") or "").strip().lower()
    ca_path = str(env.get("DATABASE_SSL_CA") or "").strip()
    if not mode and not ca_path:
        return None
    context = ssl.create_default_context(cafile=ca_path or None)
    if mode in {"skip-verify", "no-verify", "insecure", "require", "required"} and not ca_path:
        # Many managed MySQL services use certificates that are not in the system trust store.
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def engine_options(database_url, needs_tls, env):
    options = {"pool_pre_ping": True}
    if not is_mysql_url(database_url):
        return options
    options["pool_recycle"] = POOL_RECYCLE_SECONDS
    context = ssl_context_from_env(env)
    if context is None and needs_tls:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    if context is not None:
        options["connect_args"] = {"ssl": context}
    return options
