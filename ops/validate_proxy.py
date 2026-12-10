"""Offline Gunicorn and production security checks with synthetic configuration."""

from contextlib import suppress
from http.client import HTTPConnection
import os
import secrets
import subprocess
import sys
import time


environment = dict(
    os.environ, DJANGO_SETTINGS_MODULE="config.production",
    DEALWATCH_ALLOWED_HOSTS="dealwatch.example.test",
    DEALWATCH_SECRET_KEY=secrets.token_urlsafe(48),
)
for key, value in (
    ("DEALWATCH_SECRET_KEY", "short"),
    ("DEALWATCH_ALLOWED_HOSTS", "*"),
    ("DEALWATCH_CSRF_TRUSTED_ORIGINS", "http://dealwatch.example.test"),
):
    refused = subprocess.run(
        [sys.executable, "manage.py", "check"], env=dict(environment, **{key: value}),
        capture_output=True, timeout=12,
    )
    assert refused.returncode != 0 and b"ImproperlyConfigured" in refused.stderr, key


def request(path, **headers):
    connection = HTTPConnection("127.0.0.1", 8000, timeout=2)
    try:
        connection.request("GET", path, headers={"Host": "dealwatch.example.test", **headers})
        result = connection.getresponse()
        result.read()
        return result.status, dict(result.getheaders())
    finally:
        connection.close()


for trusted, expected in (("", 301), ("127.0.0.1", 200)):
    process = subprocess.Popen(
        [sys.executable, "-m", "gunicorn", "-c", "config/gunicorn.py", "config.wsgi:application"],
        env=dict(environment, DEALWATCH_TRUSTED_PROXY_IPS=trusted),
    )
    try:
        deadline = time.monotonic() + 15
        while True:
            assert process.poll() is None and time.monotonic() < deadline
            with suppress(OSError):
                if request("/healthz/")[0] == 200:
                    break
            time.sleep(0.15)
        assert request("/login/")[0] == 301
        assert request("/login/", **{"X-Forwarded-SSL": "on"})[0] == 301
        status, headers = request("/login/", **{"X-Forwarded-Proto": "https"})
        assert status == expected
        if expected == 200:
            assert "Secure" in headers["Set-Cookie"]
    finally:
        process.terminate()
        process.wait(timeout=10)
print("Gunicorn honors HTTPS only for an explicitly trusted proxy. Invalid production settings fail at startup.")
