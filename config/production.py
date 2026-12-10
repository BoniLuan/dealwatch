from pathlib import Path
import re
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

from .container import *


def list_setting(name):
    return [item.strip() for item in os.environ.get(name, "").split(",") if item.strip()]


secret_file = os.environ.get("DEALWATCH_SECRET_KEY_FILE")
if secret_file:
    try:
        SECRET_KEY = Path(secret_file).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        raise ImproperlyConfigured("Cannot read the DealWatch web secret file.") from None
else:
    SECRET_KEY = os.environ.get("DEALWATCH_SECRET_KEY", "")
if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or SECRET_KEY.startswith("django-insecure-"):
    raise ImproperlyConfigured("Configure a dedicated DealWatch web secret with at least 50 characters.")

ALLOWED_HOSTS = list_setting("DEALWATCH_ALLOWED_HOSTS")
host_pattern = r"(?=.{1,253}\Z)[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?"
if not ALLOWED_HOSTS or any(not re.fullmatch(host_pattern, host) for host in ALLOWED_HOSTS):
    raise ImproperlyConfigured("Set DEALWATCH_ALLOWED_HOSTS to explicit hostnames without ports.")

CSRF_TRUSTED_ORIGINS = list_setting("DEALWATCH_CSRF_TRUSTED_ORIGINS")
for origin in CSRF_TRUSTED_ORIGINS:
    parts = urlsplit(origin)
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?", origin) or not parts.hostname:
        raise ImproperlyConfigured("Use explicit HTTPS origins in DEALWATCH_CSRF_TRUSTED_ORIGINS.")

SECURE_SSL_REDIRECT = True
# Container liveness runs over its own HTTP loopback. It exposes no data.
SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
try:
    SECURE_HSTS_SECONDS = int(os.environ.get("DEALWATCH_HSTS_SECONDS", "0"))
    if SECURE_HSTS_SECONDS < 0:
        raise ValueError
except ValueError:
    raise ImproperlyConfigured("DEALWATCH_HSTS_SECONDS must be a nonnegative integer.") from None

# Gunicorn sets wsgi.url_scheme only for explicitly trusted proxy peers.
# Checking the raw request header here would bypass that restriction.
SECURE_PROXY_SSL_HEADER = None
