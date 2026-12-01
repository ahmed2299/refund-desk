"""Django settings for Move Money / Transfer (Refund Desk) core service."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-insecure-change-me-in-production")
DEBUG = os.getenv("DJANGO_DEBUG", "false").strip().lower() in {"1", "true", "yes"}
ALLOWED_HOSTS = [
    h.strip()
    for h in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,core,web").split(",")
    if h.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "refunds",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "core_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "core_project.wsgi.application"

# PostgreSQL by default (Docker & CI). Optional USE_SQLITE_FOR_TESTS=true for local offline runs.
if os.getenv("USE_SQLITE_FOR_TESTS", "false").strip().lower() in {"1", "true", "yes"}:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(BASE_DIR / "test_local.sqlite3"),
            "OPTIONS": {"timeout": 20},
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB", "refund_desk"),
            "USER": os.getenv("POSTGRES_USER", "refund_user"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", "change-me-local-dev-password"),
            "HOST": os.getenv("POSTGRES_HOST", "postgres"),
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": 60,
        }
    }

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CORS_ALLOW_ALL_ORIGINS = True
CORS_ALLOW_HEADERS = [
    "accept",
    "authorization",
    "content-type",
    "origin",
    "x-agent-username",
    "x-requested-with",
]

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "COERCE_DECIMAL_TO_STRING": True,
}

# --- Domain & Integration Settings ---
DUAL_APPROVAL_THRESHOLD_EGP = Decimal(os.getenv("DUAL_APPROVAL_THRESHOLD_EGP", "5000.00"))

ASSISTANT_URL = os.getenv("ASSISTANT_URL", "http://assistant:8001").rstrip("/")
ASSISTANT_TIMEOUT_SECONDS = float(os.getenv("ASSISTANT_TIMEOUT_SECONDS", "6.0"))
ASSISTANT_SERVICE_TOKEN = os.getenv(
    "ASSISTANT_SERVICE_TOKEN", "dev-assistant-service-token-change-me"
)

LEGACY_PAY_URL = os.getenv("LEGACY_PAY_URL", "http://legacy-pay:8002").rstrip("/")
LEGACY_PAY_TIMEOUT_SECONDS = float(os.getenv("LEGACY_PAY_TIMEOUT_SECONDS", "4.5"))
LEGACY_PAY_MAX_RETRIES = int(os.getenv("LEGACY_PAY_MAX_RETRIES", "3"))
LEGACY_PAY_BACKOFF_BASE_SECONDS = float(os.getenv("LEGACY_PAY_BACKOFF_BASE_SECONDS", "0.5"))
LEGACY_PAY_SERVICE_TOKEN = os.getenv(
    "LEGACY_PAY_SERVICE_TOKEN", "dev-legacy-pay-service-token-change-me"
)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {"format": "%(asctime)s [core] %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "standard"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
}
