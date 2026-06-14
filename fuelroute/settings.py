"""
Django settings for the fuelroute project.

Spatial backend: GeoDjango + PostGIS. Configuration is read from environment
variables (see .env.example) so the same settings work in dev and production.
"""
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv
import os

BASE_DIR = Path(__file__).resolve().parent.parent

# Load .env from the repo root if present.
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.gis",
    "rest_framework",
    "routing",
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

ROOT_URLCONF = "fuelroute.urls"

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

WSGI_APPLICATION = "fuelroute.wsgi.application"

# PostGIS database. DATABASE_URL example:
#   postgis://fuel:fuel@localhost:5433/fuel
DATABASES = {
    "default": dj_database_url.parse(
        os.environ.get(
            "DATABASE_URL", "postgis://fuel:fuel@localhost:5433/fuel"
        ),
        conn_max_age=600,
    )
}
# dj-database-url maps the "postgis" scheme to the GeoDjango backend.
DATABASES["default"]["ENGINE"] = "django.contrib.gis.db.backends.postgis"

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
}

# Simple in-process cache for geocoding + route results.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

# ----------------------------------------------------------------------------
# Domain configuration (vehicle + fuel-planning parameters).
# ----------------------------------------------------------------------------
ORS_API_KEY = os.environ.get("ORS_API_KEY", "")
ORS_BASE_URL = os.environ.get("ORS_BASE_URL", "https://api.openrouteservice.org")

# Vehicle / planning constants (overridable via env for flexibility).
VEHICLE_MAX_RANGE_MILES = float(os.environ.get("VEHICLE_MAX_RANGE_MILES", "500"))
VEHICLE_MPG = float(os.environ.get("VEHICLE_MPG", "10"))
# How far off the route (miles) a station may be to count as a usable stop.
CORRIDOR_BUFFER_MILES = float(os.environ.get("CORRIDOR_BUFFER_MILES", "1.0"))
# Multiplier on the off-route offset to approximate the round-trip detour.
DETOUR_FACTOR = float(os.environ.get("DETOUR_FACTOR", "2.0"))
# Route-result cache TTL (seconds).
ROUTE_CACHE_TTL = int(os.environ.get("ROUTE_CACHE_TTL", "3600"))
# Candidate pruning (keep the cheapest N stations per segment) to keep the
# optimizer fast on dense corridors.
CANDIDATE_BIN_MILES = float(os.environ.get("CANDIDATE_BIN_MILES", "30"))
CANDIDATE_PER_BIN = int(os.environ.get("CANDIDATE_PER_BIN", "2"))
