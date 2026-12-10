import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / ".local" / "data"
TELEGRAM_DIR = BASE_DIR / ".local" / "telegram"

SECRET_KEY = os.environ.get("DEALWATCH_SECRET_KEY") or get_random_secret_key()
DEBUG = os.environ.get("DEALWATCH_DEBUG") == "1"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
ROOT_URLCONF = "config.urls"
INSTALLED_APPS = ["monitoring"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LANGUAGE_CODE = "pt-br"
USE_TZ = True
TIME_ZONE = "UTC"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "dealwatch.sqlite3",
        "OPTIONS": {"timeout": 5, "transaction_mode": "IMMEDIATE"},
    }
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"standard": {"format": "{asctime} {levelname} {name} {message}", "style": "{"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "standard"},
        "discard": {"class": "logging.NullHandler"},
    },
    "loggers": {
        "monitoring": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "telethon": {"handlers": ["discard"], "propagate": False},
    },
}
