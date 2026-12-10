"""TerraGuard Django project settings (prototype)."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent

SECRET_KEY = os.environ.get(
    "TERRAGUARD_SECRET_KEY",
    "terraguard-prototype-insecure-key-change-me",
)

DEBUG = os.environ.get("TERRAGUARD_DEBUG", "1") == "1"

ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.staticfiles",
    "monitoring",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "terraguard.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    }
]

WSGI_APPLICATION = "terraguard.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "/static/"

# Frontend files are served directly from the repo's frontend/ directory.
FRONTEND_DIR = REPO_DIR / "frontend"

# Simulator settings (prototype only)
SIMULATOR_ENABLED = os.environ.get("TERRAGUARD_SIMULATOR", "1") == "1"
SIMULATOR_INTERVAL_SECONDS = float(
    os.environ.get("TERRAGUARD_SIM_INTERVAL", "3")
)
