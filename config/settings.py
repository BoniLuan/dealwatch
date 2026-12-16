import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key

BASE_DIR = Path(__file__).resolve().parent.parent
DEALWATCH_VERSION = "0.6.1"
DEALWATCH_CROSS_SOURCE_DEDUPE = os.environ.get("DEALWATCH_CROSS_SOURCE_DEDUPE", "observe")
DATA_DIR = Path(os.environ.get("DEALWATCH_DATA_DIR") or BASE_DIR / ".local" / "data")
TELEGRAM_DIR = BASE_DIR / ".local" / "telegram"
PRIVATE_MEDIA_DIR = Path(os.environ.get("DEALWATCH_MEDIA_DIR") or BASE_DIR / ".local" / "media")
PRIVATE_MEDIA_QUOTA = int(os.environ.get("DEALWATCH_MEDIA_QUOTA_MIB", "256")) * 1024 * 1024
DEALWATCH_PUBLIC_URL = os.environ.get("DEALWATCH_PUBLIC_URL", "https://dealwatch.example.test/")
TELEGRAM_BOT_USERNAME = os.environ.get("DEALWATCH_BOT_USERNAME", "DealWatchExampleBot")

SECRET_KEY = os.environ.get("DEALWATCH_SECRET_KEY") or get_random_secret_key()
DEBUG = os.environ.get("DEALWATCH_DEBUG") == "1"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
ROOT_URLCONF = "config.urls"
INSTALLED_APPS = [
    "config.apps.DiscoveryAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "monitoring",
    "alerts",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "monitoring:history"
LOGOUT_REDIRECT_URL = "home"
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LANGUAGE_CODE = "pt-br"
USE_TZ = True
TIME_ZONE = "America/Sao_Paulo"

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
